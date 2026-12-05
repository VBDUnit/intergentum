# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Чтение наблюдаемых фактов. Публикация сообщения по поколению прочитанной ленты."""
from dataclasses import dataclass

from kernel.activities.errors import ActivityNotFoundError, FeedRangeError, MessageNotFoundError
from kernel.entities.activity import AgentActivity
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message, MessageSnapshot
from kernel.entities.meta import AREA_GLOBAL, MetaMutation, OP_SET
from kernel.entities.predicates import COND_EQUALS, KIND_EMPTY, KIND_NON_EMPTY, MessagePredicate, SearchOptions
from kernel.events.errors import EventVetoedError
from kernel.modules.errors import (ModuleNotLoadedError, ModuleUnloadingError, PublicFunctionClassError,
                                   PublicFunctionNotFoundError)
from kernel.modules.model import FUNCTION_ATOMIC, FUNCTION_NON_ATOMIC
from modules.idle_guard import state

SLOTS = MessagePredicate(kind=KIND_EMPTY, meta_key='answer', meta_condition=COND_EQUALS, meta_value=True)
OWN_FEED = SearchOptions(stop_at_start=True)
LATEST_OWN_FEED = SearchOptions(stop_at_start=True, backwards=True)
PROTOCOL_SECTIONS = frozenset(('probe', 'probe_context', 'clarify', 'clarify_missing', 'orphan_known'))
LATEST_NON_EMPTY = MessagePredicate(kind=KIND_NON_EMPTY)
# Для восстановления последнего хода после загрузки. Живые ходы приходят событиями.
RESTORED_TAIL = 128


def active(activity):
    return (isinstance(activity, AgentActivity) and activity.meta.find_visible(state.EXPECTED)[1] is not True
            and not activity.meta.is_in_scope(AREA_GLOBAL, state.DISABLE))


def generating(activity):
    return activity.meta.find_visible(state.PHASE)[1] is not None


def finish_task_denied(ctx, agent):
    """Исключать агента по вердикту распознавателя для зарегистрированного тула."""
    if not state.SETTINGS.scan.ignore_without_finish_task:
        return False
    name = 'recognizer_is_tool_allowed'
    try:
        if not ctx.kernel_module_exists_atomic('recognizer') or not any(
            fn.name == name and fn.function_class == FUNCTION_ATOMIC
            for fn in ctx.kernel_get_module_public_functions_atomic('recognizer')
        ):
            return False
        verdict = ctx.kernel_call_module_function_atomic('recognizer', name, agent, 'finish_task')
    except (ActivityNotFoundError, ModuleNotLoadedError, ModuleUnloadingError, PublicFunctionClassError,
            PublicFunctionNotFoundError):
        return False
    return verdict['allowed'] is False and verdict['reason'] != 'unknown'


def slots(ctx, activity_id):
    return tuple((message.id, message.author) for _, message in
                 ctx.kernel_collect_messages_ascending_atomic(activity_id, SLOTS, OWN_FEED))


def infer_unavailable(ctx, agent):
    name = 'inference_can_serve'
    if ctx.kernel_module_exists_atomic('inference') and any(
        fn.name == name and fn.function_class == FUNCTION_NON_ATOMIC
        for fn in ctx.kernel_get_module_public_functions_atomic('inference')
    ):
        ok, reason = ctx.kernel_call_module_function_non_atomic('inference', name, agent)
        if not ok and reason != 'disable':
            return reason
    return None


def wait_target(ctx, execution):
    name = 'get_active_wait_target'
    if ctx.kernel_module_exists_atomic('basic_tools') and any(
        fn.name == name and fn.function_class == FUNCTION_ATOMIC
        for fn in ctx.kernel_get_module_public_functions_atomic('basic_tools')
    ):
        return ctx.kernel_call_module_function_atomic('basic_tools', name, execution)
    return None


def text(message):
    return '\n'.join(chunk.text for chunk in message.chunks if isinstance(chunk, TextChunk)
                     and chunk.meta.find_visible('inference.field')[1] not in ('thinking', 'tool_calls')).strip()


def meta(message, name):
    return next((value for key, value in message.meta if key.name == name), None)


def message_snapshot(ctx, activity_id, message_id):
    if message_id is None:
        return None
    try:
        message = ctx.kernel_get_message_atomic(activity_id, message_id)
        generation = message.generation_atomic()
        snapshot = MessageSnapshot(message.id, message.author, message.time, message.meta.pairs(),
                                   message.chunks_non_atomic(), generation, message.is_deleted)
        return snapshot if not snapshot.deleted and message.generation_atomic() == generation else None
    except (ActivityNotFoundError, MessageNotFoundError):
        return None


def initial_feed(ctx, agent, restored):
    try:
        length = ctx.kernel_get_feed_length_atomic(agent)
        feed = ctx.kernel_get_feed_snapshot_non_atomic(agent, from_index=max(0, length - RESTORED_TAIL))
    except (ActivityNotFoundError, FeedRangeError):
        return None, False, False
    turn, diagnostic_tail = None, False
    if restored:
        for index in range(len(feed.messages) - 1, -1, -1):
            message = feed.messages[index]
            if (message.author != agent or not message.chunks or meta(message, state.STREAM) is True
                    or meta(message, 'inference.author_override') not in (None, agent.value)):
                continue
            anchor = feed.messages[index - 1] if index else None
            if (meta(message, 'no_forward') is True and anchor is not None
                    and meta(anchor, 'inference.from') == 'idle_guard'):
                diagnostic_tail = True
                continue
            turn = message.id
            break
    task = any(message.author != agent and message.chunks and not meta(message, 'no_forward')
               and meta(message, 'type') not in ('system', 'tool', 'tool_names_batch') for message in feed.messages)
    return turn, task, diagnostic_tail


