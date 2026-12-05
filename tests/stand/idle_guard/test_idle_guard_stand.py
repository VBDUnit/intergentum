# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Простой, завершение прозой и ожидания на живом стенде."""
import os
from dataclasses import replace
from importlib import import_module

from kernel.entities.meta import AREA_GLOBAL
from kernel.entities.activity import AgentActivityParams
from kernel.entities.chunks import TextChunk
from kernel.entities.identifiers import AgentActivityId
from kernel.modules.model import FUNCTION_ASYNC
from tests._support import world
from tests._support.module_packages import load_modules
from tests._support.settings import current_settings_path
from tests.base import ROOT
from tests.e2e.recognizer.scenario_traces import TABLE, _module_set, right_text
from tests.stand.inference._support import InferenceStandCase, as_activity, as_module

_COPIED = set()
WAIT_RIGHT = ('tool: wait_agent\narguments:\n  target_activity_id:\n    constraint: |\n'
              '      assert: const.true\n')


class _IdleGuardStand(InferenceStandCase):
    SCRIPT = ([{'content': 'resumed'}],)
    IDLE_SETTINGS = '[scan]\nperiod_sec = 1\nignore_without_finish_task = false\n[timeout]\nfixed_first_sec = 30\n'

    def load_modules(self):
        folder = _module_set()
        if folder not in _COPIED:
            source = os.path.join(ROOT, 'modules', 'idle_guard')
            destination = os.path.join(folder, 'idle_guard')
            world.copy_tree(source, destination, ignore=world.ignore_patterns('__pycache__'))
            _COPIED.add(folder)
        path = current_settings_path(self.settings_dir, 'idle_guard')
        os.makedirs(os.path.dirname(path), exist_ok=True)
        world.write_text(path, self.IDLE_SETTINGS)
        load_modules(self.kernel, folder, {**TABLE, 'idle_guard': {'critical': True}})

    def _forward_stub(self, payload):
        return None

    def wait_agent(self, agent, target):
        self.add(agent, WAIT_RIGHT, author=self.root, meta=((AREA_GLOBAL, 'type', 'tool'),))
        self.add(agent, 'tool: wait_agent\ntarget_activity_id: ' + target.value, author=agent)

    def announcements(self, agent):
        return [message for message in self.feed(agent) if 'Confirmed circular wait' in self.text_of(message)]


class FinishTaskEligibilityTest(_IdleGuardStand):
    IDLE_SETTINGS = '[scan]\nperiod_sec = 1\n[timeout]\nfixed_first_sec = 30\n'

    def grant_finish(self, agent):
        return self.add(agent, right_text('finish_task'), author=self.root, meta=((AREA_GLOBAL, 'type', 'tool'),))

    def guard_replies(self, agent):
        return [message for message in self.feed(agent) if self.meta_of(message).get('inference.from') == 'idle_guard']

    async def test_default_skips_idle_agent_without_finish_task(self):
        ignored, monitored = self.agent(), self.agent()
        self.grant_finish(monitored)
        for agent in (ignored, monitored):
            self.add(agent, 'Task is complete. The result is ready.', author=agent)
        self.assertTrue(await self.wait_for(lambda: self.guard_replies(monitored), 40))
        self.assertIn('call finish_task', self.text_of(self.guard_replies(monitored)[0]))
        self.assertFalse(self.guard_replies(ignored))
        self.assert_no_warnings(self.kernel)

    async def test_publication_checks_current_effective_rights(self):
        observe = import_module('modules.idle_guard.observe')
        state = import_module('modules.idle_guard.state')
        agent = self.agent()

        def publish():
            return observe.publish(state.CTX, state.EPOCH.get(), agent, 'escalate',
                                   diagnosis='WAITING', agent=agent.value)

        self.assertIsNone(publish())
        self.grant_finish(agent)
        self.assertIsNotNone(publish())
        await self.settle(agent)
        self.add(agent, 'tool: finish_task\ndeny: true', author=self.root, meta=((AREA_GLOBAL, 'type', 'tool'),))
        self.assertIsNone(publish())
        self.assertEqual(len(self.guard_replies(agent)), 1)

    async def test_wait_cycle_excludes_agent_without_finish_task(self):
        monitored, ignored = self.agent(), self.agent()
        self.grant_finish(monitored)
        self.wait_agent(monitored, ignored)
        self.wait_agent(ignored, monitored)
        await self.quiet(1.5)
        for agent in (monitored, ignored):
            self.assertTrue(self.acts.kernel_get_descendants_atomic(agent))
        self.assertFalse(self.guard_replies(ignored))
        self.assertFalse(self.guard_replies(monitored))
        self.grant_finish(ignored)
        # Выдача права — новая реплика, которая штатно прерывает текущий wait_agent.
        await self.settle(ignored)
        self.add(ignored, 'tool: wait_agent\ntarget_activity_id: ' + monitored.value, author=ignored)
        self.assertTrue(await self.wait_for(lambda: self.announcements(monitored) or self.announcements(ignored), 6))


