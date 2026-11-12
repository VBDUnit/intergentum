# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Лечения (П2 канона): реестр имя → экземпляр. Новое лечение — класс в своём файле и строка здесь; политика ставит его
в такт по имени, детекторы о нём не знают."""
from modules.loop_guard.treatments.control import Abort, LogOnly, Stop
from modules.loop_guard.treatments.drill import DrillKeepFirst
from modules.loop_guard.treatments.fill import FillTextShort
from modules.loop_guard.treatments.sampling import SamplingShiftDelta

REGISTRY = {treatment.name: treatment for treatment in (Abort(), DrillKeepFirst(), SamplingShiftDelta(),
                                                        FillTextShort(), Stop(), LogOnly())}
