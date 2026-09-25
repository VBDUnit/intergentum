# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Эпоха мира — GUID у ядра (арх 040 §3.1 «Эпоха мира»): замещение мира загрузкой снимка → новая эпоха.

Потребитель — скоупы `Meta` (арх 011 §4): запись скоупа несёт эпоху входа; запись чужой эпохи без флага —
труп. Значение живёт здесь как привязка уровня процесса (по образцу `kernel/system_acts.py`): `Meta` — тип
сущности без ссылки на ядро, а эпоха ему нужна; ставит и двигает её менеджер активностей (в 1.15 — менеджер
снимков через ту же дверь). До старта ядра эпохи нет — обращение к ней есть диагностируемая ошибка.
"""
from sync.atomic import Atomic

_epoch = Atomic(None)


class WorldEpochError(RuntimeError):
    """Эпоха мира не задана: ядро не стартовало (или уже завершено)."""


def bind(epoch):
    if not isinstance(epoch, str) or not epoch:
        raise TypeError('эпоха мира — непустая строка (GUID)')
    _epoch.set(epoch)


def unbind():
    _epoch.set(None)


def current():
    epoch = _epoch.get()
    if epoch is None:
        raise WorldEpochError('эпоха мира не задана: скоупы меты работают только при живом ядре')
    return epoch


def current_or_none():
    return _epoch.get()
