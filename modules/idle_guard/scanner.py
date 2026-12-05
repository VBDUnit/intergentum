# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сканер ведёт реестр, расследования и реакции вне синхронных обработчиков."""
from collections import Counter, defaultdict, deque
from dataclasses import dataclass, field

from kernel.activities.errors import ActivityNotFoundError
from kernel.entities.activity import AgentActivity, RoomActivity, ToolActivity
from kernel.entities.identifiers import AgentActivityId, RoomId, custom_tail
from kernel.notifications import SEVERITY_TRACE, SEVERITY_WARNING
from modules.idle_guard import graph, observe, policy, probe, state

WAIT_TOOLS = frozenset(('wait_activity', 'wait_agent', 'wait_tool'))
# Память о недавно завершённых адресатах нужна для переспроса. Размер ограничивает расход после длинных сеансов.
RECENT_DEPARTURES = 256


@dataclass
class Agent:
    room: object
    watch: object
    started: bool = False
    last_turn: object = None
    stream: tuple = (None, None)
    empty: bool = False
    received_task: bool = False
    quiet_since: float | None = None
    sample: float | None = None
    samples: deque = field(default_factory=deque)
    prompted: bool = False
    since_action: object = None
    diagnosis: str | None = None
    step: int = 0
    nudges: int = 0
    unavailable: object = None
    unavailable_scans: int = 0
    work_turn: object = None
    probed: bool = False
    wait_step: int = 0
    settled: bool = False
    orphan: object = None

    def __post_init__(self):
        self.work_turn = self.last_turn

    def progress(self):
        self.watch.restart()
        self.quiet_since = None
        self.empty = False
        self.since_action = None
        self.diagnosis = None
        self.step = self.nudges = 0
        self.wait_step = 0
        self.probed = self.settled = False
        self.orphan = None


@dataclass(frozen=True)
class Observation:
    dependency: graph.Dependency
    source: observe.Source
    investigation: probe.Investigation
    shelf_life: object
    reason: str


@dataclass
class Orphan:
    targets: tuple
    source: observe.Source
    shelf_life: object
    step: int = 0
    nudges: int = 0


@dataclass
class Cycle:
    evidence: frozenset
    step: int = 0
    present: bool = True
    handled: bool = False
    notifications: list = field(default_factory=list)
    deadline: object = None


