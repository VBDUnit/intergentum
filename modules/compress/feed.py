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


def _commit(ctx, activity_id, frozen, excluded, entries, *, preserve_binary_originals):
    """Вливание циклом «прочитал → сверил → CAS»: `True` — влито; `False` — кусок изменился (решает вызывающий)."""
    layout = _layout(entries)
    changed = len(layout) != len(frozen) or any(entry.changed or entry.is_new for entry in entries)
    preserve = preserve_binary_originals and changed and any(
        isinstance(chunk, BinaryChunk)
        for message in frozen if message.id not in excluded
        for chunk in message.chunks)
    for _ in range(CAS_ATTEMPTS):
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
            outcome = ctx.kernel_cas_replace_feed_range_atomic(generation, activity_id, frozen[0].id, frozen[-1].id,
                                                               planned)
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
                                       target_activity_id=target_activity_id).run_async()


class CompressionRunningError(RuntimeError):
    """Лента уже сжимается, а вызывающий просил сжатие только в одиночку (`exclusive=True`)."""


async def compress_feed(activity_id, from_message_id=None, to_message_id=None, policy=None, model_selector=None, *,
                        exclusive=False):
    """Сжать кусок ленты активности (по умолчанию — всю ленту) и атомарно влить результат → отчёт (словарь).
    `from_message_id` / `to_message_id` — якоря куска включительно. Провал политики, отмена смертью цели или изменение
    куска при `on_lost_anchor = cancel` — лента не тронута, отчёт с причиной. `exclusive` — только если эту ленту сейчас
    никто не сжимает, иначе `CompressionRunningError` (ТЗ контракта вызова §4: тул `compress_context`); решение —
    тем же шагом счётчика, что и учёт идущих, до первого ожидания."""
    ctx = state.CTX
    _running(ctx, activity_id, +1, exclusive=exclusive)
    try:
        if ctx.kernel_is_world_paused_atomic():
            await ctx.kernel_wait_world_resumed_async()
        resolved = await catalog.resolve_async(ctx, policy)
        return await _compress_async(ctx, activity_id, from_message_id, to_message_id, resolved, model_selector)
    finally:
        _running(ctx, activity_id, -1)


def _running(ctx, activity_id, delta, *, exclusive=False):
    """Счётчик идущих сжатий ленты и метка `compress.running` на её активности (свойство «сейчас сжимается»; по нему
    автосжатие пишет «Сжатие контекста…» в заголовок ноды — решение владельца 02.11): ставится на 0 → 1, снимается на
    1 → 0. Счётчик и мета — подряд, без ожиданий между ними: две операции одной ленты в цикле событий не перемешаются.
    `exclusive` у прибавки: уже идёт хоть одно — ничего не меняется, `CompressionRunningError` (проверка и прибавка —
    одна операция словаря слоя, окна «проверил — запустил» нет). Цели уже нет — снимать нечего."""
    counts = []

    def step(found, count):
        if exclusive and delta > 0 and count:
            counts.append(None)
            return True, count
        count = (count or 0) + delta
        counts.append(count)
        return count > 0, count
    state.RUNNING.update_or_remove(activity_id, step)
    if counts[0] is None:
        raise CompressionRunningError(f'лента {activity_id.value} уже сжимается')
    first, last = delta > 0 and counts[0] == 1, delta < 0 and counts[0] == 0
    activity = ctx.kernel_find_activity_atomic(activity_id) if first or last else None
    if activity is None:
        return
    if first:
        activity.meta.set(AREA_GLOBAL, RUNNING_KEY, True)
    else:
        activity.meta.try_delete(AREA_GLOBAL, RUNNING_KEY)


async def _compress_async(ctx, activity_id, from_message_id, to_message_id, resolved, model_selector):
    operation = _Operation(ctx, activity_id)
    subscriptions = (ctx.kernel_subscribe_atomic(ACTIVITY_DELETED_EVENT, operation.on_activity_deleted, FORM_SYNC),
                     ctx.kernel_subscribe_atomic(WORLD_RESUMED, operation.on_world_resumed, FORM_SYNC))
    done = AsyncManualResetEvent(name='compress.feed.done')
    watcher = ctx.kernel_spawn_task_non_atomic(_watch, ctx, operation, done, name='compress.feed.watch')
    try:
        retried = False
        while True:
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
            if _commit(ctx, activity_id, frozen, excluded, result.entries,
                       preserve_binary_originals=resolved.preserve_binary_originals):
                return report.as_value()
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
