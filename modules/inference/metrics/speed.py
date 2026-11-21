# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Последние замеры скорости текстовых порций одной попытки генерации."""
import statistics

from sync.base import holders_alive_sanity
from sync.locks import Lock


class SpeedSeries:
    def __init__(self, capacity, started, epoch, streaming):
        self.started = started
        self.epoch = epoch
        self._streaming = streaming
        self._receiving = True
        self._ring = [None] * capacity
        self._next = 0
        self._size = 0
        self._previous = None
        self._pending = 0
        self._lock = Lock('inference.speed_series')
        self._sanity = holders_alive_sanity(self._lock)

    def portion(self, tokens, at):
        if not self._streaming or not tokens:
            return
        with self._lock.held(self._sanity):
            if self._previous is None:
                self._previous = at
                return
            self._pending += tokens
            elapsed = at - self._previous
            if elapsed <= 0:
                return
            self._ring[self._next] = (at - self.started, elapsed, self._pending)
            self._next = (self._next + 1) % len(self._ring)
            self._size = min(self._size + 1, len(self._ring))
            self._previous = at
            self._pending = 0

    def close(self):
        with self._lock.held(self._sanity):
            self._receiving = False

    def snapshot(self, *, limit=None):
        with self._lock.held(self._sanity):
            count = self._size if limit is None else min(self._size, limit)
            start = self._next - count
            samples = (self._ring[start:] + self._ring[:self._next] if start < 0
                       else self._ring[start:self._next])
            status = 'non_streaming' if not self._streaming else 'receiving' if self._receiving else 'finished'
        points = [(at, tokens / elapsed) for at, elapsed, tokens in samples]
        rates = [rate for _, rate in points]
        stats = {'current': rates[-1], 'average': sum(tokens for _, _, tokens in samples) /
                 sum(elapsed for _, elapsed, _ in samples), 'minimum': min(rates), 'maximum': max(rates),
                 'median': statistics.median(rates)} if rates else None
        return {'status': status, 'points': points, 'stats': stats}
