# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Каркас стражей (ТЗ `TZ_loop_guard_12_11` §2): «детектор → вердикт → политика → лестница → лечение».

Чистые данные и решения, без системы: вердикт и его уровни, политика (проверка схемы, наследование профилей), инцидент
и решение лестницы, выбор вариативного текста. Детекторы и лечения — сущности модуля-стража; либа знает о них только
имена (реестр) — чтобы политика проверялась при загрузке, а не падала на первом срабатывании. Сейчас — у модуля
защиты от зацикливаний; страж простоя получит копию."""
from .levels import CONFIRMED, LEVEL_NAMES, NONE, SEVERE, SUSPECT, level_of
from .verdict import Verdict
from .policy import Policy, PolicyError, Step, merge
from .incident import Incident
from .ladder import Decision, OPEN, ESCALATE, IGNORE, NOTE, decide
from .bank import pick

__all__ = ('NONE', 'SUSPECT', 'CONFIRMED', 'SEVERE', 'LEVEL_NAMES', 'level_of', 'Verdict', 'Policy', 'PolicyError',
           'Step', 'merge', 'Incident', 'Decision', 'OPEN', 'ESCALATE', 'IGNORE', 'NOTE', 'decide', 'pick')