class Tracker:
    """Индексы задачи сканера. Обработчики передают ей только факты и смену эпохи."""

    def __init__(self, ctx, settings):
        self.ctx = ctx
        self.settings = settings
        self.epoch = state.EPOCH.get()
        self.agents = {}
        self.live = {}
        self.rooms = deque()
        self.members = defaultdict(set)
        self.descendant_count = Counter()
        self.waits = set()
        self.departed = deque(maxlen=RECENT_DEPARTURES)
        self.investigations = {}
        self.questions = {}
        self.dependencies = {}
        self.cycles = {}
        self.new_probes = 0
        self.probe_cap_reached = False

    def in_epoch(self):
        return self.epoch == state.EPOCH.get() and not self.ctx.kernel_is_snapshot_loading_atomic()

    def track(self, activity, restored=False):
        activity_id = activity.id
        if activity_id in self.live:
            return
        ancestors = tuple(card.activity_id for card in activity.lineage
                          if isinstance(card.activity_id, AgentActivityId))
        self.live[activity_id] = (activity.room_id, ancestors)
        self.members[activity.room_id].add(activity_id)
        self.descendant_count.update(ancestors)
        if isinstance(activity, RoomActivity):
            self.rooms.append(activity_id)
        elif isinstance(activity, AgentActivity):
            last_turn, received_task, settled = observe.initial_feed(self.ctx, activity_id, restored)
            self.agents[activity_id] = Agent(
                activity.room_id, self.ctx.kernel_create_stopwatch_atomic(), last_turn is not None, last_turn,
                received_task=received_task, settled=settled,
                samples=deque(maxlen=self.settings.adaptive.window_pairs))
        elif isinstance(activity, ToolActivity) and activity.tool_owner == 'basic_tools' and activity.tool_name in WAIT_TOOLS:
            self.waits.add(activity_id)
        for ancestor in ancestors:
            if ancestor in self.agents:
                record = self.agents[ancestor]
                record.watch.restart()
                record.quiet_since = record.sample = None
                self.invalidate(ancestor)

    def forget(self, activity_id):
        info = self.live.pop(activity_id, None)
        if info is None:
            return
        room, ancestors = info
        self.members[room].discard(activity_id)
        if not self.members[room]:
            self.members.pop(room)
        self.departed.append((room, activity_id))
        self.agents.pop(activity_id, None)
        self.waits.discard(activity_id)
        if isinstance(activity_id, RoomId):
            self.rooms = deque(room for room in self.rooms if room != activity_id)
        self.invalidate(activity_id)
        for ancestor in ancestors:
            self.descendant_count[ancestor] -= 1
            if self.descendant_count[ancestor] <= 0:
                del self.descendant_count[ancestor]
                if ancestor in self.agents:
                    self.agents[ancestor].watch.restart()

    def invalidate(self, activity_id):
        self.dependencies.pop(activity_id, None)
        self.questions.pop(activity_id, None)

    def drain(self):
        while True:
            found, entry = state.EVENTS.try_dequeue()
            if not found:
                break
            epoch, kind, agent, message, anchor, stamp = entry
            if kind == 'loading':
                self.epoch = epoch
                self.investigations.clear()
                self.questions.clear()
                self.dependencies.clear()
                self.cycles.clear()
                self.departed.clear()
                for record in self.agents.values():
                    settled = record.settled or record.probed
                    record.progress()
                    record.settled = settled
                    record.stream = (None, None)
                    record.sample = None
                    record.samples.clear()
                    record.prompted = False
                    record.unavailable = None
                    record.unavailable_scans = 0
                continue
            if epoch != self.epoch:
                continue
            if kind == 'birth':
                activity = self.ctx.kernel_find_activity_atomic(agent)
                if activity is not None:
                    # При замещении id может совпасть с существовавшим до загрузки.
                    if message and agent in self.live:
                        self.forget(agent)
                    self.track(activity, bool(message))
            elif kind == 'death':
                self.forget(agent)
            elif kind == 'loaded':
                for record in self.agents.values():
                    record.watch.restart()
            elif agent in self.agents:
                self.signal(kind, agent, message, anchor, stamp)

    def signal(self, kind, agent, message, anchor, stamp):
        record = self.agents[agent]
        question = self.questions.get(agent)
        if kind == 'parsed':
            if (question is not None and question.conversion is not None and question.conversion == message
                    and question.answer == message.answer_id and question.converted is None):
                question.converted = anchor
        elif kind == 'stream':
            record.stream = message, anchor
        elif kind in ('turn', 'broken_turn'):
            previous_turn = record.work_turn
            record.started = True
            record.last_turn = message
            record.empty = False
            anchor = record.stream[1] if record.stream[0] == message else anchor
            record.stream = (None, None)
            if kind == 'turn' and question is not None and anchor == question.question_id:
                question.answer = message
            elif self.protocol_turn(agent, message, anchor):
                self.dependencies.pop(agent, None)
            else:
                self.invalidate(agent)
                had_prompt = record.prompted
                if record.sample is not None and kind == 'turn' and not had_prompt:
                    record.samples.append(record.sample)
                record.sample = None
                if had_prompt:
                    record.watch.restart()
                    record.quiet_since = None
                    if kind == 'turn':
                        reply, content = probe.own_reply(self.ctx, agent, message)
                        if (reply is not None
                                and probe.parse(content, lambda word: self.resolve(record.room, word)).protocol_only):
                            return
                        if self.new_progress(agent, message, previous_turn):
                            record.progress()
                            record.prompted = False
                else:
                    record.progress()
                record.work_turn = message
        elif kind == 'foreign':
            if record.probed or record.settled:
                arrival = observe.message_snapshot(self.ctx, agent, message)
                if (arrival is None or observe.meta(arrival, 'type') in ('system', 'tool_names_batch')
                        or arrival.author is None and observe.meta(arrival, 'inference.from')):
                    return
            self.invalidate(agent)
            if record.probed or record.settled or record.orphan is not None:
                record.progress()
                record.work_turn = None
                record.prompted = False
            record.received_task = True
            if record.quiet_since is not None and record.sample is None and not record.prompted:
                record.sample = max(0, stamp - record.quiet_since)
            record.watch.restart()
            record.quiet_since = None
        elif kind == 'slot_filled':
            if question is None:
                self.dependencies.pop(agent, None)
                record.watch.restart()
                record.quiet_since = None
        elif kind == 'removed':
            if question is not None and question.question_id == message:
                self.questions.pop(agent, None)
            if record.last_turn == message:
                self.dependencies.pop(agent, None)
            if record.work_turn == message:
                record.work_turn = None
        elif kind == 'empty':
            record.empty = True
            record.watch.restart()
            record.quiet_since = None

    def protocol_turn(self, agent, message, anchor):
        prompt = observe.message_snapshot(self.ctx, agent, anchor)
        if (prompt is None or observe.meta(prompt, state.PROTOCOL) is not True
                or observe.meta(prompt, 'inference.from') != 'idle_guard'):
            return False
        answer, content = probe.own_reply(self.ctx, agent, message)
        if (answer is not None and self.in_epoch() and not self.ctx.kernel_is_world_paused_atomic()
                and probe.parse(content, lambda word: self.resolve(self.agents[agent].room, word)).diagnostic
                and self.can_monitor(agent)):
            observe.mark_probe_reply(self.ctx, agent, answer)
        return True

    def new_progress(self, agent, message, previous):
        if self.descendant_count[agent]:
            return True
        reply = observe.message_snapshot(self.ctx, agent, message)
        if reply is None:
            return False
        if any(chunk.meta.find_visible('inference.field')[1] == 'tool_calls'
               for chunk in reply.chunks if hasattr(chunk, 'text')):
            return True
        content = observe.text(reply)
        if not content or state.BANKS.matches('wait', content) or state.BANKS.matches('ack', content):
            return False
        old = observe.message_snapshot(self.ctx, agent, previous)
        return old is None or observe.text(old).casefold() != content.casefold()

    def reconcile(self):
        ctx = self.ctx
        main = ctx.kernel_get_main_room_atomic()
        if main is not None and main not in self.live:
            room = ctx.kernel_find_activity_atomic(main)
            if room is not None:
                self.track(room)
        seen = set()
        while self.rooms and len(seen) < self.settings.scan.reconcile_rooms_per_scan:
            room_id = self.rooms.popleft()
            if room_id in seen:
                self.rooms.appendleft(room_id)
                break
            if room_id not in self.live:
                continue
            self.rooms.append(room_id)
            seen.add(room_id)
            try:
                members = ctx.kernel_get_descendants_atomic(room_id)
            except ActivityNotFoundError:
                continue
            for missing in self.members.get(room_id, set()).difference(members):
                if ctx.kernel_find_activity_atomic(missing) is None:
                    self.forget(missing)
            for member in members:
                if member not in self.live:
                    activity = ctx.kernel_find_activity_atomic(member)
                    if activity is not None:
                        self.track(activity, restored=True)
                        if isinstance(activity, AgentActivity):
                            ctx.kernel_notify_atomic(SEVERITY_WARNING, 'idle_guard.unregistered_agent', member.value)

    def can_monitor(self, agent):
        if not observe.finish_task_denied(self.ctx, agent):
            return True
        self.invalidate(agent)
        record = self.agents.get(agent)
        if record is not None:
            record.progress()
            record.prompted = False
            record.sample = None
            record.unavailable = None
            record.unavailable_scans = 0
        return False

    def fresh_activity(self, agent, *, wait_slot=False):
        if not self.in_epoch() or self.ctx.kernel_is_world_paused_atomic():
            return None
        activity = self.ctx.kernel_find_activity_atomic(agent)
        if not observe.active(activity) or observe.generating(activity):
            return None
        try:
            if not wait_slot and self.ctx.kernel_get_descendants_atomic(agent):
                return None
            if not wait_slot and observe.slots(self.ctx, agent):
                return None
        except ActivityNotFoundError:
            return None
        return activity if self.can_monitor(agent) else None

    def resolve(self, room, word):
        folded = word.casefold()
        matches = [identity for identity in self.members.get(room, ())
                   if identity.value.casefold() == folded
                   or (custom_tail(identity) or '').casefold() == folded]
        return matches[0] if len(matches) == 1 else None

    def interests(self, investigation, agent, depth, source=None):
        limits = self.settings.deadlock
        if (agent not in investigation.seen and depth <= limits.max_graph_depth
                and len(investigation.seen) < limits.max_participants):
            investigation.seen.add(agent)
            investigation.pending.append(probe.Request(agent, depth, source=source))

    def start_probe(self, activity, *, consume_probe):
        limits = self.settings.deadlock
        if not limits.enabled:
            return False
        if activity.id in self.questions or activity.id in self.investigations:
            return False
        if self.new_probes >= limits.max_probes_per_scan or len(self.investigations) >= limits.max_open_investigations:
            self.probe_cap_reached = True
            return False
        investigation = probe.Investigation(activity.id, activity.room_id, consume_probe)
        self.investigations[activity.id] = investigation
        self.interests(investigation, activity.id, 0)
        self.new_probes += 1
        return True

    def queue_probe_replies(self):
        for agent, question in tuple(self.questions.items()):
            record = self.agents.get(agent)
            activity = self.ctx.kernel_find_activity_atomic(agent)
            if not observe.active(activity) or record is None or self.descendant_count[agent] or not self.can_monitor(agent):
                self.questions.pop(agent, None)
                continue
            needs_answer = question.answer is None or question.conversion is not None
            if needs_answer and question.deadline.expired:
                self.questions.pop(agent, None)
                if record.diagnosis == 'WAITING':
                    record.since_action = None
            elif question.answer is not None and (question.conversion is None or question.converted is not None):
                self.reply(agent, activity, question)

    def reply(self, agent, activity, question):
        investigation = question.investigation
        answer_id = question.answer
        answer, content = probe.own_reply(self.ctx, agent, answer_id)
        if answer is None or answer_id != self.agents[agent].last_turn:
            self.questions.pop(agent, None)
            return
        try:
            self.ctx.kernel_get_message_atomic(agent, question.question_id)
        except (ActivityNotFoundError, observe.MessageNotFoundError):
            self.questions.pop(agent, None)
            return
        conversion = question.conversion
        via_llm = conversion is not None
        if via_llm and (conversion.answer_id != answer_id or conversion.generation != answer.generation):
            self.questions.pop(agent, None)
            return
        parsed_text = question.converted if via_llm else content
        parsed = probe.parse(parsed_text, lambda word: self.resolve(activity.room_id, word), strict=via_llm)
        if parsed.allow_llm and self.settings.deadlock.llm_parse and not via_llm and not question.deadline.expired:
            question.conversion = probe.Conversion(question.question_id, answer.id, answer.generation)
            self.ctx.kernel_spawn_task_non_atomic(probe.parse_with_llm, self.ctx, self.epoch, agent,
                                                  question.conversion, content,
                                                  name='idle_guard.parse_wait')
            return
        self.questions.pop(agent, None)
        generation = observe.mark_probe_reply(self.ctx, agent, answer) if parsed.diagnostic and not via_llm else answer.generation
        if generation is None:
            return
        source = observe.reply_source(self.ctx, agent, answer.id, generation, question.question_id)
        if source is None:
            return
        record = self.agents[agent]
        if parsed.kind == 'done':
            record.settled = True
            return
        if parsed.kind == 'external':
            record.diagnosis = 'WAITING_LEGIT'
            record.step = 0
            record.orphan = None
            record.since_action = self.ctx.kernel_create_stopwatch_atomic()
            return
        self.accept_wait(activity, question, parsed, source)

    def accept_wait(self, activity, question, parsed, source):
        agent, room = activity.id, activity.room_id
        dependency = parsed.dependency
        investigation = question.investigation
        live, gone, missing = [], [], []
        if dependency is not None:
            for target_id in dependency.targets:
                target = self.ctx.kernel_find_activity_atomic(target_id)
                if target is not None and target.room_id == room:
                    live.append(target)
                elif target is None and (room, target_id) in self.departed:
                    gone.append(target_id)
                else:
                    missing.append(target_id)
            shelf_life = self.ctx.kernel_create_stopwatch_atomic(self.settings.deadlock.answer_timeout_sec)
            if gone and (dependency.require_all or len(gone) == len(dependency.targets)):
                record = self.agents[agent]
                if record.orphan is None:
                    record.orphan = Orphan(tuple(gone), source, shelf_life)
                    record.diagnosis = 'ORPHAN_WAIT'
                    record.step = 0
                    record.since_action = None
                return
            if not missing and live:
                self.dependencies[agent] = Observation(dependency, source, investigation, shelf_life, parsed.reason)
                for target in live:
                    if isinstance(target, AgentActivity):
                        self.interests(investigation, target.id, question.depth + 1, source)
                return
        if not question.clarification:
            investigation.pending.insert(0, probe.Request(agent, question.depth, True, tuple(missing), source))

    def publish_question(self, request):
        agent = request.agent
        source = request.source
        if request.clarification:
            if self.agents[agent].last_turn != source.message or not source.current(self.ctx):
                return None
            if request.missing:
                return observe.publish(self.ctx, self.epoch, agent, 'clarify_missing', sources=(source,),
                                       missing=request.missing,
                                       targets=', '.join(str(target) for target in request.missing))
            return observe.publish(self.ctx, self.epoch, agent, 'clarify', sources=(source,))
        if source is not None:
            observation = self.dependencies.get(source.activity)
            if (observation is None or observation.source != source or not source.current(self.ctx)
                    or self.agents[source.activity].last_turn != source.message):
                return None
            if observation.reason and not observation.shelf_life.expired and len(observation.dependency.targets) == 1:
                delivered = observe.delivered_context(self.ctx, agent, source.activity, observation.reason)
                if delivered is not None:
                    sent = observe.publish(self.ctx, self.epoch, agent, 'probe_context', sources=(source, delivered),
                                           sender=source.activity, message=delivered.message)
                    if sent is not None:
                        return sent
        sources = (source,) if source is not None else ()
        return observe.publish(self.ctx, self.epoch, agent, 'probe', sources=sources)

    def advance_investigations(self):
        limits = self.settings.deadlock
        for key, investigation in tuple(self.investigations.items()):
            if any(question.investigation is investigation for question in self.questions.values()):
                continue
            while investigation.pending and investigation.count < limits.max_questions:
                request = investigation.pending.pop(0)
                agent = request.agent
                activity = self.fresh_activity(agent)
                if activity is None or activity.room_id != investigation.room or agent in self.questions:
                    continue
                record = self.agents[agent]
                if not request.clarification and (record.probed or record.settled or record.orphan is not None):
                    continue
                question_id = self.publish_question(request)
                if question_id is not None:
                    deadline = self.ctx.kernel_create_stopwatch_atomic(limits.answer_timeout_sec)
                    self.questions[agent] = probe.Question(investigation, question_id, deadline,
                                                           request.clarification, request.depth)
                    record.prompted = record.probed = True
                    if investigation.consume_probe and agent == investigation.root and not request.clarification:
                        record.step += 1
                        record.wait_step = record.step
                        record.since_action = self.ctx.kernel_create_stopwatch_atomic()
                    investigation.count += 1
                    break
            else:
                # Пока итог расследования ещё нужен текущему проходу, рёбра остаются в графе.
                self.investigations.pop(key, None)

    def graph_inputs(self):
        dependencies = {}
        evidence = {}
        interrupts = {}
        for agent, observation in tuple(self.dependencies.items()):
            investigation = observation.investigation
            expired = observation.shelf_life.expired and self.investigations.get(investigation.root) is not investigation
            if (expired or agent not in self.agents or self.agents[agent].last_turn != observation.source.message
                    or not observation.source.current(self.ctx)):
                self.dependencies.pop(agent, None)
                continue
            activity = self.ctx.kernel_find_activity_atomic(agent)
            if (not observe.active(activity) or observe.generating(activity) or self.descendant_count[agent]
                    or not self.can_monitor(agent)):
                self.dependencies.pop(agent, None)
                continue
            dependency = observation.dependency
            targets = [self.ctx.kernel_find_activity_atomic(target) for target in dependency.targets]
            if any(target is None or target.room_id != activity.room_id for target in targets):
                # Живых адресатов можно опросить, но неполный набор не подтверждает цикл.
                continue
            dependencies[agent] = dependency
            evidence[agent] = observation.source.message

        by_agent = defaultdict(dict)
        for execution in self.waits:
            activity = self.ctx.kernel_find_activity_atomic(execution)
            if activity is None or not isinstance(activity.emitter_id, AgentActivityId):
                continue
            target = observe.wait_target(self.ctx, execution)
            destination = self.ctx.kernel_find_activity_atomic(target) if target is not None else None
            if destination is not None and destination.room_id == activity.room_id:
                by_agent[activity.emitter_id][execution] = target
        for agent, outcomes in by_agent.items():
            activity = self.fresh_activity(agent, wait_slot=True)
            if activity is None:
                continue
            try:
                slots = observe.slots(self.ctx, agent)
            except ActivityNotFoundError:
                continue
            observed = {execution: slot for slot, execution in slots if execution in outcomes}
            if not observed:
                continue
            dependencies[agent] = graph.Dependency(tuple(observed))
            evidence[agent] = tuple(observed.values())
            if len(slots) == 1:
                interrupts[agent] = slots[0][1]
            for execution, slot in observed.items():
                dependencies[execution] = graph.Dependency((outcomes[execution],))
                evidence[execution] = (slot, outcomes[execution])
        return dependencies, evidence, interrupts

    def parent(self, activity):
        for item in reversed(activity.lineage):
            target = self.ctx.kernel_find_activity_atomic(item.activity_id)
            if isinstance(target, AgentActivity) and target.room_id == activity.room_id:
                return target
        return None

    def escalate(self, activity, diagnosis):
        if not self.can_monitor(activity.id):
            return False
        parent = self.parent(activity)
        if parent is not None:
            result = observe.publish(self.ctx, self.epoch, parent.id, 'escalate',
                                     diagnosis=diagnosis, agent=activity.id.value)
            if result is not None:
                return True
        self.ctx.kernel_notify_atomic(SEVERITY_WARNING, 'idle_guard.idle_warning', f'{activity.id.value}: {diagnosis}')
        return False

    async def stop(self, activity, diagnosis, *, cycle=None, generation=None):
        activity = self.fresh_activity(activity.id, wait_slot=cycle is not None)
        if activity is None or activity.is_root or not policy.for_activity(activity).allow_stop:
            return False
        try:
            if cycle is not None:
                dependencies, _, _ = self.graph_inputs()
                if cycle not in graph.cycles(dependencies):
                    return False
            elif self.ctx.kernel_get_feed_generation_atomic(activity.id) != generation:
                return False
            await self.ctx.kernel_delete_activity_async(activity.id)
        except ActivityNotFoundError:
            return False
        self.ctx.kernel_notify_atomic(SEVERITY_WARNING, 'idle_guard.stopped', f'{activity.id.value}: {diagnosis}')
        return True

    async def handle_cycles(self):
        dependencies, evidence, interrupts = self.graph_inputs()
        present = set()
        for group in graph.cycles(dependencies):
            participants = frozenset(node for node in group if node in self.agents)
            if not participants:
                continue
            present.add(participants)
            signature = frozenset((node, evidence[node]) for node in group)
            incident = self.cycles.get(participants)
            if incident is None:
                incident = Cycle(signature)
                self.cycles[participants] = incident
            elif incident.evidence != signature:
                incident.evidence = signature
                incident.step += int(incident.handled)
                incident.handled = False
            incident.present = True
            if incident.handled:
                continue
            activities = [self.ctx.kernel_find_activity_atomic(agent) for agent in participants]
            activities = [item for item in activities if observe.active(item)]
            if not activities:
                continue
            activities.sort(key=lambda item: (item.created, item.id.value), reverse=True)
            youngest = activities[0]
            actions = policy.for_activity(youngest).actions('DEADLOCK_CYCLE', incident.step)
            if 'WOUND_WAIT_STOP' in actions:
                await self.stop(youngest, 'DEADLOCK_CYCLE', cycle=group)
            elif 'ANNOUNCE' in actions:
                names = ', '.join(sorted(agent.value for agent in participants))
                sent = None
                for activity in activities:
                    if activity.id not in interrupts and activity.id not in self.dependencies:
                        continue
                    if observe.publish(self.ctx, self.epoch, activity.id, 'cycle', interrupt=interrupts.get(activity.id),
                                       participants=names) is not None:
                        sent = activity.id
                        break
                if sent is None:
                    if 'ESCALATE' in actions:
                        self.escalate(youngest, f'DEADLOCK_CYCLE ({names})')
                    incident.handled = True
                    continue
                incident.notifications = [(item.id, names) for item in activities if item.id != sent]
                incident.deadline = self.ctx.kernel_create_stopwatch_atomic(self.settings.deadlock.answer_timeout_sec)
            if 'ESCALATE' in actions:
                self.escalate(youngest, 'DEADLOCK_CYCLE')
            incident.handled = True
            for agent in participants:
                observed = self.dependencies.pop(agent, None)
                if observed is not None:
                    self.investigations.pop(observed.investigation.root, None)
                self.questions.pop(agent, None)
                record = self.agents[agent]
                record.watch.restart()
                record.quiet_since = None
        for key, incident in tuple(self.cycles.items()):
            if key not in present and incident.present:
                incident.present = False
                incident.deadline = self.ctx.kernel_create_stopwatch_atomic(self.settings.deadlock.answer_timeout_sec)
            if incident.deadline is not None and incident.deadline.expired:
                incident.notifications.clear()
                if not incident.present:
                    self.cycles.pop(key)
            incident.notifications = [
                (target, names) for target, names in incident.notifications
                if target in self.agents and observe.publish(
                    self.ctx, self.epoch, target, 'cycle', participants=names) is None
            ]

    def update_provider(self, activity, record):
        reason = observe.infer_unavailable(self.ctx, activity.id)
        if reason is None:
            record.unavailable_scans = 0
        else:
            record.unavailable_scans = record.unavailable_scans + 1 if reason == record.unavailable else 1
        record.unavailable = reason

    async def consider(self, agent, record):
        activity = self.ctx.kernel_find_activity_atomic(agent)
        if not observe.active(activity) or observe.generating(activity) or self.descendant_count[agent]:
            record.watch.restart()
            record.quiet_since = None
            record.unavailable = None
            record.unavailable_scans = 0
            return
        if record.settled or agent in self.questions or agent in self.investigations or agent in self.dependencies:
            return
        if record.quiet_since is None:
            record.quiet_since = self.ctx.kernel_get_coarse_time_atomic().work
        chosen = policy.for_activity(activity)
        orphan = record.orphan
        if orphan is not None and (
            any(self.ctx.kernel_find_activity_atomic(target) is not None for target in orphan.targets)
            or not orphan.step and (
                orphan.shelf_life.expired or record.last_turn != orphan.source.message
                or not orphan.source.current(self.ctx, publishing=True)
            )
        ):
            record.orphan = orphan = None
            record.diagnosis = 'WAITING'
            record.step = max(record.wait_step, int(record.probed))
        early_orphan = (orphan is not None and orphan.step == 0
                        and tuple(chosen.actions('ORPHAN_WAIT', 0)) == ('NUDGE orphan',))
        timeout = policy.threshold(self.settings, chosen, record.samples)
        stage_timeout = (policy.threshold(self.settings, chosen, record.samples, record.step)
                         if record.step and chosen.stage_clamps else timeout)
        failure = activity.meta.find_visible('inference.generation_failed')[1]
        startup_failure = not record.started and (record.empty or isinstance(failure, dict))
        if not record.started and record.received_task and not startup_failure:
            self.update_provider(activity, record)
            startup_failure = record.unavailable_scans >= self.settings.inference_check.stop_after_scans
        if not (startup_failure or early_orphan) and record.watch.elapsed < min(timeout, stage_timeout):
            return
        activity = self.fresh_activity(agent)
        if activity is None:
            return
        if record.started and not isinstance(failure, dict) and not record.empty:
            self.update_provider(activity, record)
        if record.unavailable is not None and record.unavailable_scans < self.settings.inference_check.stop_after_scans:
            return
        if not record.started and not (startup_failure or record.unavailable):
            return
        try:
            generation = self.ctx.kernel_get_feed_generation_atomic(agent)
        except ActivityNotFoundError:
            return
        diagnosis, kind = observe.classify(self.ctx, activity, record, chosen)
        if orphan is not None and diagnosis in ('WAITING', 'UNKNOWN_IDLE', 'SILENT_FINISH'):
            diagnosis = 'ORPHAN_WAIT'
        elif record.diagnosis == 'WAITING_LEGIT' and diagnosis in ('WAITING', 'UNKNOWN_IDLE'):
            diagnosis = record.diagnosis
        elif record.probed and diagnosis == 'UNKNOWN_IDLE':
            if record.diagnosis != 'WAITING':
                return
            diagnosis = 'WAITING'
        if record.diagnosis != diagnosis:
            record.diagnosis = diagnosis
            if diagnosis == 'ORPHAN_WAIT' and orphan is not None:
                record.step, record.nudges = orphan.step, orphan.nudges
            else:
                record.step = max(record.wait_step, int(record.probed)) if diagnosis == 'WAITING' else 0
                record.nudges = 0
            record.since_action = None
        elif record.step:
            timeout = stage_timeout
        early_orphan = early_orphan and diagnosis == 'ORPHAN_WAIT'
        if not (startup_failure or early_orphan) and record.watch.elapsed < timeout:
            return
        if not early_orphan and record.since_action is not None and record.since_action.elapsed < chosen.response_timeout_sec:
            return
        actions = chosen.actions(diagnosis, record.step)
        if not actions:
            return
        if diagnosis == 'GENERATION_FAILED' and kind == 'body' and actions == ('NUDGE retry',):
            actions = ('ESCALATE',)
        if 'PROBE' in actions:
            if record.probed:
                return
            if not self.start_probe(activity, consume_probe=tuple(actions) == ('PROBE',)):
                if self.probe_cap_reached:
                    return
                actions = ('LOG',)
        outcomes = []
        for action in actions:
            if action.startswith('NUDGE ') and record.nudges < chosen.max_nudges:
                section = action.removeprefix('NUDGE ')
                if section == 'orphan' and orphan is not None and orphan.step == 0:
                    sent = observe.publish(self.ctx, self.epoch, agent, 'orphan_known', expected_generation=generation,
                                           sources=(orphan.source,), departed=orphan.targets,
                                           targets=', '.join(str(target) for target in orphan.targets))
                else:
                    sent = observe.publish(self.ctx, self.epoch, agent, section, expected_generation=generation,
                                           followup=diagnosis == 'ORPHAN_WAIT')
                if sent is None:
                    return
                record.nudges += 1
                record.prompted = True
                outcomes.append('побудка доставлена')
            elif action == 'ESCALATE':
                delivered = self.escalate(activity, diagnosis)
                outcomes.append('доклад доставлен' if delivered else 'доклад в журнале')
            elif action == 'STOP':
                stopped = await self.stop(activity, diagnosis, generation=generation)
                outcomes.append('агент остановлен' if stopped else 'остановка пропущена')
            elif action == 'LOG':
                self.ctx.kernel_notify_atomic(SEVERITY_WARNING, 'idle_guard.idle_warning', f'{agent.value}: {diagnosis}')
                outcomes.append('записано в журнал')
            elif action == 'PROBE':
                outcomes.append('расследование начато')
            elif action == 'WAIT':
                outcomes.append('оставлен под наблюдением')
        if self.settings.log.calibration:
            last = observe.message_snapshot(self.ctx, agent, record.last_turn)
            usage = observe.meta(last, 'inference.usage') if last is not None else None
            model = usage.get('model') if isinstance(usage, dict) else None
            provider = usage.get('provider') if isinstance(usage, dict) else None
            self.ctx.kernel_notify_atomic(SEVERITY_TRACE, 'idle_guard.calibration',
                                          f'{agent.value}: {diagnosis}, ступень {record.step + 1}, '
                                          f'тишина {record.watch.elapsed:.1f} с, порог {timeout:.1f} с '
                                          f'({self.settings.timeout.mode}), {provider or "?"}/{model or "?"}. '
                                          f'{", ".join(outcomes) or "достигнут предел побудок"}')
        if tuple(actions) != ('PROBE',):
            record.step += 1
            record.since_action = self.ctx.kernel_create_stopwatch_atomic()
            if diagnosis == 'ORPHAN_WAIT' and orphan is not None:
                orphan.step, orphan.nudges = record.step, record.nudges
            elif diagnosis == 'WAITING':
                record.wait_step = record.step

    async def tick(self):
        self.drain()
        if not self.in_epoch() or self.ctx.kernel_is_world_paused_atomic():
            return
        self.reconcile()
        self.queue_probe_replies()
        if self.settings.deadlock.enabled:
            await self.handle_cycles()
        self.new_probes = 0
        self.probe_cap_reached = False
        for agent, record in tuple(self.agents.items()):
            if not self.in_epoch() or self.ctx.kernel_is_world_paused_atomic():
                return
            await self.consider(agent, record)
        self.advance_investigations()
        if self.probe_cap_reached:
            self.ctx.kernel_notify_atomic(SEVERITY_WARNING, 'idle_guard.probe_cap_exceeded',
                                          'часть кандидатов на опрос отложена до следующего прохода')


async def run():
    ctx = state.CTX
    tracker = Tracker(ctx, state.SETTINGS)
    timer = ctx.kernel_create_stopwatch_atomic(state.SETTINGS.scan.period_sec)
    while True:
        await tracker.tick()
        timer.restart()
        await timer.wait_async()