class IdleGuardStandTest(_IdleGuardStand):
    async def test_public_settings_functions_and_clean_unload(self):
        agent = self.agent()
        modules = self.kernel.modules
        self.assertTrue(modules.kernel_module_exists_atomic('idle_guard'))
        infos = modules.kernel_get_module_public_functions_atomic('idle_guard')
        self.assertEqual({info.name: info.function_class for info in infos}, {
            'gui_activity_settings_get': FUNCTION_ASYNC,
            'gui_activity_setting_get': FUNCTION_ASYNC,
            'gui_activity_settings_set': FUNCTION_ASYNC,
        })
        with as_module('tester'):
            result = await modules.kernel_call_module_function_async(
                'idle_guard', 'gui_activity_settings_set', agent, 'guard', {'inactivity_expected': True}, (), None)
            self.assertEqual(result, {'inactivity_expected': None})
            setting = await modules.kernel_call_module_function_async(
                'idle_guard', 'gui_activity_setting_get', agent, 'guard', 'inactivity_expected', None)
            self.assertEqual(setting, {'value': True})
            settings = await modules.kernel_call_module_function_async(
                'idle_guard', 'gui_activity_settings_get', agent, 'guard', None)
            self.assertEqual(settings['policy']['value'], 'default')
        await self.kernel.kernel_shutdown_async(0)
        self.assertFalse(modules.kernel_module_exists_atomic('idle_guard'))
        for code in ('modules.registration_auto_removed', 'modules.journal_gap'):
            self.assertFalse([item for item in self.notifications(self.kernel, code=code)
                              if any(frame.module == 'idle_guard' for frame in item.context)])

    async def test_confirmed_wait_cycle_wakes_agent_via_regular_slot(self):
        first, second = self.agent(), self.agent()
        for agent, target in ((first, second), (second, first)):
            self.wait_agent(agent, target)
        self.assertTrue(await self.wait_for(lambda: self.announcements(first) or self.announcements(second), 5))
        self.assertTrue(await self.wait_for(
            lambda: any('the wait was interrupted' in self.text_of(message)
                        for agent in (first, second) for message in self.feed(agent)), 5))
        self.assertTrue(self.acts.kernel_activity_exists_atomic(first))
        self.assertTrue(self.acts.kernel_activity_exists_atomic(second))
        for agent in (first, second):
            if self.announcements(agent):
                await self.settle(agent)

    async def test_single_live_wait_is_preserved(self):
        first, second = self.agent(), self.agent()
        self.wait_agent(first, second)

        def pending():
            return next((message for message in self.feed(first)
                         if self.meta_of(message).get('answer') is True and not message.chunks), None)

        self.assertTrue(await self.wait_for(pending, 5))
        # Больше одного такта самого сканера. Отсутствие сообщения проверяется при работающем настоящем туле.
        await self.quiet(2.0)
        self.assertIsNotNone(pending())
        self.assertFalse(self.announcements(first))
        self.assert_no_warnings(self.kernel)

    async def test_paused_snapshot_cycle_is_rebuilt_and_notified_on_resume(self):
        first, second = self.agent(), self.agent()
        with as_module('tester'):
            self.kernel.globals.kernel_pause_world_atomic()
        try:
            for agent, target in ((first, second), (second, first)):
                self.wait_agent(agent, target)
            frame = self.snapshot_i(self.kernel)
            await self.load_world(self.kernel, frame)
            await self.quiet(1.25)
            self.assertFalse(self.announcements(first) or self.announcements(second))
        finally:
            with as_module('tester'):
                self.kernel.globals.kernel_resume_world_atomic()
        self.assertTrue(await self.wait_for(lambda: self.announcements(first) or self.announcements(second), 6),
                        (self.dump(first), self.dump(second)))
        for agent in (first, second):
            if self.announcements(agent):
                await self.settle(agent)

    async def test_opt_in_policy_stops_youngest_only_after_a_new_confirmed_cycle(self):
        first = self.agent()
        second = self.agent(meta=((AREA_GLOBAL, 'idle_guard.policy', 'stop'),))
        for agent, target in ((first, second), (second, first)):
            self.wait_agent(agent, target)
        self.assertTrue(await self.wait_for(lambda: self.announcements(second), 6))
        await self.settle(second)
        self.assertTrue(self.acts.kernel_activity_exists_atomic(second))
        self.wait_agent(second, first)
        self.assertTrue(await self.wait_for(lambda: not self.acts.kernel_activity_exists_atomic(second), 6))
        self.assertTrue(self.acts.kernel_activity_exists_atomic(first))
        await self.settle(first)


