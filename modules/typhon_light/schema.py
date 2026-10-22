# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Схема настроек модуля TyphonLight (арх §13) — валидирует ядро (`kernel_get_module_settings_atomic(schema)`).

Таймаутов здесь нет: таймаут тулов — штатный механизм ядра (`default_timeout` + `[tool_timeouts]`), библиотеке модуль
таймаутов не передаёт (детерминизм вегетативной защиты, арх §8б). Потолка процессов пула (`[pool].max_workers` арх §13)
тоже нет: публичная поверхность библиотеки его не принимает — вопрос в отчёте захода."""
import dataclasses


@dataclasses.dataclass
class LimitsSettings:
    # Запасы серотонина по путям исполнения (арх §13: стартовые, экспериментальные). Величина обязана помещаться в 32
    # бита — она едет в заголовке кадра между процессами (библиотека проверяет до запуска).
    serotonin_tools: int = 10_000_000
    serotonin_assertions: int = 2_000_000
    serotonin_effectors: int = 10_000_000
    # Потолок вывода `print` в финальном сообщении тула, символов.
    max_console_chars: int = 8000


@dataclasses.dataclass
class ToolsSettings:
    # Дефолты опциональных аргументов тулов регулярок (навык `tools` §4: дефолты — в настройках, не в коде).
    default_sub_count: int = 0
    default_maxsplit: int = 0
    max_patterns: int = 8


@dataclasses.dataclass
class TextsSettings:
    # Банки вариативных служебных текстов по языкам — пути относительно папки модуля (арх §13).
    bank_ru: str = 'texts/ru.toml'
    bank_en: str = 'texts/en.toml'
    # Сколько готовых вариантов каждого шаблона заготовить в `init` (генератор вариантов из-под замка не зовётся).
    variants: int = 8


@dataclasses.dataclass
class TyphonLightSettings:
    limits: LimitsSettings = dataclasses.field(default_factory=LimitsSettings)
    tools: ToolsSettings = dataclasses.field(default_factory=ToolsSettings)
    texts: TextsSettings = dataclasses.field(default_factory=TextsSettings)
