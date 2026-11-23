# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Функции-образцы задач воркера (ТЗ 1.11в §4). Модуль импортируется по имени — в воркере это делает исполнитель,
как с настоящей задачей. Внешний мир здесь — только помощниками `tests/_support/world.py` (они не импортируют ядро): это код задачи, исполняемый в процессе без ядра.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import asyncio
import sys

from kernel.workers import mark_progress
from tests._support import world


def add(a, b):
    return a + b


def returns_nothing():
    pass


async def async_mul(a, b):
    await asyncio.sleep(0)
    return a * b


def raise_value(text):
    raise ValueError(text)


def exit_with(code):
    world.exit_now(code)


def report_pid():
    return world.getpid()


def report_pid_slowly(seconds):
    world.sleep(seconds)
    return world.getpid()


def is_imported(module):
    return module in sys.modules


def print_and_return(value):
    print('посторонний вывод кода задачи')
    world.flush_stdout()
    return value


def mutate_and_count(items):
    items.append('добавлено в воркере')
    return len(items)


def echo(value):
    return value


def hang_with_witness(path):
    with world.open_file(path, 'a', encoding='utf-8') as witness:
        witness.write('x')
    mark_progress('witness written')
    world.sleep(3600)


def sleep_then(seconds, value):
    world.sleep(seconds)
    return value


def garbage_into_channel():
    """Записать мусор прямо в канал протокола исполнителя (chaos): дескриптор исполнитель кладёт в свой модуль."""
    fd = sys.modules['__main__'].WORKER_PROTOCOL_FD
    world.write_fd(fd, b'GARBAGE IN THE WORKER CHANNEL\r\n')
    return 'мусор записан'


def die_mid_reply():
    """Начать запись блока 078 в канал и умереть посреди него (chaos)."""
    from kernel.serialization import format as fmt
    fd = sys.modules['__main__'].WORKER_PROTOCOL_FD
    world.write_fd(fd, fmt.START_MAGIC + fmt.pack_u32(fmt.VERSION) + fmt.pack_u16(0) + b'\x80\x80\x01' + b'\x00' * 64)
    world.exit_now(9)


class Holder:
    @staticmethod
    def static_add(a, b):
        return a + b

    @classmethod
    def class_name(cls):
        return cls.__name__

    def bound(self):
        return 'экземпляр'


def make_nested():
    def nested():
        return 'вложенная'
    return nested


def _decorate(function):
    def inner(*args, **kwargs):
        return function(*args, **kwargs)
    return inner


@_decorate
def decorated_without_wraps():
    return 'обёрнута'


async def read_chunk(chunk):
    """Прочитать тело чанка стороны без ядра (из памяти или по ссылке на файл) и сказать, откуда."""
    data = bytes(await chunk.read_async(0, chunk.size))
    return {'size': len(data), 'head': data[:16],
            'by_reference': chunk.body_location().placement != 'in_memory'}


async def probe_reads(chunk):
    """Где исполняемся и как читается тело по ссылке: синхронная попытка (в процессе-воркере удаётся всегда) и
    асинхронное чтение."""
    from kernel.workers import is_worker_process
    attempt = chunk.try_read(0, 16)
    return {'pid': world.getpid(), 'in_worker': is_worker_process(),
            'placement': chunk.body_location().placement,
            'sync_read': None if attempt is None else bytes(attempt),
            'async_read': bytes(await chunk.read_async(0, 16))}


def mark_then_exit(marks, code):
    """Отметиться каждой меткой по порядку и умереть кодом `code`: последняя метка должна доехать до пула."""
    for mark in marks:
        mark_progress(mark)
    world.exit_now(code)


def mark_then_hang(marks):
    for mark in marks:
        mark_progress(mark)
    world.sleep(3600)


async def mark_then_hang_async(marks):
    for mark in marks:
        mark_progress(mark)
    await asyncio.sleep(3600)


def mark_then_return(marks, value):
    for mark in marks:
        mark_progress(mark)
    return value


def print_then_exit(code):
    """Обычный вывод — не метка: пул его в хвосте stderr сохраняет, но меткой не считает."""
    print('просто строка в stderr')
    world.flush_stdout()
    world.exit_now(code)
