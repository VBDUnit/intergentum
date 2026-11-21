# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Порционные замеры скорости и ограниченная история в локальной мете агента."""
from collections import deque
import statistics

from kernel.clock import ClockWaitAbandonedError
from kernel.entities.meta import AREA_LOCAL, AREA_SEMILOCAL
from modules.inference import state
from modules.inference.pipeline.phase import PHASE_KEY, SENDING

HISTORY_KEY = 'inference.speed_history'


def _chronological(ring):
    """Кольцо хранится одним неизменяемым значением: слоты и индекс следующей вставки."""
    slots, cursor = ring
    return slots[cursor:] + slots[:cursor]


def _append(ring, capacity, batch, offset, message_id, first):
    slots, cursor = ring
    if len(slots) != capacity:
        slots, cursor = _chronological(ring)[-capacity:], 0
    slots = list(slots)
    for at, elapsed, tokens in batch:
        sample = (offset + at, elapsed, tokens, message_id, first)
        if len(slots) < capacity:
            slots.append(sample)
            cursor = len(slots) % capacity
        else:
            slots[cursor] = sample
            cursor = (cursor + 1) % capacity
        first = False
    return tuple(slots), cursor if len(slots) == capacity else 0


class SpeedSampler:
    """Писатель одной попытки: отсчёт от первой порции, в памяти только ещё не записанная пачка."""

    def __init__(self, ctx, activity, epoch, streaming, settings):
        self._ctx = ctx
        self._activity = activity
        self._epoch = epoch
        self._streaming = streaming
        self._capacity = settings.speed_samples
        self._flush_sec = settings.speed_flush_sec
        self._first = self._previous = None
        self._tokens = 0
        self._offset = None
        self._batch = deque(maxlen=self._capacity)
        self._task = None

    def portion(self, tokens, at):
        if not self._streaming or not tokens:
            return
        if self._previous is None:
            self._first = self._previous = at
            return
        self._tokens += tokens
        elapsed = at - self._previous
        if elapsed <= 0:
            return
        self._batch.append((at - self._first, elapsed, self._tokens))
        self._previous = at
        self._tokens = 0

    def publish(self, message_id):
        """Сгруппировать запись с будущими порциями, даже если провайдер после этой порции замолчит."""
        if self._batch and message_id is not None and self._task is None and self._alive():
            timer = self._ctx.kernel_create_stopwatch_atomic(self._flush_sec)
            self._task = self._ctx.kernel_spawn_task_non_atomic(
                self._publish_async, message_id, timer, name=f'inference.speed_history {self._activity.id.value}')

    def _alive(self):
        return (self._activity is not None and state.CTX is self._ctx and self._ctx.is_alive
                and state.EPOCH.get() == self._epoch)

    async def _publish_async(self, message_id, timer):
        try:
            await timer.wait_async(sanity=self._alive)
            self._flush(message_id)
        except ClockWaitAbandonedError:
            pass
        finally:
            self._task = None

    def close(self, message_id):
        if self._task is not None:
            self._task.cancel()
        self._flush(message_id)

    def _flush(self, message_id):
        ctx = self._ctx
        if (not self._batch or message_id is None or not self._alive() or ctx.kernel_is_world_paused_atomic()
                or ctx.kernel_is_snapshot_loading_atomic()
                or ctx.kernel_find_activity_atomic(self._activity.id) is not self._activity):
            return
        meta = self._activity.meta
        ring = meta.try_get(AREA_LOCAL, HISTORY_KEY)[1] or ((), 0)
        slots, cursor = ring
        first = self._offset is None
        if first:
            self._offset = slots[cursor - 1][0] if slots else 0.0
        ring = _append(ring, self._capacity, self._batch, self._offset, message_id.value, first)
        meta.set(AREA_LOCAL, HISTORY_KEY, ring)
        self._batch.clear()


def snapshot(activity, *, limit, capacity):
    """Полная сводка и видимый хвост. Границы попыток разрывают кривую, границы сообщений также получают отметку."""
    meta = activity.meta
    ring = meta.try_get(AREA_LOCAL, HISTORY_KEY)[1] or ((), 0)
    samples = _chronological(ring)[-capacity:]
    data = _summarize(samples, limit)
    found, record = state.STREAMS.try_get(activity.id)
    if found and not record.streaming:
        status = 'non_streaming'
    elif found or meta.try_get(AREA_SEMILOCAL, PHASE_KEY)[1] == SENDING:
        status = 'receiving'
    else:
        status = 'finished' if samples else 'idle'
    return {**data, 'status': status, 'accuracy': 'estimated' if samples else 'absent'}


def _summarize(samples, limit):
    rates = [tokens / elapsed for _, elapsed, tokens, _, _ in samples]
    stats = {'current': rates[-1], 'average': sum(s[2] for s in samples) / sum(s[1] for s in samples),
             'minimum': min(rates), 'maximum': max(rates), 'median': statistics.median(rates)} if rates else None
    visible = samples[-limit:]
    points = [(sample[0], rate) for sample, rate in zip(visible, rates[-limit:])]
    boundaries = []
    breaks = []
    for index, (previous, current) in enumerate(zip(visible, visible[1:]), start=1):
        new_message = previous[3] != current[3]
        if new_message:
            boundaries.append(index)
        if new_message or current[4]:
            breaks.append(index)
    return {'points': points, 'stats': stats, 'breaks': breaks, 'boundaries': boundaries}
