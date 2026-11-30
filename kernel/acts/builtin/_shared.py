# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Общие помощники тел встроенных актов `fs.*` и `block.*` (ревизия 1.1–1.10, этап 8; арх 041 §2, 041_builtin).

Тела актов — функции модуля без замыканий; импорт помощника из соседнего модуля замыкания не создаёт (гейт тела
проверяет `__closure__` и `co_freevars`). Здесь — проверка пути и байт, диагностика ошибок ОС единым текстом,
дедлайн-предикат для блокирующего шага в пуле, открытие со смещением и чтение окна. Единственное место ядра
(вместе с доменами `fs`, `block`, `sys`), где `open`/`os`/`time` легальны.
"""
#: MECHANISM: Помощники тел актов
from kernel.acts.errors import ActRefusedError, ActRefusedTypeError, ActRefusedValueError
import datetime
import time

from sync.base import deadline_sanity


def check_path(path):
    if not isinstance(path, str) or not path:
        raise ActRefusedValueError('путь — непустая строка')
    return path


def local_time(timestamp):
    """Время файла — `datetime` с местным поясом: одно представление времени на систему (второе ревью, S-02)."""
    return datetime.datetime.fromtimestamp(timestamp).astimezone()


def check_bytes(data):
    if not isinstance(data, bytes):
        raise ActRefusedTypeError(f'данные — bytes, получено {type(data).__name__}')
    return data


def diag(error, path):
    """Ошибка ОС → та же ошибка с человеческим текстом и путём; незнакомая — как есть."""
    if isinstance(error, ActRefusedError):
        return error
    if isinstance(error, FileNotFoundError):
        return FileNotFoundError(f'файл не найден: {path}')
    if isinstance(error, PermissionError):
        return PermissionError(f'нет прав: {path}')
    if isinstance(error, IsADirectoryError):
        return IsADirectoryError(f'это папка, не файл: {path}')
    if isinstance(error, FileExistsError):
        return FileExistsError(f'уже существует: {path}')
    return error


def step_sanity(seconds):
    """`sanity` блокирующего шага тела акта в пуле: «дедлайн ещё не истёк» по часам ОС (тело акта и есть внешний мир;
    вечного ожидания не существует). Фабрика — общая слоя (`sync.base.deadline_sanity`), здесь — только выбор часов."""
    return deadline_sanity(seconds, time.monotonic)


def close_handle(handle):
    """Закрыть файл, открытый телом акта для прерванного ожидания (`release` у `run_blocking_acquire`): ожидание
    отменили, пока поток открывал файл, — открытый файл не должен ждать сборщика."""
    handle.close()


def open_at(path, offset, mode='rb'):
    """Открыть файл и встать на смещение; ошибки ОС — диагностируемые."""
    try:
        handle = open(check_path(path), mode)
    except OSError as error:
        raise diag(error, path) from None
    if offset:
        handle.seek(offset)
    return handle


def read_window(path, offset=0, length=None):
    """Прочитать `length` байт со смещения `offset` (`None` — до конца файла); ошибки ОС — диагностируемые."""
    try:
        with open(check_path(path), 'rb') as handle:
            if offset:
                handle.seek(offset)
            return handle.read() if length is None else handle.read(length)
    except OSError as error:
        raise diag(error, path) from None
