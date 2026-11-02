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
class HintsSettings:
    limits: LimitsSettings = dataclasses.field(default_factory=LimitsSettings)
    softcap: SoftcapSettings = dataclasses.field(default_factory=SoftcapSettings)
