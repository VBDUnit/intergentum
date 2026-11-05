# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Схема настроек модуля смоук-прогонов (арх §13; ТЗ `TZ_module_smoke` §10) — валидирует ядро
(`kernel_get_module_settings_atomic`)."""
import dataclasses

SETTINGS_STOCK = 'stock'
SETTINGS_USER = 'user'
SETTINGS_SOURCES = (SETTINGS_STOCK, SETTINGS_USER)


def _range(section, name, value, low, high):
    if not isinstance(value, int) or isinstance(value, bool) or not low <= value <= high:
        raise ValueError(f'[{section}].{name} must be an integer from {low} to {high}, got {value!r}')


@dataclasses.dataclass
class RunSettings:
    # Источник настроек копии, если агент не указал (дефолт аргумента `settings`, арх §7).
    default_settings: str = SETTINGS_STOCK
    # Срок прогона, если сценарий не задал свой, рабочие секунды: сценарий с цепочкой агентов на сценарной модели
    # укладывается в минуты; полчаса — с запасом на тяжёлые тулы внутри копии.
    default_timeout_sec: int = 1800
    # Ожидание выхода копии после закрытия её stdin: копия сносит корень и выгружает модули — секунды.
    eof_grace_sec: int = 30
    # Ожидание после мягкого сигнала до жёсткого.
    terminate_grace_sec: int = 10
    # Подпапка рабочей папки для папок прогонов.
    runs_dir: str = 'smoke_runs'
    # Потолок копии стартовых файлов сценария: байты и число файлов (сценарий — не склад данных).
    max_copy_bytes: int = 268435456
    max_copy_files: int = 10000
    # Сколько прогонов одновременно: каждая копия — полная система (секунды старта, своя память); умолчание —
    # решение владельца 05.11.
    max_parallel: int = 2

    def __post_init__(self):
        if self.default_settings not in SETTINGS_SOURCES:
            raise ValueError(f'[run].default_settings must be one of {SETTINGS_SOURCES}, got {self.default_settings!r}')
        _range('run', 'default_timeout_sec', self.default_timeout_sec, 60, 86400)
        _range('run', 'eof_grace_sec', self.eof_grace_sec, 1, 600)
        _range('run', 'terminate_grace_sec', self.terminate_grace_sec, 1, 600)
        _range('run', 'max_copy_bytes', self.max_copy_bytes, 0, 1 << 40)
        _range('run', 'max_copy_files', self.max_copy_files, 0, 10000000)
        _range('run', 'max_parallel', self.max_parallel, 1, 64)
        if not isinstance(self.runs_dir, str) or not self.runs_dir or '/' in self.runs_dir or '\\' in self.runs_dir \
                or self.runs_dir in ('.', '..'):
            raise ValueError(f'[run].runs_dir must be a plain folder name, got {self.runs_dir!r}')


@dataclasses.dataclass
class SummarySettings:
    # Хвост stderr копии в сводке, если она вышла с ошибкой: трассировки Python хватает с запасом.
    stderr_tail_chars: int = 16384
    # Длинная реплика разговора в сводке — первые столько знаков.
    line_chars: int = 2000
    max_files: int = 200
    max_warnings: int = 100

    def __post_init__(self):
        _range('summary', 'stderr_tail_chars', self.stderr_tail_chars, 0, 1048576)
        _range('summary', 'line_chars', self.line_chars, 80, 1048576)
        _range('summary', 'max_files', self.max_files, 0, 100000)
        _range('summary', 'max_warnings', self.max_warnings, 0, 100000)


@dataclasses.dataclass
class SmokeSettings:
    run: RunSettings = dataclasses.field(default_factory=RunSettings)
    summary: SummarySettings = dataclasses.field(default_factory=SummarySettings)
