# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Триггер сжатия (арх справочный блок §5): задача на агента — ожидание его работающих тулов (прямых детей, ровно
одно поколение; комнаты — по `wait_rooms`) до `wait_timeout`, затем `compress_feed` модуля сжатия по процедуре 060
диапазоном от начала до сообщения перед сохранённым хвостом. Жмём и по истечении ожидания — безопасно по
построению: незаполненные слоты защищены `compress.disable`, ответы тулов лягут после диапазона. Провал — WARNING
`autocompress.compress_failed`; гистерезис ставится на любом исходе, ошибки модуля сжатия — тоже (не молотим)."""
from kernel.activities import ActivityNotFoundError, FeedRangeError, MessageNotFoundError
from kernel.clock import ClockWaitAbandonedError
from kernel.entities.activity import RoomActivity, ToolActivity
from kernel.entities.meta import AREA_GLOBAL, AREA_SEMILOCAL
from kernel.modules import FUNCTION_ASYNC, FUNCTION_NON_ATOMIC
from kernel.notifications import SEVERITY_WARNING
from modules.autocompress import state

COMPRESS = 'compress'
COMPRESS_FEED = 'compress_feed'
CONTEXT_WINDOW = 'compress_get_context_window'
DISABLE_KEY = 'compress.disable'
CANCELLED = 'cancelled'


def start(ctx, activity, record):
    """Одно сжатие агента за раз: отметка «в работе» ставится до задачи и снимается её `finally`. Задачи модуля
    отменяет ядро перед `unload`."""
    if state.RUNNING.try_add(activity, True):
        ctx.kernel_spawn_task_non_atomic(compress_async, activity, record,
                                         name=f'autocompress: сжатие {activity.id.value}')


def _busy(ctx, agent_id):
    """Работающие тулы, вызванные самим агентом: эмиттер — он (внуки не ждутся)."""
    rooms = state.SETTINGS.waiting.wait_rooms
    for child_id in ctx.kernel_get_child_activities_atomic(agent_id):
        child = ctx.kernel_find_activity_atomic(child_id)
        if isinstance(child, ToolActivity) and (rooms or not isinstance(child, RoomActivity)):
            return True
    return False


async def _wait_tools_async(ctx, activity):
    """Ждать тулы агента до `wait_timeout` секундомером ядра; `False` — модуль выгружается или агента нет."""
    waiting = state.SETTINGS.waiting
    agent_id = activity.id
    alive = lambda: ctx.is_alive and ctx.kernel_find_activity_atomic(agent_id) is activity
    if not waiting.wait_tools or not waiting.wait_timeout:
        return alive()
    deadline = ctx.kernel_create_stopwatch_atomic(waiting.wait_timeout)
    while alive() and _busy(ctx, agent_id) and not deadline.expired:
        step = ctx.kernel_create_stopwatch_atomic(deadline.period)
        try:
            stopped = await step.wait_async(state.STOP, sanity=alive)
        except ClockWaitAbandonedError:
            return False
        if stopped:
            return False
    return alive() and not state.STOP.is_set()


def context_window(ctx, agent_id):
    """`(окно, известно_ли)` по процедуре 060; модуля сжатия нет — `(None, False)`: только абсолютный порог."""
    if not ctx.kernel_module_exists_atomic(COMPRESS) or not any(
            info.name == CONTEXT_WINDOW and info.function_class == FUNCTION_NON_ATOMIC
            for info in ctx.kernel_get_module_public_functions_atomic(COMPRESS)):
        return None, False
    window, known = ctx.kernel_call_module_function_non_atomic(COMPRESS, CONTEXT_WINDOW, agent_id)
    return window, known


def counted_messages(ctx, agent_id, previous):
    """Упорядоченные оценки ленты, с переиспользованием только совпавших поколений."""
    fresh = {}
    for message_id, generation in ctx.kernel_get_feed_generations_atomic(agent_id):
        cached = previous.get(message_id)
        if cached is not None and cached[0] == generation:
            fresh[message_id] = cached
            continue
        try:
            message = ctx.kernel_get_message_atomic(agent_id, message_id)
        except MessageNotFoundError:
            continue
        if any(key.area == AREA_SEMILOCAL and key.owner == COMPRESS and key.name == 'compress.old_chunks'
               and value is True for key, value in message.meta.pairs()):
            continue
        tokens, uncounted = ctx.kernel_get_message_tokens_non_atomic(message)
        fresh[message_id] = (generation, tokens, bool(uncounted))
    return fresh


def _range_end(messages, window, thresholds):
    """Число сообщений перед более длинным из токенного и численного хвостов."""
    budget = max(int((window or 0) * thresholds.keep_last_percent_of_tokens / 100),
                 thresholds.keep_last_min_count_tokens)
    token_tail = 0
    if budget:
        for _, tokens, uncounted in reversed(messages.values()):
            if uncounted or tokens > budget:
                break
            budget -= tokens
            token_tail += 1
    return max(0, len(messages) - max(token_tail, thresholds.keep_last_n))


def _protected(ctx, agent_id, ids):
    messages = ctx.kernel_get_feed_messages_non_atomic(agent_id)
    return {message.id for message in messages if message.id in ids and message.meta.is_in_scope(AREA_GLOBAL, DISABLE_KEY)}


def compress_callable(ctx):
    return ctx.kernel_module_exists_atomic(COMPRESS) and any(
        info.name == COMPRESS_FEED and info.function_class == FUNCTION_ASYNC
        for info in ctx.kernel_get_module_public_functions_atomic(COMPRESS))


async def compress_async(activity, record):
    ctx = state.CTX
    agent_id = activity.id
    generation = None
    protected = set()
    try:
        if not await _wait_tools_async(ctx, activity) or not compress_callable(ctx):
            return None
        observed = ctx.kernel_get_feed_generation_atomic(agent_id)
        messages = counted_messages(ctx, agent_id, record.messages)
        window, _ = context_window(ctx, agent_id)
        end = _range_end(messages, window, state.SETTINGS.thresholds)
        ids = list(messages)[:end]
        if ids:
            protected = _protected(ctx, agent_id, set(ids))
        if ctx.kernel_get_feed_generation_atomic(agent_id) != observed \
                or ctx.kernel_find_activity_atomic(agent_id) is not activity:
            return None
        generation = observed
        if not ids:
            return None
        before = sum(tokens for _, tokens, _ in messages.values())
        try:
            report = await ctx.kernel_call_module_function_async(COMPRESS, COMPRESS_FEED, agent_id, None, ids[-1],
                                                                 state.SETTINGS.compress.policy_name or None,
                                                                 exclusive=True, expected_activity=activity)
        except FeedRangeError:
            # Пока сжатие открывало политику, граница исчезла. Следующий тик выберет новый диапазон.
            generation = None
            return None
        if report['outcome'] == CANCELLED:
            generation = None
            return None
        if not report['success']:
            ctx.kernel_notify_atomic(SEVERITY_WARNING, 'autocompress.compress_failed', {
                'text': f'сжатие ленты {agent_id.value} не достигло целей ({report["outcome"]}: {report["reason"]}); '
                        f'следующее — не раньше, чем лента изменится и пройдёт пауза между сжатиями',
                'activity': agent_id.value, 'outcome': report['outcome'], 'tokens_before': before})
        return None
    except ActivityNotFoundError:
        return None
    finally:
        try:
            if generation is not None and ctx.is_alive and ctx.kernel_find_activity_atomic(agent_id) is activity:
                latest = ctx.kernel_get_feed_generation_atomic(agent_id)
                released = protected and _protected(ctx, agent_id, protected) != protected
                record.compressed_generation = generation if released else latest
                cooldown = state.SETTINGS.thresholds.cooldown_seconds
                record.cooldown = ctx.kernel_create_stopwatch_atomic(cooldown) if cooldown else None
        finally:
            state.RUNNING.try_remove(activity)
