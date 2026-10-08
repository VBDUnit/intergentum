# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Маленький читатель файлов точки входа — единственная дверь до-ядерного кода к файлам (070 §2 п.3; вердикт
архитектора по вопросу 6 отчёта 1.14).

Создаётся первым делом после стерилизации stdout; через него и только через него точка входа читает всё, что ей нужно
до актов (настройки ядра, табель модулей). На каждое чтение: размер — до чтения (потолок — физика «конфиг, а не
мусор»), читается не больше потолка + 1 байт, путь и байты запоминаются в запись сборки, в stderr — строка. Голый
`open` в `launch/` вне этого файла отвергает линтер (`launch_reads_through_reader`)."""
import os
import sys
import tomllib

from kernel.boot_record import FileRead


class SmallFileReaderError(Exception):
    """Файл не прочитан или не по форме — текст для stderr точки входа."""


class SmallFileReader:
    def __init__(self, *, max_bytes, trace=None):
        if not isinstance(max_bytes, int) or isinstance(max_bytes, bool) or max_bytes < 1:
            raise ValueError(f'потолок файла — целое ≥ 1, получено {max_bytes!r}')
        self._max = max_bytes
        self._trace = trace if trace is not None else sys.stderr
        self._reads = []

    def read_bytes(self, path, label):
        try:
            size = os.stat(path).st_size
        except OSError as error:
            raise SmallFileReaderError(f'{label} «{path}»: не прочитать — {error.strerror or error}') from None
        if size > self._max:
            raise SmallFileReaderError(f'{label} «{path}»: {size} байт больше потолка {self._max} — это не файл '
                                       f'конфигурации; запуск остановлен')
        try:
            with open(path, 'rb') as stream:
                data = stream.read(self._max + 1)
        except OSError as error:
            raise SmallFileReaderError(f'{label} «{path}»: не прочитать — {error.strerror or error}') from None
        if len(data) > self._max:
            raise SmallFileReaderError(f'{label} «{path}»: вырос больше потолка {self._max} байт во время чтения — '
                                       f'запуск остановлен')
        self._reads.append(FileRead(path, data))
        self._trace.write(f'launch: прочитан мимо актов {label}: {path} ({len(data)} байт)\n')
        self._trace.flush()
        return data

    def read_toml(self, path, label):
        data = self.read_bytes(path, label)
        try:
            return tomllib.loads(data.decode('utf-8'))
        except (UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
            raise SmallFileReaderError(f'{label} «{path}»: не TOML — {error}') from None

    def reads(self):
        """Прочитанное — кортеж `FileRead` в порядке чтения (для записи сборки)."""
        return tuple(self._reads)
