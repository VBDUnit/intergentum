# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Решение лестницы (страйк-менеджер П3–П4 канона loop_guard): вердикт + инцидент + политика → что делать. Лечить —
только «подтверждено» и выше; идёт такт — новый вердикт ждёт его конца; рецидив после такта — следующий такт сразу;
лестница кончилась — дальше нечего. Вердикт «только журнал» (`advisory`) не лечится никогда. Инцидент идёт по своей
ветке лестницы: по той, с какой открыт."""
import dataclasses

from .levels import CONFIRMED

OPEN = 'open'          # первый такт нового инцидента
ESCALATE = 'escalate'  # рецидив: следующий такт
IGNORE = 'ignore'      # лечение уже идёт или лестница исчерпана
NOTE = 'note'          # подозрение: только журнал


@dataclasses.dataclass(frozen=True, slots=True)
class Decision:
    action: str
    tact: int = -1


def decide(incident, verdict, policy):
    if verdict.level < CONFIRMED or verdict.advisory:
        return Decision(NOTE)
    if incident is None:
        return Decision(OPEN, 0)
    last = len(policy.ladder_of(incident.branch)) - 1
    if incident.curing or incident.tact >= last:
        return Decision(IGNORE)
    return Decision(ESCALATE, incident.tact + 1)
