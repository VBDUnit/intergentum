# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""archivelib.veg — вегетативная защита (serotonin / cortisol).

Организм, против которого заряжается вся работа библиотеки. Формат-слои получают
Creature и дёргают его примитивы (stress/charge/descend/...); политика зарядов
живёт в слоях, механизм — здесь.
"""

from .organism import Creature, Limits, CreatureShare, KIB_SHIFT, own_creature

__all__ = ["Creature", "Limits", "CreatureShare", "KIB_SHIFT", "own_creature"]
