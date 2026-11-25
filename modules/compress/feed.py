# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`compress_feed` — сжатие куска живой ленты (арх справки §6 «Транзакционность», §7а «Отбой по смерти цели», §8б
«Пауза»; ТЗ `module_compress` С3).

1. **Заморозка**: снимок куска ленты (снимки сообщений с поколениями) — вся работа идёт над ним, живая лента не
   мутируется (LLM-фазы идут минутами, в ленту за это время законно пишут).
2. **Машина** (`runner`) над снимком; несжимаемые (`compress.disable > 0`) — на своих местах.
3. **Вливание** — одна атомарная операция ядра: замена куска с раскладкой (040, Я1/Я1-бис): несжимаемые и
   нетронутые — их id (живые сообщения остаются как есть: слот тула, заполненный пересылкой за время сжатия, остаётся
   заполненным), сообщения с новыми чанками — парой `(id, чанки)`, результаты слияния — новыми сообщениями. Сверка
   циклом «прочитал → сверил → CAS»: поколение ленты, затем поколения её сообщений; сжимаемые не менялись и в куске нет
   чужих — `kernel_cas_replace_feed_range_atomic` с поколением ленты. Лента сдвинулась между чтением и CAS (дописал
   стрим, заполнился слот) — перечитать, пересжимать не нужно. Изменилось сжимаемое, исчез якорь, в куске новое — по
   `[transaction].on_lost_anchor`: `retry_once` — перезаморозить и сжать заново один раз, `cancel` — отказ.
4. **Провал политики** — вливания нет, лента не тронута.

