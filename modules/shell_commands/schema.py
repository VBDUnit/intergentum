# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Схема настроек модуля запуска команд оболочки (арх §13) — валидирует ядро (`kernel_get_module_settings_atomic`).

Из таблицы арх §13 здесь только то, что модуль применяет. `[limits].memory_cap_mb` не заведён: ни один акт запуска
процесса потолка памяти не умеет (вопрос в отчёте захода); приоритет и привязка к ядрам аргументами тула не
выставляются (у модуля менеджмента процессов — своё дело)."""
import dataclasses


def _in_range(section, name, value, low, high):
    if not isinstance(value, int) or isinstance(value, bool) or not low <= value <= high:
        raise ValueError(f'[{section}].{name} must be an integer from {low} to {high}, got {value!r}')


@dataclasses.dataclass
class PoolSettings:
    # Сколько команд оболочки и программ (оба тула вместе) идут одновременно; сверх — ожидание очереди в пределах таймаута тула (арх §13, В11).
    max_concurrent: int = 4

    def __post_init__(self):
        _in_range('pool', 'max_concurrent', self.max_concurrent, 1, 64)


@dataclasses.dataclass
class ShellsSettings:
    # Оболочка по умолчанию на Windows (арх §13): cmd или powershell. На Linux/macOS — bash (или sh).
    windows_default: str = 'powershell'
    # Предлагать bash через WSL, если найден wsl.exe (арх §13, II.2.3).
    allow_wsl: bool = True
    # Дополнительные оболочки строками «имя=путь» (без «=» — имя из пути).
    extra: list[str] = dataclasses.field(default_factory=list)

    def __post_init__(self):
        if self.windows_default not in ('cmd', 'powershell'):
            raise ValueError(f'[shells].windows_default must be cmd or powershell, got {self.windows_default!r}')
        if not isinstance(self.allow_wsl, bool):
            raise ValueError(f'[shells].allow_wsl must be a boolean, got {self.allow_wsl!r}')


@dataclasses.dataclass
class LimitsSettings:
    # Таймаут обоих тулов для менеджера тулов, секунды (арх §7, §13); оператор переопределяет в [tool_timeouts].
    tool_timeout_sec: int = 600
    # Потолок вывода в ответе тула, символов: превышение обрезается с пометкой, полный вывод — в ленте тула (арх §13).
    max_output_chars: int = 20000

    def __post_init__(self):
        _in_range('limits', 'tool_timeout_sec', self.tool_timeout_sec, 10, 86400)
        _in_range('limits', 'max_output_chars', self.max_output_chars, 0, 1000000)


@dataclasses.dataclass
class HashSettings:
    # Алгоритм потокового хеша запускаемого файла (имя hashlib); проверка — актом fs.binary.hash.
    algorithm: str = 'sha256'
    # Предел размера файла для проверки хешем, байт (арх §13, II.4): тяжелее — отказ, не молчаливый пропуск.
    max_file_bytes: int = 1073741824

    def __post_init__(self):
        if not isinstance(self.algorithm, str) or not self.algorithm:
            raise ValueError(f'[hash].algorithm must be a non-empty string, got {self.algorithm!r}')
        _in_range('hash', 'max_file_bytes', self.max_file_bytes, 1, 1024 * 1024 * 1024 * 1024)


@dataclasses.dataclass
class TextsSettings:
    bank_ru: str = 'texts/ru.toml'
    bank_en: str = 'texts/en.toml'
    # Сколько готовых вариантов каждого шаблона заготовить в `init`.
    variants: int = 8


@dataclasses.dataclass
class ShellCommandsSettings:
    pool: PoolSettings = dataclasses.field(default_factory=PoolSettings)
    shells: ShellsSettings = dataclasses.field(default_factory=ShellsSettings)
    limits: LimitsSettings = dataclasses.field(default_factory=LimitsSettings)
    hash: HashSettings = dataclasses.field(default_factory=HashSettings)
    texts: TextsSettings = dataclasses.field(default_factory=TextsSettings)