class ConversationalCycleTest(_IdleGuardStand):
    SCRIPT = ([{'content': 'WAIT ALL: bob (I need the result, then I can finish.)'}],
              [{'content': 'WAIT ALL: alice'}], [{'content': 'resumed'}])

    async def test_completed_answers_to_guard_questions_form_a_cycle(self):
        with as_module('tester'):
            alice = self.acts.kernel_create_agent_activity_atomic(self.room_id, AgentActivityParams(id_tail='alice'))
            bob = self.acts.kernel_create_agent_activity_atomic(self.room_id, AgentActivityParams(id_tail='bob'))
        self.add(alice, 'I am waiting for Bob.', author=alice)
        self.add(bob, 'I am waiting for Alice.', author=bob)
        self.assertTrue(await self.wait_for(lambda: self.announcements(alice) or self.announcements(bob), 40),
                        (self.dump(alice), self.dump(bob), tuple(self.requests)))
        for agent in (alice, bob):
            replies = [message for message in self.feed(agent) if self.text_of(message).startswith('WAIT ALL:')]
            self.assertTrue(replies)
            self.assertTrue(self.meta_of(replies[0]).get('no_forward'))
        await self.quiet()


class WaitReplyTest(_IdleGuardStand):
    def test_wait_reply_grammar(self):
        probe = import_module('modules.idle_guard.probe')
        first = AgentActivityId('agent_alpha_0101010101_zsh_timely_plane__fn5-')
        second = AgentActivityId('agent_beta_0101010102_qs7_faithful_sorghum')
        aliases = {'two words': second}
        cases = (
            (f'WAIT ANY: {first} (need a reply, mentions {second})', (first,), False, True, 'need a reply'),
            (f'Мой ответ — WAIT_ANY: {first} Please send a result.', (first,), False, False, 'Please send'),
            (f'WAIT ALL: `{first}`, "two words"\nПричина: нужен результат', (first, second), True, True, 'нужен'),
            (f'WAIT ALL: {first}\n## Result\nA real result.', (first,), True, False, ''),
            (f'> WAIT ANY: {first}\n\nWAIT ANY: {second}', (second,), False, False, ''),
            (f'WAIT ANY: {first}\nПричина: нужен черновик\n## Result\nГотовый отчёт', (first,), False, False, 'черновик'),
            (f'WAIT ANY: {first} (нужен черновик) Готовый отчёт', (first,), False, False, 'черновик'),
            (f'WAIT ANY: {first} (WAIT ALL: {second})', (first,), False, True, str(second)),
            (f'WAIT ANY: {first} Reason: WAIT ALL: {second}', (first,), False, True, str(second)),
            (f'WAIT ANY: {first}、{second}，{first}', (first, second), False, True, ''),
        )
        for content, targets, require_all, diagnostic, reason in cases:
            with self.subTest(content=content):
                reply = probe.parse(content, aliases.get)
                self.assertEqual(reply.kind, 'wait')
                self.assertEqual(reply.dependency.targets, targets)
                self.assertEqual(reply.dependency.require_all, require_all)
                self.assertEqual(reply.diagnostic, diagnostic)
                self.assertIn(reason, reply.reason)
                self.assertNotIn('Готовый отчёт', reply.reason)
        for content in (f'```\nWAIT ANY: {first}\n```', f'Example: "WAIT ANY: {first}"',
                        f'~~~text\nWAIT ANY: {first}\n~~~', f'Пример «WAIT ANY: {first}»',
                        f'Example: “WAIT ANY: {first}”', f"Example: 'WAIT ANY: {first}'", f'示例「WAIT ANY: {first}」',
                        f'WAIT ANY: {first}\nWAIT ALL: {second}', f'WAIT ANY: {first}; WAIT ALL: {second}',
                        f'WAIT ANY: {first}\nПричина: черновик\nWAIT ALL: {second}',
                        f'WAIT EXTERNAL\nWAIT ANY: {first}', f'WAIT ANY: {first}, typo',
                        f'WAIT ANY: {first}x', f'WAIT ANY: {first},', f'WAIT EXTERNAL: {first}'):
            with self.subTest(content=content):
                reply = probe.parse(content, aliases.get)
                self.assertEqual(reply.kind, 'unknown')
                self.assertFalse(reply.allow_llm)
        repeated = probe.parse(f'WAIT ANY: {first}\nWAIT_ANY: {first} (why)', aliases.get)
        self.assertEqual(repeated.dependency.targets, (first,))
        self.assertEqual(repeated.reason, 'why')
        self.assertFalse(repeated.diagnostic)
        self.assertTrue(repeated.protocol_only)
        self.assertTrue(probe.parse('I need clarification before proceeding.', aliases.get).allow_llm)
        self.assertFalse(probe.parse('a' * (probe.MAX_REPLY_CHARS + 1), aliases.get).allow_llm)
        self.assertEqual(probe.parse(f'WAIT ANY: {first} (not strict)', aliases.get, strict=True).kind, 'unknown')
        self.assertEqual(probe.parse(f'WAIT ANY: {first}', aliases.get, strict=True).dependency.targets, (first,))
        for content in ('WAIT EXTERNAL (reason)', 'WAIT_NONE', 'Жду человека', 'WAIT NONE\nReason: wait ended'):
            with self.subTest(content=content):
                self.assertEqual(probe.parse(content, aliases.get, strict=True).kind, 'unknown')
        for content, kind in (('WAIT EXTERNAL', 'external'), ('WAIT NONE', 'done')):
            self.assertEqual(probe.parse(content, aliases.get, strict=True).kind, kind)

    def tracker(self, *agents):
        state = import_module('modules.idle_guard.state')
        scanner = import_module('modules.idle_guard.scanner')
        tracker = scanner.Tracker(state.CTX, state.SETTINGS)
        for agent in agents:
            tracker.track(self.acts.kernel_get_activity_atomic(agent))
        return tracker

    def ask_and_answer(self, tracker, agent, reply):
        record = tracker.agents[agent]
        work = self.add(agent, 'I am waiting for the result.', author=agent)
        tracker.signal('turn', agent, work, None, 0)
        record.diagnosis = 'WAITING'
        self.assertTrue(tracker.start_probe(self.acts.kernel_get_activity_atomic(agent), consume_probe=True))
        tracker.advance_investigations()
        question = tracker.questions[agent]
        answer = self.add(agent, reply, author=agent)
        tracker.signal('turn', agent, answer, question.question_id, 0)
        tracker.queue_probe_replies()
        return work, answer

    async def test_terminal_commands_accept_reasons_and_reset_on_new_input(self):
        for text, kind, reason in (
            ('WAIT EXTERNAL (жdu вашего следующего вопроса или задачи)', 'external', 'жdu'),
            ('WAIT EXTERNAL (жду сообщения от пользователя)', 'external', 'жду'),
            ('wait_external\nПричина: жду сообщения', 'external', 'жду'),
            ('WAIT NONE (проверяю итог)', 'done', 'проверяю'),
            ('wait_none Reason: могу продолжить', 'done', 'могу продолжить'),
        ):
            with self.subTest(text=text):
                agent = self.agent()
                tracker = self.tracker(agent)
                self.ask_and_answer(tracker, agent, text)
                tracker.advance_investigations()
                record = tracker.agents[agent]
                parsed = import_module('modules.idle_guard.probe').parse(text, {}.get)
                self.assertEqual(parsed.kind, kind)
                self.assertIn(reason, parsed.reason)
                self.assertEqual(record.settled, kind == 'done')
                self.assertEqual(record.diagnosis, 'WAITING_LEGIT' if kind == 'external' else 'WAITING')
                self.assertFalse(tracker.questions)
                self.assertFalse(tracker.dependencies)
                self.assertTrue(self.meta_of(self.feed(agent)[-1]).get('no_forward'))
                incoming = self.add(agent, 'Please continue with the next step.', author=self.root)
                tracker.signal('foreign', agent, incoming, None, 0)
                self.assertFalse(record.settled)
                self.assertIsNone(record.diagnosis)

    async def test_mixed_report_reaches_the_emitter(self):
        target = self.agent()
        report = f'WAIT ANY: {target}\nПричина: проверил данные\n## Result\nГотовый отчёт'
        parent = self.acts.kernel_find_activity_atomic(self.root)
        with as_module('tester'), parent.meta.scope(AREA_GLOBAL, 'inference.disable'):
            with as_activity('tester', self.root, self.room_id):
                agent = self.acts.kernel_create_agent_activity_atomic(self.room_id, AgentActivityParams())
            self.put_slot(self.root, agent, tool='create_agent')
            tracker = self.tracker(agent, target)
            self.ask_and_answer(tracker, agent, report)
            self.assertIsNone(self.meta_of(self.feed(agent)[-1]).get('no_forward'))
            await self.acts.kernel_delete_activity_async(agent)
            self.assertIn(report, [self.text_of(message) for message in self.feed(self.root)])

    async def test_conflicting_commands_have_one_clarification(self):
        waiting, target = self.agent(), self.agent()
        tracker = self.tracker(waiting, target)
        answer = f'WAIT EXTERNAL; WAIT ANY: {target}'
        self.ask_and_answer(tracker, waiting, answer)
        tracker.advance_investigations()
        question = tracker.questions[waiting]
        self.assertTrue(question.clarification)
        repeated = self.add(waiting, answer, author=waiting)
        tracker.signal('turn', waiting, repeated, question.question_id, 0)
        tracker.queue_probe_replies()
        tracker.advance_investigations()
        self.assertFalse(tracker.questions)
        self.assertFalse(tracker.dependencies)
        notices = [message for message in self.feed(waiting)
                   if self.text_of(message).startswith('I could not parse your answer.')]
        self.assertEqual(len(notices), 1)

    async def test_only_mixed_wait_reply_counts_as_progress_after_a_nudge(self):
        waiting, target = self.agent(), self.agent()
        tracker = self.tracker(waiting, target)
        record = tracker.agents[waiting]
        work = self.add(waiting, 'Task is complete. The result is ready.', author=waiting)
        tracker.signal('turn', waiting, work, None, 0)
        record.prompted = True
        record.diagnosis = 'SILENT_FINISH'
        record.step = 1
        observe = import_module('modules.idle_guard.observe')
        policy = import_module('modules.idle_guard.policy')
        activity = self.acts.kernel_get_activity_atomic(waiting)
        for text in (f'WAIT ALL: {target}', f'WAIT_ALL: {target}', 'WAIT EXTERNAL', 'WAIT NONE', 'WAIT ANY: typo'):
            with self.subTest(text=text):
                message = self.add(waiting, text, author=waiting)
                tracker.signal('turn', waiting, message, None, 0)
                self.assertEqual(record.step, 1)
                self.assertEqual(record.work_turn, work)
                self.assertEqual(observe.classify(tracker.ctx, activity, record, policy.for_activity(activity))[0],
                                 'SILENT_FINISH')
        message = self.add(waiting, f'WAIT ALL: {target}\n## Result\nГотовый отчёт', author=waiting)
        tracker.signal('turn', waiting, message, None, 0)
        self.assertEqual(record.step, 0)
        self.assertEqual(record.work_turn, message)

    async def test_conversion_is_bound_to_question_message_version_and_deadline(self):
        probe = import_module('modules.idle_guard.probe')
        for condition in ('current', 'edited', 'late', 'other question', 'old epoch'):
            with self.subTest(condition=condition):
                agent = self.agent()
                tracker = self.tracker(agent)
                original = self.add(agent, 'I am waiting.', author=agent)
                tracker.drain()
                self.assertTrue(tracker.start_probe(self.acts.kernel_get_activity_atomic(agent), consume_probe=True))
                tracker.advance_investigations()
                question = tracker.questions[agent]
                answer = self.add(agent, 'It is complicated.', author=agent)
                tracker.drain()
                self.assertEqual(question.answer, answer)
                generation = self.acts.kernel_get_message_atomic(agent, answer).generation_atomic()
                conversion = probe.Conversion(question.question_id, answer, generation)
                question.conversion = conversion
                epoch = tracker.epoch
                if condition == 'edited':
                    with as_module('tester'):
                        self.acts.kernel_exchange_message_content_atomic(agent, answer, (TextChunk('New content.'),))
                elif condition == 'late':
                    question.deadline = tracker.ctx.kernel_create_stopwatch_atomic(0.05)
                    self.assertTrue(await self.wait_for(lambda: question.deadline.expired, 3))
                elif condition == 'other question':
                    conversion = replace(conversion, question_id=original)
                elif condition == 'old epoch':
                    epoch -= 1
                state = import_module('modules.idle_guard.state')
                state.EVENTS.enqueue((epoch, 'parsed', agent, conversion, 'WAIT EXTERNAL', 0.0))
                tracker.drain()
                tracker.queue_probe_replies()
                self.assertEqual(tracker.agents[agent].diagnosis == 'WAITING_LEGIT', condition == 'current')
                self.assertIsNone(self.meta_of(self.feed(agent)[-1]).get('no_forward'))

    async def test_confirmed_departure_is_announced_once_without_idle_threshold(self):
        waiting, departed = self.agent(), self.agent()
        tracker = self.tracker(waiting, departed)
        with as_module('tester'):
            await self.acts.kernel_delete_activity_async(departed)
        tracker.forget(departed)
        work, answer = self.ask_and_answer(tracker, waiting, f'WAIT ANY: {departed} (need a response)')
        tracker.advance_investigations()
        record = tracker.agents[waiting]
        self.assertEqual(record.work_turn, work)
        self.assertEqual(record.last_turn, answer)
        self.assertIsNotNone(record.orphan, self.dump(waiting))
        self.assertTrue(record.orphan.source.current(tracker.ctx))
        self.assertIsNotNone(tracker.fresh_activity(waiting))
        self.assertLess(record.watch.elapsed, tracker.settings.timeout.fixed_first_sec)
        await tracker.consider(waiting, record)
        notes = [m for m in self.feed(waiting) if 'no longer active in your room' in self.text_of(m)]
        self.assertEqual(len(notes), 1, (record.diagnosis, record.step, record.unavailable, self.dump(waiting)))
        self.assertIn(str(departed), self.text_of(notes[0]))
        self.assertEqual((record.step, record.nudges), (1, 1))
        repeated = self.add(waiting, f'My answer — WAIT_ANY: {departed} (still waiting)', author=waiting)
        tracker.signal('turn', waiting, repeated, notes[0].id, 0)
        await tracker.consider(waiting, record)
        self.assertEqual(record.work_turn, work)
        self.assertEqual((record.step, record.nudges), (1, 1))
        self.assertEqual(len([m for m in self.feed(waiting) if 'no longer active in your room' in self.text_of(m)]), 1)
        await self.quiet()

    async def test_mixed_alternatives_keep_live_targets_out_of_an_unconfirmed_cycle(self):
        waiting, live, departed = self.agent(), self.agent(), self.agent()
        tracker = self.tracker(waiting, live, departed)
        with as_module('tester'):
            await self.acts.kernel_delete_activity_async(departed)
        tracker.forget(departed)
        self.ask_and_answer(tracker, waiting, f'WAIT ANY: {departed}, {live} (need a response)')
        self.assertIsNone(tracker.agents[waiting].orphan)
        self.assertNotIn(waiting, tracker.graph_inputs()[0])
        tracker.advance_investigations()
        self.assertIn(live, tracker.questions)
        await self.settle(live)

    async def test_followup_can_reference_context_already_in_addressed_feed(self):
        waiting, live = self.agent(), self.agent()
        reason = 'Please send the draft'
        with as_module('tester'), self.acts.kernel_get_activity_atomic(live).meta.scope(AREA_GLOBAL, 'inference.disable'):
            letter = self.add(live, reason, author=waiting, meta=((AREA_GLOBAL, 'import', 'activity'),))
        await self.quiet()
        tracker = self.tracker(waiting, live)
        self.ask_and_answer(tracker, waiting, f'WAIT_ANY: {live} ({reason})')
        tracker.advance_investigations()
        prompts = [m for m in self.feed(live) if self.meta_of(m).get('inference.from') == 'idle_guard']
        self.assertEqual(len(prompts), 1)
        self.assertIn(str(letter), self.text_of(prompts[0]))
        self.assertNotIn(reason, self.text_of(prompts[0]))
        await self.settle(live)

    async def test_new_input_prevents_publication_from_an_old_answer(self):
        waiting, live = self.agent(), self.agent()
        tracker = self.tracker(waiting, live)
        self.ask_and_answer(tracker, waiting, f'WAIT ANY: {live} (need the result)')
        self.add(waiting, 'The result is now available.', author=live)
        tracker.advance_investigations()
        self.assertFalse([m for m in self.feed(live) if self.meta_of(m).get('inference.from') == 'idle_guard'])
        await self.settle(waiting)

    async def test_unknown_identifier_is_clarified_without_claiming_departure(self):
        waiting = self.agent()
        tracker = self.tracker(waiting)
        missing = AgentActivityId('agent_gamma_0101010103_zsh_timely_plane')
        self.ask_and_answer(tracker, waiting, f'WAIT ANY: {missing}')
        self.assertIsNone(tracker.agents[waiting].orphan)
        tracker.advance_investigations()
        copy = [self.text_of(m) for m in self.feed(waiting) if 'were not found in your room' in self.text_of(m)]
        self.assertEqual(len(copy), 1, self.dump(waiting))
        self.assertIn(str(missing), copy[0])
        await self.settle(waiting)

    async def test_expired_reply_keeps_work_turn_and_consumed_probe(self):
        waiting, busy = self.agent(), self.agent()
        tracker = self.tracker(waiting, busy)
        limits = replace(tracker.settings.deadlock, answer_timeout_sec=1)
        tracker.settings = replace(tracker.settings, deadlock=limits)
        meta = self.acts.kernel_get_activity_atomic(busy).meta
        with as_module('tester'):
            meta.set(AREA_GLOBAL, 'inference.phase', 'queued')
        try:
            work, _ = self.ask_and_answer(tracker, waiting, f'WAIT_ANY: {busy} (need a reply)')
            tracker.advance_investigations()
            self.assertNotIn(busy, tracker.questions)
        finally:
            with as_module('tester'):
                meta.try_delete(AREA_GLOBAL, 'inference.phase')
        observation = tracker.dependencies[waiting]
        self.assertTrue(await self.wait_for(lambda: observation.shelf_life.expired, 4))
        self.assertNotIn(waiting, tracker.graph_inputs()[0])
        record = tracker.agents[waiting]
        self.assertEqual((record.work_turn, record.diagnosis, record.step), (work, 'WAITING', 1))
        self.assertTrue(record.probed)
        self.assertNotIn(waiting, tracker.investigations)