Отбой: на время операции — синхронная подписка на «активность удалена» (цель — фильтром): смерть цели отменяет задачу
сжатия (идущие эффекторы отменяются вместе с ней; служебные комнаты LLM-эффектор сносит сам). Сторож длительности —
секундомер ядра (пауза мира его замораживает), фора после паузы; превышение — WARNING без прерывания. Пауза мира:
новая операция ждёт её снятия (на паузе операции не рождаются, идущая доедает)."""
import asyncio

from kernel.activities import ACTIVITY_DELETED_EVENT, FeedRangeError
from kernel.events import FORM_SYNC
from kernel.globals import WORLD_RESUMED
from kernel.entities.chunks import BinaryChunk
from kernel.entities.meta import AREA_GLOBAL
from kernel.entities.message import Message
from kernel.notifications import SEVERITY_WARNING
from kernel.modules.errors import ModuleUnloadingError
from modules.compress import catalog, jobs, originals, report as reports, runner, state
from sync.async_floor import AsyncManualResetEvent

ANCHOR_LOST = 'compress.anchor_lost'
#: Метка «ленту этой активности сейчас жмут» (глобальная, владелец — сжатие; реестр 120 §4).
RUNNING_KEY = 'compress.running'
DURATION_EXCEEDED = 'compress.duration_exceeded'
RETRY_ONCE = 'retry_once'
#: Попыток CAS подряд, когда лента сдвигается между чтением и вливанием (стрим пишет в соседнее сообщение): каждая —
#: микросекунды под замком; столько подряд проигрышей значит, что лента не успокаивается, — честный отказ.
CAS_ATTEMPTS = 200
CANCELLED = 'cancelled'
CHANGED = 'changed'


class _Operation:
    """Одна операция сжатия ленты: задача машины, её отмена смертью цели и отметка «мир снимал паузу» для форы
    сторожа (событие ядра, как у сторожа инференса)."""

    def __init__(self, ctx, activity_id):
        self.ctx = ctx
        self.activity_id = activity_id
        self.handle = None
        self.dead = False
        self.saw_pause = False

    def on_world_resumed(self, payload):
        self.saw_pause = True
        return None

    def on_activity_deleted(self, payload):
        """Синхронно, внутри удаления: цель умерла — отменить задачу машины (токены не жгутся дальше)."""
        if payload.activity_id != self.activity_id:
            return None
        self.dead = True
        if self.handle is not None:
            self.handle.cancel()
        return None


def _freeze(ctx, activity_id, from_id, to_id):
    """Снимок куска и несжимаемые в нём. Несжимаемость решает правило ядра на живых сообщениях (`is_in_scope`), их
    читают после снимка: защиту, поставленную между ними, сжатие уважает (сообщение останется живым); снятую —
    увидит сверка поколений при вливании (мета — часть поколения)."""
    snapshot = ctx.kernel_get_feed_snapshot_non_atomic(activity_id)
    messages = snapshot.messages
    if not messages:
        return (), frozenset()
    ids = [message.id for message in messages]
    for anchor in (from_id, to_id):
        if anchor is not None and anchor not in ids:
            raise FeedRangeError(f'якоря {anchor.value} нет в ленте {activity_id.value}')
    start = ids.index(from_id) if from_id is not None else 0
    end = ids.index(to_id) if to_id is not None else len(ids) - 1
    if end < start:
        raise FeedRangeError(f'якоря диапазона в обратном порядке: {from_id.value} после {to_id.value}')
    frozen = messages[start:end + 1]
    wanted = {message.id for message in frozen}
    excluded = frozenset(message.id for message in ctx.kernel_get_feed_messages_non_atomic(activity_id)
                         if message.id in wanted and runner.is_disabled(message))
    return frozen, excluded


def _layout(entries):
    layout = []
    for entry in entries:
        if entry.is_new:
            layout.append(Message(tuple(entry.chunks)))
        elif entry.changed and not entry.excluded:
            layout.append((entry.origin.id, tuple(entry.chunks)))
        else:
            layout.append(entry.origin.id)
    return layout


def _fits(ctx, activity_id, frozen, excluded):
    """Сверка с живой лентой: `(поколение ленты, годен ли кусок)`. Кусок годен, если его якоря на месте, внутри нет
    чужих сообщений, а сжимаемые не менялись (несжимаемые меняться вправе — их не трогаем)."""
    generation = ctx.kernel_get_feed_generation_atomic(activity_id)
    live = ctx.kernel_get_feed_generations_atomic(activity_id)
    ids = [message_id for message_id, _ in live]
    first, last = frozen[0].id, frozen[-1].id
    if first not in ids or last not in ids:
        return generation, False
    span = live[ids.index(first):ids.index(last) + 1]
    expected = {message.id: message for message in frozen}
    if len(span) != len(frozen) or any(message_id not in expected for message_id, _ in span):
        return generation, False
    for message_id, current in span:
        message = expected[message_id]
        if message_id not in excluded and current != message.generation:
            return generation, False
    return generation, True


def apply_if_current_atomic(activity, generation, first, last, layout):
    ctx = state.CTX
    return ctx.kernel_find_activity_atomic(activity.id) is activity and ctx.kernel_cas_replace_feed_range_atomic(
        generation, activity.id, first, last, layout)


def _commit(ctx, activity, frozen, excluded, entries, *, preserve_binary_originals):
    """Вливание циклом «прочитал → сверил → CAS»: `True` — влито; `False` — кусок изменился (решает вызывающий)."""
    activity_id = activity.id
    layout = _layout(entries)
    changed = len(layout) != len(frozen) or any(entry.changed or entry.is_new for entry in entries)
    preserve = preserve_binary_originals and changed and any(
        isinstance(chunk, BinaryChunk)
        for message in frozen if message.id not in excluded
        for chunk in message.chunks)
    for _ in range(CAS_ATTEMPTS):
        if ctx.kernel_find_activity_atomic(activity_id) is not activity:
            return False
        generation, fits = _fits(ctx, activity_id, frozen, excluded)
        if not fits:
            return False
        planned = layout
        if preserve:
            snapshot = ctx.kernel_get_feed_snapshot_non_atomic(activity_id, light=True)
            if snapshot.generation != generation:
                continue
            planned = originals.preserve(ctx, frozen, excluded, layout, snapshot)
        try:
            outcome = ctx.kernel_call_module_function_atomic(
                'compress', 'compress_apply_if_current', activity, generation, frozen[0].id, frozen[-1].id, planned)
        except FeedRangeError:
            return False
        if outcome:
            return True
    return False


async def _watch(ctx, operation, done):
    """Сторож живого времени (секундомер ядра — пауза мира его замораживает): лимит, а если мир снимал паузу —
    ещё фора; не успели — WARNING, операция не прерывается."""
    limits = state.SETTINGS.limits
    if await ctx.kernel_create_stopwatch_atomic(limits.max_duration_sec).wait_async(done):
        return
    if operation.saw_pause and limits.pause_resume_grace_sec > 0:
        if await ctx.kernel_create_stopwatch_atomic(limits.pause_resume_grace_sec).wait_async(done):
            return
    ctx.kernel_notify_atomic(SEVERITY_WARNING, DURATION_EXCEEDED, {
        'text': f'сжатие ленты идёт дольше {limits.max_duration_sec} с живого времени (пауза мира не в счёт); '
                f'операция продолжается', 'limit': limits.max_duration_sec})


async def _machine(ctx, policy, frozen, excluded, model_selector, target_activity_id):
    effective = await catalog.build_effective_policy_async(ctx, policy)
    return await runner.CompressionRun(ctx, effective, frozen, excluded=excluded, model_selector=model_selector,
                                       target_activity_id=target_activity_id, track_originals=True).run_async()


class CompressionRunningError(RuntimeError):
    """Лента уже сжимается, а вызывающий просил сжатие только в одиночку (`exclusive=True`)."""


async def compress_feed(activity_id, from_message_id=None, to_message_id=None, policy=None, model_selector=None, *,
                        exclusive=False, expected_activity=None):
    """Сжать кусок ленты активности (по умолчанию — всю ленту) и атомарно влить результат → отчёт (словарь).
    `from_message_id` / `to_message_id` — якоря куска включительно. Провал политики, отмена смертью цели или изменение
    куска при `on_lost_anchor = cancel` — лента не тронута, отчёт с причиной. `exclusive` — только если эту ленту сейчас
    никто не сжимает, иначе `CompressionRunningError` (ТЗ контракта вызова §4: тул `compress_context`); решение —
    тем же шагом счётчика, что и учёт идущих, до первого ожидания."""
    ctx = state.CTX
    activity = ctx.kernel_get_activity_atomic(activity_id) if expected_activity is None else expected_activity
    if activity.id != activity_id:
        raise ValueError('ожидаемая активность не совпадает с целью сжатия')
    claimed = _running(ctx, activity, +1, exclusive=exclusive, defer_to_tool=expected_activity is not None)
    if claimed is None:
        return _cancelled()
    if not claimed:
        if expected_activity is not None:
            return _cancelled(reason='лента уже сжимается')
        raise CompressionRunningError(f'лента {activity_id.value} уже сжимается')
    try:
        if ctx.kernel_is_world_paused_atomic():
            await ctx.kernel_wait_world_resumed_async()
        resolved = await catalog.resolve_async(ctx, policy)
        return await _compress_async(ctx, activity, from_message_id, to_message_id, resolved, model_selector)
    finally:
        try:
            _running(ctx, activity, -1)
        except ModuleUnloadingError:
            # Выгрузка закрыла публичные двери. unload снимет метки оставшихся операций.
            pass


def _running(ctx, activity, delta, *, exclusive=False, defer_to_tool=False):
    return ctx.kernel_call_module_function_atomic(
        'compress', 'compress_update_running', activity, delta, exclusive=exclusive, defer_to_tool=defer_to_tool)


def _manual_for_atomic(ctx, activity_id):
    """Восстановленный тул зарегистрирован до старта тела, в том числе при джиттере."""
    from modules.compress.tools import compress_context

    for execution in ctx.kernel_get_running_tools_atomic():
        if execution.owner != 'compress' or execution.tool_name != compress_context.NAME:
            continue
        tool = ctx.kernel_find_activity_atomic(execution.activity_id)
        if tool is not None:
            explicit = next((value for name, value in tool.arguments if name == 'target_activity_id'), '')
            target = compress_context._target(explicit)[0] if explicit else tool.emitter_id
            if target == activity_id:
                return True
    return False


def update_running_atomic(activity, delta=0, *, exclusive=False, defer_to_tool=False):
    """Учёт живого экземпляра под замком ядра. Нулевая дельта сверяет метку после загрузки."""
    activity_id = activity.id
    current = state.CTX.kernel_find_activity_atomic(activity_id) is activity
    _, entry = state.RUNNING.try_get(activity_id)
    own = entry is not None and entry[0] is activity
    if not current:
        if delta < 0 and own:
            state.RUNNING.try_remove(activity_id)
        return None
    if delta < 0 and not own:
        return None
    count = entry[1] if own else 0
    if delta > 0 and ((exclusive and count) or (defer_to_tool and _manual_for_atomic(state.CTX, activity_id))):
        return False
    count += delta
    if count > 0:
        state.RUNNING.set(activity_id, (activity, count))
        if activity.meta.try_get(AREA_GLOBAL, RUNNING_KEY)[1] is not True:
            activity.meta.set(AREA_GLOBAL, RUNNING_KEY, True)
    else:
        state.RUNNING.try_remove(activity_id)
        activity.meta.try_delete(AREA_GLOBAL, RUNNING_KEY)
    return True


def _cancelled(policy=None, reason='экземпляр цели сжатия больше не жив'):
    return reports.CompressionReport(policy=policy, outcome=CANCELLED, reason=reason).as_value()


async def _compress_async(ctx, activity, from_message_id, to_message_id, resolved, model_selector):
    activity_id = activity.id
    operation = _Operation(ctx, activity_id)
    subscriptions = (ctx.kernel_subscribe_atomic(ACTIVITY_DELETED_EVENT, operation.on_activity_deleted, FORM_SYNC),
                     ctx.kernel_subscribe_atomic(WORLD_RESUMED, operation.on_world_resumed, FORM_SYNC))
    done = AsyncManualResetEvent(name='compress.feed.done')
    watcher = ctx.kernel_spawn_task_non_atomic(_watch, ctx, operation, done, name='compress.feed.watch')
    try:
        retried = False
        while True:
            if ctx.kernel_find_activity_atomic(activity_id) is not activity:
                return _cancelled(resolved.name)
            frozen, excluded = _freeze(ctx, activity_id, from_message_id, to_message_id)
            if not frozen:
                return reports.CompressionReport(policy=resolved.name, outcome=reports.DONE,
                                                 reason='лента пуста').as_value()
            operation.handle = await jobs.spawn_async(_machine, ctx, resolved, frozen, excluded, model_selector,
                                                      activity_id, name='compress.feed.machine')
            if operation.dead:
                operation.handle.cancel()
            try:
                result = await operation.handle.result_async(lambda: ctx.is_alive)
            except asyncio.CancelledError:
                if not operation.dead:
                    operation.handle.cancel()            # отменили вызывающего (тул) — машина за ним
                    raise
                return reports.CompressionReport(policy=resolved.name, outcome=CANCELLED,
                                                 reason='цель сжатия удалена').as_value()
            report = result.report
            if not report.success:
                return report.as_value()
            if operation.dead:
                report.outcome, report.reason = CANCELLED, 'цель сжатия удалена'
                return report.as_value()
            if _commit(ctx, activity, frozen, excluded, result.entries,
                       preserve_binary_originals=resolved.preserve_binary_originals):
                return report.as_value()
            if ctx.kernel_find_activity_atomic(activity_id) is not activity:
                return _cancelled(resolved.name)
            again = state.SETTINGS.transaction.on_lost_anchor == RETRY_ONCE and not retried
            ctx.kernel_notify_atomic(SEVERITY_WARNING, ANCHOR_LOST, {
                'text': f'кусок ленты {activity_id.value} изменился за время сжатия: '
                        f'{"сжимаю заново" if again else "сжатие отменено, лента не тронута"}',
                'activity': activity_id.value, 'retry': again})
            if not again:
                report.outcome, report.reason = CHANGED, 'кусок ленты изменился за время сжатия'
                return report.as_value()
            retried = True
    finally:
        done.set()
        for subscription in subscriptions:
            ctx.kernel_unsubscribe_atomic(subscription)
        watcher.cancel()
