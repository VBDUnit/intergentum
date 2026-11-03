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
    default_context_window: int = 128000


@dataclasses.dataclass
class GuiSettings:
    min_messages: int = 4


@dataclasses.dataclass
class ResultSettings:
    default_prompt: str = 'Keep what is needed for: {{context|the purpose of the call}}'
    # Глобальные метки ответа-сообщения, которые сжатие переносит на сжатый ответ (решение владельца 03.11).
    carry_meta: list[str] = dataclasses.field(default_factory=lambda: ['import', 'export', 'source'])


@dataclasses.dataclass
class SpeakersSettings:
    """Метки говорящего перед текстом сообщения во входе компактора слияния (ТЗ контракта вызова §4)."""
    you: str = '[you]'
    user: str = '[user]'
    tool: str = '[result of tool {tool}]'
    other: str = '[{sender}]'


@dataclasses.dataclass
class CompressSettings:
    policies: PoliciesSettings = dataclasses.field(default_factory=PoliciesSettings)
    transaction: TransactionSettings = dataclasses.field(default_factory=TransactionSettings)
    limits: LimitsSettings = dataclasses.field(default_factory=LimitsSettings)
    gui: GuiSettings = dataclasses.field(default_factory=GuiSettings)
    result: ResultSettings = dataclasses.field(default_factory=ResultSettings)
    speakers: SpeakersSettings = dataclasses.field(default_factory=SpeakersSettings)


def check(settings):
    """Пределы, которых тип не выражает: вне — `ValueError` (модуль не загружается, причина названа)."""
    if settings.limits.default_context_window < 1:
        raise ValueError(f'[limits].default_context_window — не меньше 1, получено '
                         f'{settings.limits.default_context_window}')
    return settings
