# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Скоуп разрешённых актов и антискоуп — механика менеджера актов (приложение к ТЗ 1.10 §5; арх 044 §3).

Одна `contextvars`-переменная «действующее ограничение»: `None` — ограничения нет; кортеж шаблонов — внутри
разрешены только акты с подходящим именем. `allowed_acts_scope(шаблоны)` ставит ограничение (вложенный скоуп
**заменяет** предыдущий — последний побеждает, пересечение перечней намеренно не считается);
`unrestricted_acts_scope()` — антискоуп: временно снимает ограничение (ядро открывает его там, где действует
само: операции ядра, системные акты). Выход из любого скоупа возвращает то, что было. Проверка — на входе
конвейера акта до события «перед» (`kernel/acts/act.py`). Переменная едет в задачи копией контекста и в потоки
обёртками слоя `sync/`; `detached_context()` ядра сбрасывает её, как флаги замка.
"""
#: MECHANISM: Идентичность и контекст
import contextvars

from kernel.lib import wildcards

_restriction = contextvars.ContextVar('fmaos_allowed_acts', default=None)


class _Scope:
    __slots__ = ('_value', '_token')

    def __init__(self, value):
        self._value = value
        self._token = None

    def __enter__(self):
        self._token = _restriction.set(self._value)
        return self

    def __exit__(self, *exc):
        _restriction.reset(self._token)
        return False


def allowed_acts_scope(patterns):
    """`with allowed_acts_scope(("fs.*", "sys.time"))`: внутри разрешены только такие акты; `()` — никаких."""
    return _Scope(wildcards.check_patterns(patterns))


def unrestricted_acts_scope():
    """`with unrestricted_acts_scope()`: ограничение снято на время блока."""
    return _Scope(None)


def current_restriction():
    """Действующий кортеж шаблонов или `None`."""
    return _restriction.get()


def reset_restriction():
    """Сбросить ограничение в текущем контексте (для `detached_context()` ядра)."""
    _restriction.set(None)


def is_allowed(act_name):
    restriction = _restriction.get()
    return restriction is None or wildcards.matches_any(restriction, act_name)