def classify(ctx, activity, record, chosen):
    failure = activity.meta.find_visible('inference.generation_failed')[1]
    if isinstance(failure, dict):
        return 'GENERATION_FAILED', failure.get('kind', 'unknown')
    if record.unavailable is not None:
        return 'PROVIDER_DOWN', record.unavailable
    if record.empty:
        return 'EMPTY_GENERATION', None
    message = message_snapshot(ctx, activity.id, record.work_turn)
    if message is None:
        return 'UNKNOWN_IDLE', None
    if meta(message, 'recognizer.malformed_suspect'):
        return 'MALFORMED_CALL', None
    if meta(message, state.INTERRUPTED):
        return 'EMPTY_GENERATION', None
    content = text(message)
    lines = filter(None, map(str.strip, content.splitlines()))
    if next(lines, '').casefold() == '## status' and next(lines, '').casefold() == 'done':
        return 'SILENT_FINISH', None
    if state.BANKS.matches('wait', content):
        return ('INSTRUCTED_WAIT' if chosen.allow_wait else 'WAITING'), None
    if content and state.BANKS.matches('finish', content):
        return 'SILENT_FINISH', None
    return 'UNKNOWN_IDLE', None


@dataclass(frozen=True)
class Source:
    activity: object
    message: object
    generation: int
    question: object = None
    feed_generation: int | None = None

    def current(self, ctx, *, publishing=False):
        try:
            if self.question is not None:
                ctx.kernel_get_message_atomic(self.activity, self.question)
            if (publishing and self.feed_generation is not None
                    and ctx.kernel_get_feed_generation_atomic(self.activity) != self.feed_generation):
                return False
            message = ctx.kernel_get_message_atomic(self.activity, self.message)
            return message.generation_atomic() == self.generation
        except (ActivityNotFoundError, MessageNotFoundError):
            return False


@dataclass(frozen=True)
class Publication:
    epoch: int
    leaf: bool
    sources: tuple
    departed: tuple
    missing: tuple


def reply_source(ctx, agent, message, generation, question):
    try:
        feed_generation = ctx.kernel_get_feed_generation_atomic(agent)
        last = ctx.kernel_find_message_ascending_atomic(agent, LATEST_NON_EMPTY, LATEST_OWN_FEED)
    except ActivityNotFoundError:
        return None
    if last is not None and last[1].id == message:
        source = Source(agent, message, generation, question, feed_generation)
        if source.current(ctx, publishing=True):
            return source
    return None


def delivered_context(ctx, target, source, reason):
    """Ссылка на уже доставленный адресату текст с тем же пояснением."""
    predicate = MessagePredicate(author=source, meta_key='import', meta_condition=COND_EQUALS,
                                 meta_value='activity')
    try:
        found = ctx.kernel_find_message_ascending_atomic(target, predicate, LATEST_OWN_FEED)
    except ActivityNotFoundError:
        return None
    if found is None:
        return None
    message = message_snapshot(ctx, target, found[1].id)
    normalized = ' '.join(reason.split()).casefold()
    if (message is None or not normalized or meta(message, 'inference.hide_from') is True
            or normalized not in ' '.join(text(message).split()).casefold()):
        return None
    return Source(target, message.id, message.generation)


def publish(ctx, epoch, target, section, *, interrupt=None, expected_generation=None,
            sources=(), departed=(), missing=(), followup=False, **fields):
    if epoch != state.EPOCH.get() or ctx.kernel_is_snapshot_loading_atomic() or ctx.kernel_is_world_paused_atomic():
        return None
    activity = ctx.kernel_find_activity_atomic(target)
    if not active(activity) or generating(activity):
        return None
    message = Message((TextChunk(state.BANKS.render(ctx, section, **fields)),))
    # Реплика собеседника даёт инференсу повод продолжить после последнего ответа агента.
    message.meta.set_many(AREA_GLOBAL, (('no_forward', True), ('inference.from', 'idle_guard')))
    leaf = section in PROTOCOL_SECTIONS or followup
    if leaf:
        message.meta.set(AREA_GLOBAL, state.PROTOCOL, True)
    try:
        generation = (ctx.kernel_get_feed_generation_atomic(target) if expected_generation is None
                      else expected_generation)
        blocked = slots(ctx, target)
        if blocked and (interrupt is None or tuple(author for _, author in blocked) != (interrupt,)):
            return None
        if interrupt is not None and (not blocked or wait_target(ctx, interrupt) is None):
            return None
        state.WRITES.set(message, Publication(epoch, leaf, sources, departed, missing))
        try:
            return ctx.kernel_cas_add_message_atomic(generation, target, message).result
        finally:
            state.WRITES.try_remove(message)
    except (ActivityNotFoundError, EventVetoedError):
        return None


def mark_probe_reply(ctx, agent, reply):
    mutation = MetaMutation(OP_SET, AREA_GLOBAL, 'no_forward', 'idle_guard', value=True)
    try:
        result = ctx.kernel_cas_change_message_meta_atomic(reply.generation, agent, reply.id, mutation)
        return result.generation if result.applied else None
    except (ActivityNotFoundError, MessageNotFoundError, EventVetoedError):
        return None
