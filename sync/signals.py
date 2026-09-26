# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сигналы поточного этажа: `ManualResetEvent`, `AutoResetEvent` (арх 006 §3; навык §5.2).

`ManualResetEvent` — это `threading.Event` с Правилом 3. `AutoResetEvent` в stdlib нет — своя на
`Condition`: `set` будит ровно одного ожидающего и сбрасывается; `set` без ожидающих запоминается
один раз (как у Win32). Сигналы — не замки: в иерархии захвата и графе ожидания не участвуют.
"""
import collections
import threading

from sync.base import WaitablePrimitive, validate_sanity


class ManualResetEvent(WaitablePrimitive):
    kind = 'ManualResetEvent'

    def __init__(self, name=None, *, spin=None, quantum=None):
        super().__init__(name, spin=spin, quantum=quantum)
        self._event = threading.Event()

    def _try_once(self, timeout):
        return self._event.wait(timeout) if timeout > 0 else self._event.is_set()

    def wait(self, sanity, quantum=None):
        """Дождаться взведения по Правилу 3."""
        validate_sanity(sanity)
        if not self._event.is_set():
            self._wait(sanity, quantum, self._try_once, what='ожидание события')

    def try_wait(self):
        return self._event.is_set()

    def try_wait_for(self, timeout):
        """Ждать взведения не дольше `timeout` секунд → взведено ли (ограниченное ожидание — не вечное: пауза
        фонового потока между тактами с досрочной побудкой; зеркало `AsyncManualResetEvent.try_wait_for`)."""
        if not isinstance(timeout, (int, float)) or isinstance(timeout, bool) or timeout < 0:
            raise ValueError(f'timeout — неотрицательные секунды, получено {timeout!r}')
        return self._try_once(timeout)

    def set(self):
        self._event.set()

    def clear(self):
        self._event.clear()

    def is_set(self):
        return self._event.is_set()

    def debug_snapshot(self):
        snapshot = super().debug_snapshot()
        snapshot['is_set'] = self._event.is_set()
        return snapshot


class AutoResetEvent(WaitablePrimitive):
    """`set` будит ровно одного ЛОГИЧЕСКИ ожидающего и сбрасывается; без ожидающих — запоминает один сигнал.

    Ожидающий — билет (`threading.Lock`, взятый на входе) в очереди на всё время `wait()`, включая
    паузы между квантами: `set` отдаёт сигнал билету напрямую (hand-off), а не флагу, поэтому два
    `set` подряд при двух ожидающих будят двоих — как у Win32 `AutoResetEvent`.
    """

    kind = 'AutoResetEvent'

    def __init__(self, name=None, *, spin=None, quantum=None):
        super().__init__(name, spin=spin, quantum=quantum)
        self._guard = threading.Lock()
        self._signaled = False
        self._tickets = collections.deque()

    def _consume(self):
        with self._guard:
            if self._signaled:
                self._signaled = False
                return True
            return False

    def _try_once(self, timeout):
        return self._consume()

    def wait(self, sanity, quantum=None):
        """Дождаться сигнала по Правилу 3; сигнал потребляется ровно одним ожидающим."""
        validate_sanity(sanity)
        ticket = threading.Lock()
        ticket.acquire()
        with self._guard:
            if self._signaled:
                self._signaled = False
                return
            self._tickets.append(ticket)
        handed = False
        try:
            self._wait(sanity, quantum, lambda t: ticket.acquire(timeout=t) if t > 0 else ticket.acquire(blocking=False),
                       what='ожидание события')
            handed = True
        finally:
            if not handed:
                with self._guard:
                    try:
                        self._tickets.remove(ticket)
                    except ValueError:
                        # Билет уже забрал `set`, а мы уходим с ошибкой: сигнал не должен пропасть —
                        # переотдаём следующему ожидающему или запоминаем.
                        if self._tickets:
                            self._tickets.popleft().release()
                        else:
                            self._signaled = True

    def try_wait(self):
        return self._consume()

    def set(self):
        """Разбудить ровно одного ожидающего; без ожидающих — запомнить один сигнал."""
        with self._guard:
            if self._tickets:
                self._tickets.popleft().release()
            else:
                self._signaled = True

    def debug_snapshot(self):
        snapshot = super().debug_snapshot()
        snapshot['is_set'] = self._signaled
        snapshot['waiting'] = len(self._tickets)
        return snapshot
