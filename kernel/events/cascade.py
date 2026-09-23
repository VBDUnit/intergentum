# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Каскадный счётчик и хвост цепочки событий в `contextvars` (арх 050 §5; концепт 050 «Дисциплина» п.2).

Глубина — число вложенных синхронных фаз эмита в текущем контексте («атомарная операция → синхронные
обработчики → атомарная операция → …»); хвост — имена событий цепочки. Оба живут в `contextvars`: в
задачи копируются, в потоки — обёртками слоя `sync/`; асинхронное звено рвёт цепочку по построению
(навык `event-handlers` §7 — кольца через разрыв времени ядро не ловит).

Детектор повторений — утилита ядра (арх 040 §6 «алгоритм обнаружения повторений»): цикл вида A→B→A→B
(два подряд одинаковых блока длины ≥ 2 в конце хвоста) рвётся раньше порога глубины.
"""
import contextvars

_depth = contextvars.ContextVar('fmaos_event_cascade_depth', default=0)
_tail = contextvars.ContextVar('fmaos_event_cascade_tail', default=())

#: Минимальный период повторения. Период 1 (A→A) — обычная вложенная реакция другого модуля на то же
#: событие (обработчик добавил сообщение → «после добавления» снова), её ограничивает порог глубины;
#: кольцом считается повтор блока из двух и более событий (концепт 050: «цикл вида A→B→A→B»).
MIN_PERIOD = 2
#: Сколько раз блок должен повториться подряд, чтобы это был цикл, а не совпадение: два (A→B→A→B).
REPEATS = 2


def cascade_depth():
    return _depth.get()


def cascade_tail():
    return _tail.get()


def find_repetition(tail):
    """Длина повторяющегося блока в конце `tail` (два одинаковых блока подряд, длина ≥ `MIN_PERIOD`) или 0."""
    n = len(tail)
    for period in range(MIN_PERIOD, n // REPEATS + 1):
        block = tail[-period:]
        if len(set(block)) < MIN_PERIOD:
            continue          # блок из одного события — это период 1 (A→A→A→A), его меряет порог глубины
        if all(tail[n - period * (k + 1): n - period * k] == block for k in range(1, REPEATS)):
            return period
    return 0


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
