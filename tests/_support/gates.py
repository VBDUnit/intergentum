# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ворота N потоков: гонка, в которой все участники стартуют одновременно, а не по мере рождения потоков.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import functools

from sync.signals import ManualResetEvent
from sync.threads import spawn_thread
from tests._support.waiting import DEADLINE, QUANTUM, deadline_sanity

__all__ = ('race',)


def race(count, body, *, name='racer', deadline=DEADLINE):
    """Запустить `count` потоков с телом `body(index)`, открыть ворота, когда все рождены, дождаться всех.

    Возвращает кортеж результатов по индексам; исключение любого потока поднимается здесь (первое по индексу).
    Контекст (`contextvars`) в потоки копируется обёрткой слоя — кадр `as_module` вокруг `race` действует внутри.
    """
    gate = ManualResetEvent(name=f'{name}-gate')

    def runner(index):
        gate.wait(deadline_sanity(deadline), QUANTUM)
        return body(index)

    handles = [spawn_thread(functools.partial(runner, index), sanity=deadline_sanity(deadline),
                            name=f'{name}-{index}') for index in range(count)]
    gate.set()
    return tuple(handle.result(deadline_sanity(deadline), QUANTUM) for handle in handles)
