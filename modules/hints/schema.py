# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Схема настроек модуля подсказок (арх §13) — валидирует ядро (`kernel_get_module_settings_atomic(schema)`)."""
import dataclasses


@dataclasses.dataclass
class LimitsSettings:
    max_per_insert: int = 3
    max_hint_chars: int = 2000
    min_every_minutes: int = 30
    min_every_ktokens: int = 5
    min_every_messages: int = 3
    default_times: int = 20
    variants_per_declaration: int = 6
    scan_limit: int = 4000


@dataclasses.dataclass
class SoftcapSettings:
    soft: int = 3
    hard: int = 8
    hard_everything_inside: int = 2
    phrases: list[str] = dataclasses.field(default_factory=list)


@dataclasses.dataclass
class CreationSettings:
    """Печать при создании агента (решение владельца 06.11): у каждой части — «писать ли» и шаблон рендера ядра."""
    system_prompt_enabled: bool = False
    system_prompt: str = ''
    date_enabled: bool = True
    date: str = 'Now: {{now.date}}'
    time_enabled: bool = True
    time: str = 'Time: {{now.time}}'
    zone_enabled: bool = False
    zone: str = 'Time zone: UTC{{now.zone}}'
    refresh_seconds: int = 60


@dataclasses.dataclass
class StockReminder:
    """Стоковое напоминание: шаблон, период «N minutes | N messages | N ktokens», сколько раз (0 — без предела)."""
    text: str = ''
    every: str = '60 minutes'
    times: int = 0


@dataclasses.dataclass
class HintsSettings:
    limits: LimitsSettings = dataclasses.field(default_factory=LimitsSettings)
    softcap: SoftcapSettings = dataclasses.field(default_factory=SoftcapSettings)
    creation: CreationSettings = dataclasses.field(default_factory=CreationSettings)
    stock: dict[str, StockReminder] = dataclasses.field(default_factory=dict)
