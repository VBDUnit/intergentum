# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Вердикт детектора (П1 канона loop_guard): что нашёл детектор и где — для политики (уровень) и для лечения (прицел).
Неизменяемый: детектор отдаёт, дальше вердикт только читают."""
import dataclasses

from .levels import LEVEL_NAMES

#: Вердикт про поток генерации (порции ответа) — лечение начинается с обрыва генерации.
SCOPE_STREAM = 'stream'
#: Вердикт про ленту (готовые сообщения, вызовы тулов) — генерации может и не быть.
SCOPE_FEED = 'feed'


@dataclasses.dataclass(frozen=True, slots=True)
class Verdict:
    """`detector` — имя детектора; `level` — уровень; `scope` — поток или лента; `key` — отпечаток повторённого (для
    идемпотентности стука и антидубля); `period`/`repeats` — длина блока и сколько раз подряд; `target` — прицел лечению
    (непрозрачный для либы: где именно повтор); `source` — кто сообщил (детектор, стук другого модуля).

    `advisory` — вердикт неточного детектора или детектора, которому политика лечить не велит: только журнал, каким бы
    ни был уровень (уровень пишется честно — по нему калибруют пороги). `branch` — какая ветка лестницы политики
    лечит такую петлю (нет такой ветки — основная лестница). `note` — сводка для журнала калибровки (числа, без
    текстов)."""
    detector: str
    level: int
    scope: str
    key: str = ''
    period: int = 0
    repeats: int = 0
    target: object = None
    source: str = ''
    advisory: bool = False
    branch: str = ''
    note: str = ''

    @property
    def level_name(self):
        return LEVEL_NAMES[self.level]
