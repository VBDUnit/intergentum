# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Лечения (П2 канона): реестр имя → экземпляр. Новое лечение — класс в своём файле и строка здесь; политика ставит его
в такт по имени, детекторы о нём не знают."""
from modules.loop_guard.treatments.control import Abort, AbortRetry, LogOnly, Stop
from modules.loop_guard.treatments.drill import DrillAll, DrillKeepFirst, DrillTail, Rebuild
from modules.loop_guard.treatments.fill import FillImage, FillTextLong, FillTextShort, SuggestPivot
from modules.loop_guard.treatments.sampling import SamplingShiftBase, SamplingShiftDelta
from modules.loop_guard.treatments.think import ForceCloseThink

REGISTRY = {treatment.name: treatment for treatment in (
    Abort(), AbortRetry(), DrillKeepFirst(), DrillAll(), DrillTail(), Rebuild(), SamplingShiftDelta(), SamplingShiftBase(),
    FillTextShort(), FillTextLong(), FillImage(), SuggestPivot(), ForceCloseThink(), Stop(), LogOnly())}
