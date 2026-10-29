# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Схема настроек модуля (арх §13): датаклассы для валидатора ядра."""
import dataclasses


@dataclasses.dataclass
class Messages:
    chunks_per_message: int = 16


@dataclasses.dataclass
class Analyzer:
    max_reasks: int = 3


@dataclasses.dataclass
class Limits:
    answer_timeout_sec: int = 300


@dataclasses.dataclass
class EffectorsSettings:
    messages: Messages = dataclasses.field(default_factory=Messages)
    analyzer: Analyzer = dataclasses.field(default_factory=Analyzer)
    limits: Limits = dataclasses.field(default_factory=Limits)


def check(settings):
    """Пределы арх §13: вне — `ValueError` (модуль не загружается, причина названа)."""
    if not 1 <= settings.messages.chunks_per_message <= 1024:
        raise ValueError(f'[messages].chunks_per_message — 1…1024, получено {settings.messages.chunks_per_message}')
    if not 0 <= settings.analyzer.max_reasks <= 100:
        raise ValueError(f'[analyzer].max_reasks — 0…100, получено {settings.analyzer.max_reasks}')
    if settings.limits.answer_timeout_sec < 1:
        raise ValueError(f'[limits].answer_timeout_sec — не меньше 1, получено {settings.limits.answer_timeout_sec}')
    return settings
