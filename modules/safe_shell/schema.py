# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Схема настроек модуля безопасной оболочки (арх §13) — валидирует ядро (`kernel_get_module_settings_atomic`).

Из таблицы арх §13 здесь только то, что модуль действительно применяет: заведённая, но не действующая настройка
обманула бы оператора. Библиотека 0.2.0 снаружи не принимает три: `[pool].idle_seconds` (гашения простаивающих
процессов в ней нет), `[limits].expanded_bytes` (в пределах разбора такого нет) и `[cancel].grace_ms` (отсрочка —
атрибут хоста в секундах, не параметр) — вопрос в отчёте захода."""
import dataclasses
import re

#: Разделители commands зарезервированы и в именах команд базового набора и каталога.
COMMAND_SEPARATOR = re.compile(r'[,;]')


def _in_range(section, name, value, low, high):
    if not low <= value <= high:
        raise ValueError(f'[{section}].{name} must be from {low} to {high}, got {value}')


@dataclasses.dataclass
class PoolSettings:
    # Сколько процессов оболочки держит хост (арх §13): столько строк исполняется одновременно.
    size: int = 4

    def __post_init__(self):
        _in_range('pool', 'size', self.size, 1, 32)


@dataclasses.dataclass
class LimitsSettings:
    # Таймаут тула для менеджера тулов, секунды (арх §7, §13).
    tool_timeout_sec: int = 600
    # Пределы разбора строки (арх §13) — одни у хоста, у процесса оболочки и у утверждений: библиотека отдаёт их
    # процессу с каждым прогоном, утверждения разбирают с ними же. Умолчания — умолчания библиотеки (`lexer.Limits`).
    input_bytes: int = 262144
    word_bytes: int = 8192
    nesting: int = 32
    pipeline_links: int = 64
    commands_per_line: int = 256
    # Окно копирования файла (`cp`): читается и пишется кусками такого размера — большой файл в память целиком не
    # поднимается.
    copy_window_bytes: int = 1048576
    max_console_chars: int = 20000

    def __post_init__(self):
        _in_range('limits', 'tool_timeout_sec', self.tool_timeout_sec, 10, 86400)
        _in_range('limits', 'input_bytes', self.input_bytes, 4096, 4194304)
        _in_range('limits', 'word_bytes', self.word_bytes, 256, 65536)
        _in_range('limits', 'nesting', self.nesting, 4, 128)
        _in_range('limits', 'pipeline_links', self.pipeline_links, 2, 256)
        _in_range('limits', 'commands_per_line', self.commands_per_line, 4, 1024)
        _in_range('limits', 'copy_window_bytes', self.copy_window_bytes, 65536, 67108864)
        _in_range('limits', 'max_console_chars', self.max_console_chars, 0, 10000000)


#: Режимы ссылок библиотеки (SafeShell 0.7.0, `Host(links=)`; решение владельца 12.11).
LINK_MODES = ('deny', 'deny_except', 'allow')
#: Запись списка исключений «папка системных шрифтов этой ОС» — её путь знает дверь шрифтов (`fonts.build`).
SYSTEM_FONTS = 'system_fonts'


@dataclasses.dataclass
class LinksSettings:
    # Режим ссылок в путях команд (решение владельца 12.11): запрещены везде / везде, кроме папок-исключений (там —
    # только чтение) / разрешены.
    mode: str = 'deny_except'
    # Папки-исключения: абсолютные пути либо `system_fonts`; абсолютность и нормализацию проверяет библиотека при
    # создании хоста — громким отказом.
    exceptions: list[str] = dataclasses.field(default_factory=lambda: [SYSTEM_FONTS])

    def __post_init__(self):
        if self.mode not in LINK_MODES:
            raise ValueError(f'[links].mode must be one of {", ".join(LINK_MODES)}, got {self.mode!r}')
        if not all(self.exceptions):
            raise ValueError(f'[links].exceptions: an empty path in {self.exceptions!r}')


@dataclasses.dataclass
class CommandsSettings:
    # Имя служебной подпапки с файлами команд у модулей (арх §0.5, §13).
    folder: str = '.safe_shell'
    always_available: list[str] = dataclasses.field(default_factory=lambda: ['echo', 'pwd', 'ls', 'dir', 'mkdir', 'cd'])

    def __post_init__(self):
        for name in self.always_available:
            if COMMAND_SEPARATOR.search(name):
                raise ValueError(f'[commands].always_available expects individual names, got {name!r}')


@dataclasses.dataclass
class TextsSettings:
    bank_ru: str = 'texts/ru.toml'
    bank_en: str = 'texts/en.toml'
    # Сколько готовых вариантов каждого шаблона заготовить в `init`.
    variants: int = 8


@dataclasses.dataclass
class PathSettings:
    auto_working_dir: bool = True
    auto_system_fonts: bool = True


@dataclasses.dataclass
class SafeShellSettings:
    paths: PathSettings = dataclasses.field(default_factory=PathSettings)
    pool: PoolSettings = dataclasses.field(default_factory=PoolSettings)
    limits: LimitsSettings = dataclasses.field(default_factory=LimitsSettings)
    links: LinksSettings = dataclasses.field(default_factory=LinksSettings)
    commands: CommandsSettings = dataclasses.field(default_factory=CommandsSettings)
    texts: TextsSettings = dataclasses.field(default_factory=TextsSettings)
