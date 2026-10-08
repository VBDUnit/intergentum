# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Запись сборки (070 §2 п.3–4): единственные касания внешнего мира мимо актов — чтения конфигов точкой входа и
запись boot-лога ядром — видны поимённо. Точка входа передаёт прочитанное ядру при сборке (`Kernel(boot_reads=…)`);
ядро дописывает свою запись (boot-лог) и его строки до «boot complete», запечатывает и отдаёт дверью
`kernel_get_boot_record_atomic`. Модуль — лист: только неизменяемые структуры."""
import dataclasses


@dataclasses.dataclass(frozen=True, slots=True)
class FileRead:
    """Файл, прочитанный мимо актов: путь и байты на момент чтения."""

    path: str
    content: bytes


@dataclasses.dataclass(frozen=True, slots=True)
class FileWrite:
    """Файл, записанный мимо актов: путь и режим открытия."""

    path: str
    mode: str


@dataclasses.dataclass(frozen=True, slots=True)
class BootRecord:
    """Запечатанная запись сборки: прочитанное, записанное, строки boot-лога до «boot complete» (кортежи)."""

    reads: tuple = ()
    writes: tuple = ()
    bootlog_lines: tuple = ()

    def __post_init__(self):
        for name, kind in (('reads', FileRead), ('writes', FileWrite), ('bootlog_lines', str)):
            items = tuple(getattr(self, name))
            if not all(isinstance(item, kind) for item in items):
                raise TypeError(f'запись сборки: {name} — кортеж {kind.__name__}')
            object.__setattr__(self, name, items)
