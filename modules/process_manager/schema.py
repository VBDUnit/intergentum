# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Схема настроек модуля менеджмента процессов (арх §13) — валидирует ядро (`kernel_get_module_settings_atomic`).

Таймаутов здесь нет: таймаут тулов — штатный механизм ядра (`default_timeout` + `[tool_timeouts]`). Глобальную
паузу модуль не читает: новые вызовы на паузе не стартуют — забота обвязки тула в ядре (вердикт 19.10)."""
import dataclasses


@dataclasses.dataclass
class ListSettings:
    # Потолок строк перечня: сотни процессов загруженной машины съели бы контекст агента (арх II.6).
    max_rows: int = 200
    # Командные строки чужих процессов — пути, ключи, токены; по умолчанию не показываются (арх §13).
    include_command_line: bool = False

    def __post_init__(self):
        if not 10 <= self.max_rows <= 10000:
            raise ValueError(f'[list].max_rows must be from 10 to 10000, got {self.max_rows}')


@dataclasses.dataclass
class KillSettings:
    # Ожидание после мягкого сигнала до жёсткого, рабочие секунды; 0 — сразу жёстко (арх II.4.1).
    grace_seconds: float = 3.0

    def __post_init__(self):
        if not 0 <= self.grace_seconds <= 60:
            raise ValueError(f'[kill].grace_seconds must be from 0 to 60, got {self.grace_seconds}')


@dataclasses.dataclass
class TextsSettings:
    bank_ru: str = 'texts/ru.toml'
    bank_en: str = 'texts/en.toml'
    # Сколько готовых вариантов каждого шаблона заготовить в `init` (генератор вариантов из-под замка не зовётся).
    variants: int = 8


@dataclasses.dataclass
class ProcessManagerSettings:
    list: ListSettings = dataclasses.field(default_factory=ListSettings)
    kill: KillSettings = dataclasses.field(default_factory=KillSettings)
    texts: TextsSettings = dataclasses.field(default_factory=TextsSettings)
