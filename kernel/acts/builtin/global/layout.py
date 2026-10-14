# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Раскладка байт хранилища глобальных переменных (проект — `design_globals_manager.md` §3).

Little-endian для полей; СЛОВА ПУБЛИКАЦИИ (ручка кластера, слова каталога, хвост кластера, активная половина
каталога) — нативный порядок, выровненные 8 байт: `struct` в CPython пишет их одним `memcpy` восьми байт, то есть
одной машинной записью — процесс, убитый в любой момент, оставляет слово целиком старым или целиком новым. На
этом стоит устойчивость к смерти писателя: всё, на что слово указывает, дописывается ДО записи слова. Открытие
хранилища проверяет `sys.byteorder == 'little'`, поэтому нативный и little-endian порядок совпадают.
"""
import struct

#: Версия раскладки: растёт при любом изменении байт; чужая версия — отказ подключения.
LAYOUT_VERSION = 5

U64 = struct.Struct('<Q')
I64 = struct.Struct('<q')
F64 = struct.Struct('<d')
#: Слово публикации — одна машинная запись 8 байт (см. шапку).
WORD = struct.Struct('@Q')

CONTROL_MAGIC = int.from_bytes(b'FMGLOBAL', 'little')
CLUSTER_MAGIC = int.from_bytes(b'FMCLUSTR', 'little')


def align8(value):
    return (value + 7) & ~7


# --- управляющий сегмент: шапка ---
H_MAGIC = 0
H_VERSION = 8
H_KIND = 16                 # 0 — обычное хранилище, 1 — ядерное
H_ROOT_PID = 24
H_ROOT_HEARTBEAT = 32       # монотонные секунды мира: последний такт фона корня
H_CLUSTER_BYTES = 40
H_MAX_CLUSTERS = 48
H_CATALOG_CAPACITY = 56
H_READER_SLOTS = 64
H_WRITER_SLOTS = 72
H_MIN_FREE = 80
H_MAX_FREE = 88
H_CATALOG_LIVE = 96         # живых записей каталога
H_CATALOG_DEAD = 104        # надгробий активной половины
#: Слово публикации: поколение зеркала пары хранилищ (ТЗ 1.15ж, пакет 6.6) — растёт на каждое изменение, которое
#: уходит волной; живёт в шапке обычного хранилища, ядерное считает тем же счётчиком. До 1.14 здесь был почтовый
#: ящик заявок на пополнение.
H_MIRROR_GENERATION = 112
H_GENERATION = 120          # счётчик поколений кусков
H_FLAGS = 128               # бит 0 — хранилище закрывается
H_LONG_HOLD = 136          # порог долгого удержания замка (предупреждение, не смерть)
H_CATALOG_ACTIVE = 144      # слово публикации: активная половина каталога (0/1)
H_REFILL_SERVED = 152       # номер прохода корня: растёт каждым проходом (свежесть отказа «исчерпан»)
H_ROOT_TOKEN = 160          # жетон старта корня (личность корня = pid + жетон)
H_LOCK_PATH_LENGTH = 168    # длина пути файла замков в области пути (байт UTF-8)
HEADER_BYTES = 256
#: Область пути файла замков — сразу за шапкой: ребёнок берёт путь отсюда, а не из своего `TMPDIR` (у корня и
#: ребёнка окружение может различаться — тогда ребёнок не нашёл бы файл замков).
PATH_AREA = 1024
FLAG_CLOSING = 1
#: Корень не смог выдать кусок: все номера кластеров заняты — ждущий получает `GlobalStoreFullError`, а не вечность.
FLAG_EXHAUSTED = 4

# --- доска ответов на заявки на толстые кластеры (слот занимает корень, получив заявку рассылкой) ---
FAT_SLOTS = 16
FAT_SLOT = 40
F_PID, F_SIZE, F_STATUS, F_CLUSTER, F_TOKEN = 0, 8, 16, 24, 32
#: Статус 1 был «заявлено» почтового ящика 1.8 — снят вместе с ящиком (ТЗ 1.14 §2.8); номер не переиспользуется.
FAT_FREE, FAT_READY, FAT_CREATING, FAT_REFUSED = 0, 2, 3, 4

# --- таблица кластеров ---
TABLE_ENTRY = 48
T_STATE, T_FLAGS, T_SIZE, T_GENERATION, T_FREE, T_LIVE = 0, 8, 16, 24, 32, 40
ABSENT, CREATING, FREE, ACTIVE, RETIRING = 0, 1, 2, 3, 4
STATE_NAMES = {ABSENT: 'absent', CREATING: 'creating', FREE: 'free', ACTIVE: 'active', RETIRING: 'retiring'}
T_FLAG_FAT = 1

# --- каталог: запись = слово хеша + слово места ---
CATALOG_ENTRY = 16
C_HASH, C_PLACE = 0, 8
EMPTY, TOMBSTONE = 0, 1

# --- файл замков: байт 0 — пул, 1 — служебный замок каталога, 2 — замок поколения зеркала, 3+i — служебный замок
# кластера i ---
POOL_MUTEX_INDEX = 0
CATALOG_MUTEX_INDEX = 1
GENERATION_MUTEX_INDEX = 2
CLUSTER_MUTEX_BASE = 3


class ControlLayout:
    """Смещения областей управляющего сегмента по параметрам хранилища."""

    __slots__ = ('max_clusters', 'catalog_capacity', 'lock_size', 'fat_at', 'locks_at', 'table_at', 'catalog_at',
                 'size')

    def __init__(self, max_clusters, catalog_capacity, lock_size):
        self.max_clusters = max_clusters
        self.catalog_capacity = catalog_capacity
        self.lock_size = align8(lock_size)
        self.fat_at = HEADER_BYTES + PATH_AREA
        self.locks_at = self.fat_at + FAT_SLOTS * FAT_SLOT
        self.table_at = self.locks_at + (1 + max_clusters) * self.lock_size
        self.catalog_at = self.table_at + max_clusters * TABLE_ENTRY
        self.size = self.catalog_at + 2 * catalog_capacity * CATALOG_ENTRY      # две половины (переупаковка)

    def lock_block(self, number):
        """Блок держателей: №0 — каталог, №1+i — кластер i."""
        return self.locks_at + number * self.lock_size

    def table_entry(self, index):
        return self.table_at + index * TABLE_ENTRY

    def catalog_half(self, half):
        return self.catalog_at + half * self.catalog_capacity * CATALOG_ENTRY


# --- кластер ---
K_MAGIC = 0
K_INDEX = 8
K_GENERATION = 16
K_SIZE = 24
K_HANDLES = 32              # ёмкость таблицы ручек
K_HINT = 40                 # подсказка свободной ручки
K_TAIL = 48                 # слово публикации: конец занятой области блоков
K_USED = 56                 # байт в живых блоках
K_LIVE = 64                 # живых ручек
K_FLAGS = 72
CLUSTER_HEADER = 128
HANDLE = 8
#: Заголовок блока: размер блока, длина полезной нагрузки, владелец (индекс ручки + 1; 0 — блок свободен).
BLOCK_HEADER = 24
B_SIZE, B_LENGTH, B_OWNER = 0, 8, 16
#: Остаток расщепления меньше этого — не отделяется (блок чуть больше нужного, зато без мусорных крошек).
SPLIT_MIN = 64
#: Ручек на байт обычного кластера: 1 на 256 байт — 4096 на 1 МиБ (значение с именем и конвертом 078 редко
#: меньше сотни байт, так что ручки кончаются не раньше места).
BYTES_PER_HANDLE = 256


def handle_capacity(size, fat):
    return 1 if fat else max(16, size // BYTES_PER_HANDLE)


def data_start(capacity):
    return align8(CLUSTER_HEADER + capacity * HANDLE)
