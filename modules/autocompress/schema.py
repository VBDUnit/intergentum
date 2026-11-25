# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Схема настроек модуля (арх §13): датаклассы для валидатора ядра."""
import dataclasses


@dataclasses.dataclass
class Monitor:
    tick_seconds: float = 5.0


@dataclasses.dataclass
class Thresholds:
    threshold_percent: int = 80
    threshold_tokens_abs: int = 0
    keep_last_percent_of_tokens: float = 4.6875  # 6000 токенов при окне 128000
    keep_last_min_count_tokens: int = 2048
    keep_last_n: int = 0
    cooldown_seconds: int = 60


@dataclasses.dataclass
class Waiting:
    wait_tools: bool = True
    wait_timeout: int = 30
    wait_rooms: bool = True


@dataclasses.dataclass
class Compress:
    policy_name: str = ''


@dataclasses.dataclass
class AutocompressSettings:
    monitor: Monitor = dataclasses.field(default_factory=Monitor)
    thresholds: Thresholds = dataclasses.field(default_factory=Thresholds)
    waiting: Waiting = dataclasses.field(default_factory=Waiting)
    compress: Compress = dataclasses.field(default_factory=Compress)


def check(settings):
    """Пределы арх §13: вне — `ValueError` (модуль не загружается, причина названа)."""
    if not 0.5 <= settings.monitor.tick_seconds <= 3600:
        raise ValueError(f'[monitor].tick_seconds — 0.5…3600, получено {settings.monitor.tick_seconds}')
    thresholds = settings.thresholds
    if not 1 <= thresholds.threshold_percent <= 100:
        raise ValueError(f'[thresholds].threshold_percent — 1…100, получено {thresholds.threshold_percent}')
    if not 0 <= thresholds.keep_last_percent_of_tokens <= 100:
        raise ValueError('[thresholds].keep_last_percent_of_tokens — 0…100')
    for name in ('threshold_tokens_abs', 'keep_last_min_count_tokens', 'keep_last_n', 'cooldown_seconds'):
        if getattr(thresholds, name) < 0:
            raise ValueError(f'[thresholds].{name} — не меньше 0, получено {getattr(thresholds, name)}')
    if settings.waiting.wait_timeout < 0:
        raise ValueError(f'[waiting].wait_timeout — не меньше 0, получено {settings.waiting.wait_timeout}')
    return settings
