# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Уровни вердикта (П1 канона loop_guard): «нет» < «подозрение» < «подтверждено» < «тяжёлый». Лечит только
«подтверждено» и выше; «подозрение» — наблюдение и журнал."""
NONE = 0
SUSPECT = 1
CONFIRMED = 2
SEVERE = 3
LEVEL_NAMES = {NONE: 'none', SUSPECT: 'suspect', CONFIRMED: 'confirmed', SEVERE: 'severe'}
_BY_NAME = {name: level for level, name in LEVEL_NAMES.items()}


def level_of(name):
    """Уровень по имени (`suspect`, `confirmed`, `severe`); другое имя — `ValueError`."""
    if name not in _BY_NAME:
        raise ValueError(f'уровень вердикта — {", ".join(_BY_NAME)}; получено {name!r}')
    return _BY_NAME[name]
