# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Схема настроек модуля сжатия (арх §13) — валидирует ядро (`kernel_get_module_settings_atomic(schema)`)."""
import dataclasses


@dataclasses.dataclass
class PoliciesSettings:
    dir: str = ''
    default: str = 'default'


@dataclasses.dataclass
class TransactionSettings:
    on_lost_anchor: str = 'retry_once'


@dataclasses.dataclass
class LimitsSettings:
    max_duration_sec: int = 600
    pause_resume_grace_sec: int = 60


@dataclasses.dataclass
class GuiSettings:
    min_messages: int = 4


@dataclasses.dataclass
class ResultSettings:
    default_prompt: str = 'Keep what is needed for: {{context|the purpose of the call}}'


@dataclasses.dataclass
class CompressSettings:
    policies: PoliciesSettings = dataclasses.field(default_factory=PoliciesSettings)
    transaction: TransactionSettings = dataclasses.field(default_factory=TransactionSettings)
    limits: LimitsSettings = dataclasses.field(default_factory=LimitsSettings)
    gui: GuiSettings = dataclasses.field(default_factory=GuiSettings)
    result: ResultSettings = dataclasses.field(default_factory=ResultSettings)
