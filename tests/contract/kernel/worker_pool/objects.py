# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Образцы удалённых объектов воркера (ТЗ 1.11г §2.2): классы, генераторы, функции над несколькими объектами.
Модуль импортируется по имени в воркере, как настоящий код задачи; внешний мир здесь — только помощниками `tests/_support/world.py` (они не импортируют ядро).

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import asyncio
from tests._support import world, worker_gates

#: Сюда «утекает» объект, который держит на себя ссылку вне таблицы воркера.
LEAKED = []


class Counter:
    def __init__(self, start=0):
        self.value = start

    def add(self, step=1):
        self.value += step
        return self.value

    async def add_async(self, step):
        await asyncio.sleep(0)
        self.value += step
        return self.value

    def pid(self):
        return world.getpid()

    def slow(self, seconds):
        world.sleep(seconds)
        return self.value


class Leaky:
    """Объект, который не умирает при удалении из таблицы: ссылка на него лежит в модуле."""

    def __init__(self):
        LEAKED.append(self)


def numbers(count):
    for index in range(count):
        yield index


async def numbers_async(count):
    for index in range(count):
        await asyncio.sleep(0)
        yield index


def endless_with_witness(path):
    """Генератор: первый элемент сразу, второй — никогда (свидетель — файл с числом выданных)."""
    with world.open_file(path, 'a', encoding='utf-8') as witness:
        witness.write('1')
    yield 'первый'
    world.sleep(3600)
    yield 'второй'


def sum_counters(first, second):
    return first.value + second.value


def counter_type(obj):
    return type(obj).__name__


def spawn_grandchild():
    """Запустить долгий процесс-внука и вернуть его pid (проверка убийства группы)."""
    child = world.start_process([world.PYTHON, '-c', 'import time; time.sleep(3600)'])
    return child.pid


def make_local_class():
    class Local:
        pass
    return Local


def instantiate_name(factory):
    """Получить вызываемое аргументом (путь превращён в воркере в сам класс) и вернуть имя типа созданного."""
    return type(factory()).__name__


class ChunkKeeper:
    """Объект, который получает чанк при создании, а читает его тело позже, отдельным шагом: между созданием и
    чтением хозяин обязан держать файл тела (скоуп тела живёт, пока живёт аренда)."""

    def __init__(self, chunk):
        self.chunk = chunk

    async def read(self):
        data = bytes(await self.chunk.read_async(0, self.chunk.size))
        return {'size': len(data), 'head': data[:16],
                'by_reference': self.chunk.body_location_atomic().placement != 'in_memory'}


class SlowToDelete:
    """Объект, чьё удаление из таблицы воркера долгое: очистка аренды с таким остатком — окно для отмены. Окно — не
    время, а ворота: удаление отмечает «вошёл» и держится, пока тест не откроет «cleanup» (или не убьёт воркер)."""

    def __init__(self, directory):
        self.directory = directory

    def __del__(self):
        worker_gates.hold_quiet(self.directory, 'cleanup')
