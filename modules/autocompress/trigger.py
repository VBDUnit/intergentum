# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Триггер сжатия (арх справочный блок §5): задача на агента — ожидание его работающих тулов (прямых детей, ровно
одно поколение; комнаты — по `wait_rooms`) до `wait_timeout`, затем `compress_feed` модуля сжатия по процедуре 060
диапазоном «от начала до сообщения перед последними `keep_last_n`». Жмём и по истечении ожидания — безопасно по
построению: незаполненные слоты защищены `compress.disable`, ответы тулов лягут после диапазона. Провал — WARNING
`autocompress.compress_failed`; гистерезис ставится на любом исходе, ошибки модуля сжатия — тоже (не молотим)."""
from kernel.entities.activity import RoomActivity, ToolActivity
from kernel.modules import FUNCTION_ASYNC
from kernel.notifications import SEVERITY_WARNING
from modules.autocompress import state

COMPRESS = 'compress'
COMPRESS_FEED = 'compress_feed'
CANCELLED = 'cancelled'


def start(ctx, key, agent_id, record):
    """Одно сжатие агента за раз: отметка «в работе» ставится до задачи и снимается её `finally`. Задачи модуля
    отменяет ядро перед `unload`."""
    if state.RUNNING.try_add(key, True):
        ctx.kernel_spawn_task_non_atomic(compress_async, key, agent_id, record,
                                         name=f'autocompress: сжатие {agent_id.value}')


def _busy(ctx, agent_id):
    """Работающие тулы, вызванные самим агентом: эмиттер — он (внуки не ждутся)."""
    rooms = state.SETTINGS.waiting.wait_rooms
    for child_id in ctx.kernel_get_child_activities_atomic(agent_id):
        child = ctx.kernel_find_activity_atomic(child_id)
        if isinstance(child, ToolActivity) and (rooms or not isinstance(child, RoomActivity)):
            return True
    return False


async def _wait_tools_async(ctx, agent_id):
    """Ждать тулы агента до `wait_timeout` секундомером ядра; `False` — модуль выгружается или агента нет."""
    waiting = state.SETTINGS.waiting
    alive = lambda: ctx.is_alive and ctx.kernel_find_activity_atomic(agent_id) is not None
    if not waiting.wait_tools or not waiting.wait_timeout:
        return alive()
    deadline = ctx.kernel_create_stopwatch_atomic(waiting.wait_timeout)
    while alive() and _busy(ctx, agent_id) and not deadline.expired:
        step = ctx.kernel_create_stopwatch_atomic(deadline.period)
        if await step.wait_async(state.STOP, sanity=lambda: ctx.is_alive):
            return False
    return alive() and not state.STOP.is_set()


def _range_end(ctx, agent_id):
    """Последнее сообщение диапазона — перед хвостом `keep_last_n`; сжимать нечего — `None`."""
    ids = [message_id for message_id, _ in ctx.kernel_get_feed_generations_atomic(agent_id)]
    end = len(ids) - state.SETTINGS.thresholds.keep_last_n
    return ids[end - 1] if end > 0 else None


def compress_callable(ctx):
    return ctx.kernel_module_exists_atomic(COMPRESS) and any(
        info.name == COMPRESS_FEED and info.function_class == FUNCTION_ASYNC
        for info in ctx.kernel_get_module_public_functions_atomic(COMPRESS))


async def compress_async(key, agent_id, record):
    ctx = state.CTX
    try:
        if not await _wait_tools_async(ctx, agent_id):
            return None
        end = _range_end(ctx, agent_id)
        if end is None or not compress_callable(ctx):
            return None
        before = record.total
        report = await ctx.kernel_call_module_function_async(COMPRESS, COMPRESS_FEED, agent_id, None, end,
                                                             state.SETTINGS.compress.policy_name or None)
        if not report['success'] and report['outcome'] != CANCELLED:
            ctx.kernel_notify_atomic(SEVERITY_WARNING, 'autocompress.compress_failed', {
                'text': f'сжатие ленты {agent_id.value} не достигло целей ({report["outcome"]}: {report["reason"]}); '
                        f'следующее — не раньше, чем лента изменится и пройдёт пауза между сжатиями',
                'activity': agent_id.value, 'outcome': report['outcome'], 'tokens_before': before})
        return None
    finally:
        try:
            if ctx.is_alive and ctx.kernel_find_activity_atomic(agent_id) is not None:
                record.compressed_generation = ctx.kernel_get_feed_generation_atomic(agent_id)
                cooldown = state.SETTINGS.thresholds.cooldown_seconds
                record.cooldown = ctx.kernel_create_stopwatch_atomic(cooldown) if cooldown else None
        finally:
            state.RUNNING.try_remove(key)
