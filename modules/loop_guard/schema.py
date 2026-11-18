# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Схема настроек модуля защиты от зацикливаний (арх §13; ТЗ `TZ_loop_guard_12_11` §11) — валидирует ядро
(`kernel_get_module_settings_atomic(schema)`). Пороги детекторов — в политиках, не здесь."""
import dataclasses


@dataclasses.dataclass
class PoliciesSettings:
    default: str = 'balanced'


@dataclasses.dataclass
class ModeSettings:
    observe: bool = False


@dataclasses.dataclass
class CatsSettings:
    use_workspace_seed: bool = True


@dataclasses.dataclass
class BudgetSettings:
    max_us_per_chunk: int = 1992
    expensive_every_chars: int = 512
    analysis_after_tokens: int = 1024


@dataclasses.dataclass
class WindowSettings:
    stream_chars: int = 4096
    feed_messages: int = 12


@dataclasses.dataclass
class StagesSettings:
    healed_hold_sec: int = 9


@dataclasses.dataclass
class LogSettings:
    calibration: bool = True


@dataclasses.dataclass
class LoopGuardSettings:
    policies: PoliciesSettings = dataclasses.field(default_factory=PoliciesSettings)
    mode: ModeSettings = dataclasses.field(default_factory=ModeSettings)
    cats: CatsSettings = dataclasses.field(default_factory=CatsSettings)
    budget: BudgetSettings = dataclasses.field(default_factory=BudgetSettings)
    window: WindowSettings = dataclasses.field(default_factory=WindowSettings)
    stages: StagesSettings = dataclasses.field(default_factory=StagesSettings)
    log: LogSettings = dataclasses.field(default_factory=LogSettings)
