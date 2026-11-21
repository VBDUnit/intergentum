# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модель менеджера блоков (концепт 010; арх 010 §4–§5; `design_block_manager.md` §3.1–§3.2).

Температура — тип объекта-хранилища: `Header` (только шапка) → холодный, `FullBody` (весь массив) → горячий;
отдельного поля температуры не существует. Категория — одна из трёх строк, вморожена при рождении. Признак
«байтов в ОЗУ нет» у синхронной попытки чтения — `None` (один стиль «не нашёл» у функций ядра; пустой результат —
пустой `memoryview`, ошибка — исключение). Записи о файле и итогах — неизменяемые
кортежи: заменяются целиком одной ссылкой, читаются без замков.
"""
import collections

from kernel.blocks.errors import BlockStateError

HOT = 'hot'
COLD = 'cold'
TEMPERATURES = (HOT, COLD)

ALWAYS_HOT = 'always_hot'
CHANGING = 'changing'
ALWAYS_COLD = 'always_cold'
CATEGORIES = (ALWAYS_HOT, CHANGING, ALWAYS_COLD)

#: Виды файла под блоком: своп-файл ядра / файл пользователя под блоком-ссылкой; `reading` — файл читается
#: для создания блока в ОЗУ (ответ «используется ли файл»), записи `FileBacking` у него нет.
FILE_SWAP = 'swap'
FILE_LINK = 'link'
FILE_READING = 'reading'

OPERATION_COOL = 'cool'
OPERATION_WARM = 'warm'


class Header:
    """Хранилище холодного блока: копия первых N байт тела (у блока ≤ N — сами данные). Без `__eq__`:
    CompareExchange сравнивает по тождеству объекта — «проигравший выбрасывается» держится на этом."""

    __slots__ = ('data',)

    def __init__(self, data):
        self.data = data

    def __repr__(self):
        return f'Header({len(self.data)} байт)'


class FullBody:
    """Хранилище горячего блока: весь массив (шапка внутри, нумерация сквозная) плюс тот самый `Header`."""

    __slots__ = ('data', 'header')

    def __init__(self, data, header):
        self.data = data
        self.header = header

    def __repr__(self):
        return f'FullBody({len(self.data)} байт)'


class FixedStorage:
    """Держатель хранилища вечно горячего и вечно холодного блока: хранилище не меняется никогда, поэтому
    вместо `Atomic` — неизменяемая ссылка с тем же API чтения; попытка смены — нарушение инварианта."""

    __slots__ = ('_value',)

    def __init__(self, value):
        self._value = value

    def get(self):
        return self._value

    def compare_exchange(self, comparand, value):
        raise BlockStateError('хранилище вечно горячего или вечно холодного блока не меняется никогда')


#: Файл под блоком: вид, нормализованный путь, отпечаток `(размер, mtime_ns)`, таблица crc32 кусков или `None`,
#: талон лока, размер куска записанных хешей (по умолчанию местный) и обязательный отказ при смене версии файла.
FileBacking = collections.namedtuple('FileBacking', 'kind path fingerprint hashes talon hash_chunk_size strict',
                                     defaults=(None, False))

#: Расположение тела чанка — ответ наружу в чанковых словах (заход 1.11а; `design_structural_serialization.md`
#: §3.3): тело в памяти / в собственном файле системы / в чужом файле / у другого мира (ТЗ 1.15е §2.8: тело живёт
#: у мира-владельца и читается окнами по запросам). Слово «блок» наружу не выходит.
PLACEMENT_IN_MEMORY = 'in_memory'
PLACEMENT_OWN_FILE = 'own_file'
PLACEMENT_FOREIGN_FILE = 'foreign_file'
PLACEMENT_REMOTE = 'remote'
PLACEMENTS = (PLACEMENT_IN_MEMORY, PLACEMENT_OWN_FILE, PLACEMENT_FOREIGN_FILE, PLACEMENT_REMOTE)

#: Удалённая подложка блока (ТЗ 1.15е §2.8): подсказка для диагностики (`name`) и вызываемое
#: `fetch(offset, size) → awaitable bytes`, которое даёт создатель блока — менеджер о мирах и каналах не знает.
RemoteSource = collections.namedtuple('RemoteSource', 'name fetch')

#: Где лежит тело чанка: расположение, размер тела, путь к файлу (`None` в памяти), хранимый отпечаток файла
#: `(размер, mtime_ns)`, таблица crc32 кусков или `None`, размер куска таблицы или `None`.
BodyLocation = collections.namedtuple('BodyLocation', 'placement size path fingerprint hashes hash_chunk_size')

#: Ответ на просьбу сменить температуру: принята ли просьба, изменилась ли температура, причина словами.
TemperatureOutcome = collections.namedtuple('TemperatureOutcome', 'accepted changed reason')

#: Ответ «используется ли файл X»: `kind` — `swap` / `link` / `reading` / `None`, `keys` — ключи блоков-ссылок.
FileUse = collections.namedtuple('FileUse', 'used kind keys')

#: Снимок состояния менеджера для тестов и панели (`kernel_get_swap_state_atomic`).
SwapState = collections.namedtuple(
    'SwapState',
    'tick load ram start target hysteresis swap_enabled statistics_active blocks_total hot cold always_hot changing '
    'always_cold links swaps cools warms flips refusals cold_reads hash_checks corrupted reclassified tombstones held '
    'twins_bytes watched watch_evictions watch_skipped')

#: Итог одного такта фоновой задачи (`kernel_run_swap_cycle_async`).
CycleReport = collections.namedtuple(
    'CycleReport', 'tick aged cooled warmed tombstones_cleared dropped_swaps twins_deleted file_changes load')
