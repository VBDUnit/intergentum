# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Схема настроек модуля безопасной оболочки (арх §13) — валидирует ядро (`kernel_get_module_settings_atomic`).

Из таблицы арх §13 здесь только то, что модуль действительно применяет. Пул (`[pool].size`, `idle_seconds`), пределы
разбора (`[limits].input_bytes` и родня) и отсрочка отмены (`[cancel].grace_ms`) библиотека 0.1.1 снаружи не
принимает: пределы разбора у воркера свои, отсрочка — внутри воркера, а правила доступа задаются хосту при создании,
поэтому хост — на вызов (вопрос в отчёте захода). Заведённая, но не действующая настройка обманула бы оператора."""
import dataclasses


@dataclasses.dataclass
class LimitsSettings:
    # Таймаут тула для менеджера тулов, секунды (арх §7, §13).
    tool_timeout_sec: int = 600

    def __post_init__(self):
        if not 10 <= self.tool_timeout_sec <= 86400:
            raise ValueError(f'[limits].tool_timeout_sec — от 10 до 86400, получено {self.tool_timeout_sec}')


@dataclasses.dataclass
class CommandsSettings:
    # Имя служебной подпапки с файлами команд у модулей (арх §0.5, §13).
    folder: str = '.safe_shell'


@dataclasses.dataclass
class TextsSettings:
    bank_ru: str = 'texts/ru.toml'
    bank_en: str = 'texts/en.toml'
    # Сколько готовых вариантов каждого шаблона заготовить в `init`.
    variants: int = 8


@dataclasses.dataclass
class SafeShellSettings:
    limits: LimitsSettings = dataclasses.field(default_factory=LimitsSettings)
    commands: CommandsSettings = dataclasses.field(default_factory=CommandsSettings)
    texts: TextsSettings = dataclasses.field(default_factory=TextsSettings)