class SilentFinishTest(_IdleGuardStand):
    async def test_finished_prose_gets_a_finish_task_reminder(self):
        agent = self.agent()
        self.add(agent, 'Task is complete. The result is ready.', author=agent)

        def reminder():
            return any('call finish_task with the result' in self.text_of(message)
                       and self.meta_of(message).get('inference.from') == 'idle_guard' for message in self.feed(agent))

        self.assertTrue(await self.wait_for(reminder, 40), self.dump(agent))
        await self.settle(agent, answers=1)


class StructuredFinishTest(_IdleGuardStand):
    ANSWER = 'Проверил каждую строку.'
    SCRIPT = ([{'content': f'tool: finish_task\nanswer: {ANSWER}'}],)

    async def test_report_gets_finish_reminder_and_reaches_parent(self):
        parent = self.acts.kernel_find_activity_atomic(self.root)
        agent = self.agent()
        self.add(agent, right_text('finish_task'), author=self.root, meta=((AREA_GLOBAL, 'type', 'tool'),))
        self.add(agent, f'## Status\ndone\n\n## Result\n{self.ANSWER}', author=agent)

        with as_module('tester'), parent.meta.scope(AREA_GLOBAL, 'inference.disable'):
            self.assertTrue(await self.wait_for(lambda: not self.acts.kernel_activity_exists_atomic(agent), 40))
            self.assertIn('call finish_task with the result', self.request(0)['messages'][-1]['content'])
            self.assertIn(self.ANSWER, [self.text_of(message) for message in self.feed(self.root)])
        self.assert_no_warnings(self.kernel)

    async def test_diagnoses_use_report_header_and_whole_wait_words(self):
        state = import_module('modules.idle_guard.state')
        observe = import_module('modules.idle_guard.observe')
        scanner = import_module('modules.idle_guard.scanner')
        agent = self.agent()
        await self.quiet()  # Дать инференсу обработать рождение агента с пустой лентой.
        activity = self.acts.kernel_find_activity_atomic(agent)
        default = state.POLICIES['default']
        cases = (
            ('\n  ## STATUS\n\n  Done  \n\n## Result\nЯ жду результата.', 'SILENT_FINISH'),
            (self.ANSWER, 'UNKNOWN_IDLE'),
            ('Я ЖДУ, пока придёт ответ.', 'WAITING'),
            ('Ожидаю.', 'WAITING'),
            ('Жду2, жду_ответ, дожду, предожидаю', 'UNKNOWN_IDLE'),
            ('I am waiting for the result.', 'WAITING'),
            ('Мы ожидаем ответа.', 'WAITING'),
            ('等待回复。', 'WAITING'),
            ('## Status\npartial', 'UNKNOWN_IDLE'),
            ('## Status\nblocked', 'UNKNOWN_IDLE'),
            ('## Status\nfailed', 'UNKNOWN_IDLE'),
            ('> ## Status\n> done', 'UNKNOWN_IDLE'),
            ('Проверка отчёта\n\n## Status\ndone', 'UNKNOWN_IDLE'),
        )
        with as_module('tester'), activity.meta.scope(AREA_GLOBAL, 'inference.disable'):
            for content, diagnosis in cases:
                with self.subTest(content=content):
                    turn = self.add(agent, content, author=agent)
                    record = scanner.Agent(self.room_id, None, last_turn=turn)
                    self.assertEqual(observe.classify(state.CTX, activity, record, default)[0], diagnosis)
                    if diagnosis == 'WAITING':
                        chosen = replace(default, allow_wait=True)
                        self.assertEqual(observe.classify(state.CTX, activity, record, chosen)[0], 'INSTRUCTED_WAIT')
            tracker = scanner.Tracker(state.CTX, state.SETTINGS)
            previous = self.add(agent, 'Проверяю строки.', author=agent)
            current = self.add(agent, self.ANSWER, author=agent)
            self.assertTrue(tracker.new_progress(agent, current, previous))
        self.assert_no_warnings(self.kernel)


