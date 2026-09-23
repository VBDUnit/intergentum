# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Реестр объявленных мутирующих операций ядра — источник производных типов событий (арх 050 §2).

У каждой мутирующей операции `kernel_<op>_<класс>` пара событий `before_kernel_<op>_<класс>` /
`after_kernel_<op>_<класс>`; скоуп унаследован от постфикса операции. Объявление делают декораторы
операций при регистрации (заходы 5–7) — то есть при импорте, когда ядра ещё нет; поэтому реестр —
уровня процесса (как реестр классов), а типы по нему заводит `KernelEventManager` в `_start()`.
"""
from kernel.events.model import scope_of_name

_DECLARED = {}


def declare_operation_events(operation_name):
    """Объявить пару производных типов для операции ядра; вернуть `(before, after)`. Идемпотентно."""
    if not isinstance(operation_name, str) or not operation_name.startswith('kernel_'):
        raise ValueError(f'производные события выводятся из операций ядра kernel_*; получено {operation_name!r}')
    scope = scope_of_name(operation_name)
    if scope is None:
        raise ValueError(f'у операции {operation_name!r} нет классового постфикса — скоуп событий не вывести')
    pair = ('before_' + operation_name, 'after_' + operation_name)
    _DECLARED[operation_name] = (pair, scope)
    return pair


def declared_operation_events():
    """Кортеж `(имя_события, скоуп, операция)` по всем объявленным операциям — для `_start()` менеджера."""
    out = []
    for operation, (pair, scope) in _DECLARED.items():
        for name in pair:
            out.append((name, scope, operation))
    return tuple(out)
