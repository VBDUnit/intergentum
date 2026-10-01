# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сторож честности атомарных актов (арх 041 §2; навык `acts-manager` §9).

Ступень «атомарный» — самодекларация «ничего не жду»; сторож замеряет тики до/после тела актом времени
(тот сам не замеряется — иначе бесконечность). Единичное превышение порога — не событие (машина могла
лагнуть); N превышений за окно → WARNING `acts.atomic_lies` с именем акта и владельца; тот же замер даёт
индикатор лага всей системы — INFO `acts.world_stalled`, не чаще раза за окно. Замер включён всегда: две
операции чтения тиков.
"""
from sync.collections_concurrent import ConcurrentDict
from kernel.notifications import SEVERITY_INFO, SEVERITY_WARNING


class HonestyGuard:
    """Окно превышений по акту; порог, N и окно — из `KernelSettings`."""

    def __init__(self, threshold, count, window, notify):
        self._threshold = threshold
        self._count = count
        self._window = window
        self._notify = notify
        self._exceeds = ConcurrentDict('acts.honesty')
        self._last_stall_report = None

    @property
    def threshold(self):
        return self._threshold

    def record(self, act, elapsed, now):
        """Учесть замер `elapsed` секунд акта `act` в момент `now`; вернуть, было ли превышение."""
        if elapsed <= self._threshold:
            return False
        window_start = now - self._window
        recent = self._exceeds.add_or_update(
            act.name, (now,), lambda old: tuple(t for t in old if t >= window_start) + (now,))
        if self._last_stall_report is None or now - self._last_stall_report >= self._window:
            self._last_stall_report = now
            self._notify(SEVERITY_INFO, 'acts.world_stalled',
                         f'мир стоял {elapsed:.3f} с на атомарном акте «{act.name}»: порог {self._threshold:.3f} с')
        if len(recent) >= self._count:
            self._exceeds.set(act.name, ())
            self._notify(SEVERITY_WARNING, 'acts.atomic_lies',
                         f'акт «{act.name}» (владелец «{act.owner}») объявлен атомарным, но {len(recent)} раза за '
                         f'{self._window:.0f} с превысил порог {self._threshold:.3f} с (последний — {elapsed:.3f} с)')
        return True

    def debug_snapshot(self):
        return {'threshold': self._threshold, 'count': self._count, 'window': self._window,
                'acts_with_exceeds': self._exceeds.size()}
