# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Реестр объявленных мутирующих операций ядра — источник производных типов событий (арх 050 §2).

У каждой мутирующей операции `kernel_<op>_<класс>` пара событий `before_kernel_<op>_<класс>` /
`after_kernel_<op>_<класс>`; скоуп унаследован от постфикса операции. Объявление делают декораторы
операций при регистрации (заходы 5–7) — то есть при импорте, когда ядра ещё нет; поэтому реестр —
уровня процесса (как реестр классов), а типы по нему заводит `KernelEventManager` в `_start()`.
"""
from kernel.events.model import scope_of_name
from kernel.lib.names import KERNEL_PREFIX

_DECLARED = {}
_DECLARED_KINDS = {}


def declare_operation_events(operation_name):
    """Объявить пару производных типов для операции ядра; вернуть `(before, after)`. Идемпотентно."""
    if not isinstance(operation_name, str) or not operation_name.startswith(KERNEL_PREFIX):
        raise ValueError(f'производные события выводятся из операций ядра kernel_*; получено {operation_name!r}')
    scope = scope_of_name(operation_name)
    if scope is None:
        raise ValueError(f'у операции {operation_name!r} нет классового постфикса — скоуп событий не вывести')
    pair = ('before_' + operation_name, 'after_' + operation_name)
    _DECLARED[operation_name] = (pair, scope)
    return pair


def declare_event_kind(name, scope, description):
    """Объявить смысловой тип события на уровне процесса (типы актов: менеджер актов стартует раньше событий)."""
    if scope_of_name(name) != scope:
        raise ValueError(f'скоуп «{scope}» не согласован с постфиксом имени «{name}»')
    _DECLARED_KINDS[name] = (scope, description)
    return name


def declared_event_kinds():
    """Кортеж `(имя, скоуп, описание)` объявленных смысловых типов — для `_start()` менеджера событий."""
    return tuple((name, scope, description) for name, (scope, description) in _DECLARED_KINDS.items())


def declared_operation_events():
    """Кортеж `(имя_события, скоуп, операция)` по всем объявленным операциям — для `_start()` менеджера."""
    out = []
    for operation, (pair, scope) in _DECLARED.items():
        for name in pair:
            out.append((name, scope, operation))
    return tuple(out)