class IdleGuardThresholdTest(_IdleGuardStand):
    IDLE_SETTINGS = '[timeout]\nfixed_first_sec = 600\n'

    async def test_threshold_uses_shipped_default_override_and_adaptive_samples(self):
        schema = import_module('modules.idle_guard.schema')
        policy = import_module('modules.idle_guard.policy')
        state = import_module('modules.idle_guard.state')
        with as_module('tester'):
            shipped = await self.kernel.modules.kernel_read_default_settings_async('idle_guard')
        self.assertEqual(shipped.get('timeout.fixed_first_sec'), 300)
        self.assertEqual(shipped.node('timeout.fixed_first_sec').markup['default'], 300)
        self.assertEqual(schema.Timeout().fixed_first_sec, 300)
        self.assertEqual(state.SETTINGS.timeout.fixed_first_sec, 600)

        chosen = state.POLICIES['default']
        samples = (80, 100, 120, 140)
        for mode in ('fixed', 'auto', 'adaptive'):
            for config, fallback in ((schema.Settings(), 300), (state.SETTINGS, 600)):
                with self.subTest(mode=mode, fallback=fallback):
                    settings = replace(config, timeout=replace(config.timeout, mode=mode))
                    for count in range(4):
                        self.assertEqual(policy.threshold(settings, chosen, samples[:count]), fallback)
                    self.assertEqual(policy.threshold(settings, chosen, samples), fallback if mode == 'fixed' else 330)
