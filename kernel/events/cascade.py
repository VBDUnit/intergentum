# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Каскадный счётчик и хвост цепочки событий в `contextvars` (арх 050 §5; концепт 050 «Дисциплина» п.2).

Глубина — число вложенных синхронных фаз эмита в текущем контексте («атомарная операция → синхронные
обработчики → атомарная операция → …»); хвост — имена событий цепочки. Оба живут в `contextvars`: в
задачи копируются, в потоки — обёртками слоя `sync/`; асинхронное звено рвёт цепочку по построению
(навык `event-handlers` §7 — кольца через разрыв времени ядро не ловит).

Детектор повторений — утилита ядра `kernel/lib/repetition.py` (концепт 040 «Алгоритм обнаружения
повторений»): цикл вида A→B→A→B (блок длиной ≥ 2, повторившийся дважды в конце хвоста) рвётся раньше порога
глубины; правило порога — здесь, алгоритм — в либе.
"""
import contextvars

from kernel.lib.repetition import find_repetition

_depth = contextvars.ContextVar('fmaos_event_cascade_depth', default=0)
_tail = contextvars.ContextVar('fmaos_event_cascade_tail', default=())

#: Правило менеджера событий поверх утилиты ядра `kernel.lib.repetition`: кольцо — блок длиной от двух событий,
#: повторившийся подряд дважды (A→B→A→B). Период 1 (A→A→A) — обычная вложенная реакция другого модуля на то же
#: событие (обработчик добавил сообщение → «после добавления» снова); её меряет порог глубины, не детектор.
MIN_PERIOD = 2
REPEATS = 2


def cascade_depth():
    return _depth.get()


def cascade_tail():
    return _tail.get()


def find_cascade_ring(tail):
    """Повтор в хвосте цепочки по правилу менеджера событий или `None` (утилита — `kernel.lib.repetition`)."""
    return find_repetition(tail, min_period=MIN_PERIOD, min_repeats=REPEATS)


class _CascadeStep:
    """`with _CascadeStep(имя):` — глубина +1 и имя в хвост на время синхронной фазы; `finally` — обратно."""

    __slots__ = ('_name', '_tokens', 'depth', 'tail')

    def __init__(self, name):
        self._name = name
        self._tokens = None
        self.depth = 0
        self.tail = ()

    def __enter__(self):
        self.depth = _depth.get() + 1
        self.tail = _tail.get() + (self._name,)
        self._tokens = (_depth.set(self.depth), _tail.set(self.tail))
        return self

    def __exit__(self, *exc):
        depth, tail = self._tokens
        _tail.reset(tail)
        _depth.reset(depth)
        return False


def cascade_step(name):
    return _CascadeStep(name)


def start_new_chain():
    """Начать цепочку с нуля в текущем контексте — первым шагом задачи ядра (`kernel/tasks.py`): контекст задачи —
    копия постановщика, и без сброса его глубина и хвост ехали бы в задачу, а честная последовательность «событие →
    задача → событие» любой длины выглядела бы кольцом (ТЗ `TZ_kernel_cascade_yaml` К6)."""
    _depth.set(0)
    _tail.set(())
