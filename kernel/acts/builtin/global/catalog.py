# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Каталог: имя (casefold) → (кластер, ручка) — хеш-таблица с открытой адресацией в управляющем сегменте.

Запись — два слова: слово хеша (`0` пусто, `1` надгробие, иначе 64-битный `blake2b` имени, приведённый к ≥ 2 —
одинаков во всех процессах; встроенный `hash()` случаен по процессам) и слово места (`кластер << 32 | ручка`).
Вставка: слово места → слово хеша (публикация); удаление: слово хеша := 1. Имя хранится в блоке значения и
сверяется при поиске — совпадение хешей без совпадения имени переменные не путает.

Две половины: переупаковка (сбор надгробий) строит таблицу в неактивной половине и публикует её одним словом
`H_CATALOG_ACTIVE` — убийство посреди переупаковки оставляет старую половину целой. Все мутации — под write-замком
каталога; чтения — под read-замком.
"""
import hashlib

from sync.shared_memory import as_memory

from .layout import (C_HASH, C_PLACE, CATALOG_ENTRY, EMPTY, H_CATALOG_ACTIVE, H_CATALOG_DEAD, H_CATALOG_LIVE,
                     TOMBSTONE, U64, WORD)


def name_hash(folded):
    """64-битный хеш casefold-имени, ≥ 2 (0 и 1 — служебные слова)."""
    value = int.from_bytes(hashlib.blake2b(folded.encode('utf-8'), digest_size=8).digest(), 'little')
    return value if value >= 2 else value + 2


def pack_place(cluster, handle):
    return (cluster << 32) | handle


def unpack_place(place):
    return place >> 32, place & 0xFFFF_FFFF


class Catalog:
    __slots__ = ('_memory', '_layout', '_capacity')

    def __init__(self, memory, layout):
        self._memory = as_memory(memory)
        self._layout = layout
        self._capacity = layout.catalog_capacity

    @property
    def _buf(self):
        return self._memory.buf

    @property
    def capacity(self):
        return self._capacity

    def _base(self):
        return self._layout.catalog_half(WORD.unpack_from(self._buf, H_CATALOG_ACTIVE)[0])

    def _entry(self, base, slot):
        at = base + slot * CATALOG_ENTRY
        return WORD.unpack_from(self._buf, at + C_HASH)[0], WORD.unpack_from(self._buf, at + C_PLACE)[0]

    def live(self):
        return U64.unpack_from(self._buf, H_CATALOG_LIVE)[0]

    def dead(self):
        return U64.unpack_from(self._buf, H_CATALOG_DEAD)[0]

    def _count(self, field, delta):
        U64.pack_into(self._buf, field, max(0, U64.unpack_from(self._buf, field)[0] + delta))

    def candidates(self, hashed):
        """Записи с этим хешем по пути пробы: `((слот, место), …)`; проба кончается на пустом слове."""
        base = self._base()
        out = []
        slot = hashed % self._capacity
        for _ in range(self._capacity):
            word, place = self._entry(base, slot)
            if word == EMPTY:
                break
            if word == hashed:
                out.append((slot, place))
            slot = (slot + 1) % self._capacity
        return tuple(out)

    def insert(self, hashed, place):
        """Вставить (имени в таблице нет — проверил вызывающий под тем же write-замком)."""
        for _attempt in range(2):
            base = self._base()
            slot = hashed % self._capacity
            for _ in range(self._capacity):
                word, _place = self._entry(base, slot)
                if word in (EMPTY, TOMBSTONE):
                    at = base + slot * CATALOG_ENTRY
                    WORD.pack_into(self._buf, at + C_PLACE, place)
                    WORD.pack_into(self._buf, at + C_HASH, hashed)          # публикация
                    self._count(H_CATALOG_LIVE, +1)
                    if word == TOMBSTONE:
                        self._count(H_CATALOG_DEAD, -1)
                    return
                slot = (slot + 1) % self._capacity
            if not self.dead():
                break
            self.repack()
        from kernel.globals.errors import GlobalStoreFullError
        raise GlobalStoreFullError(f'каталог глобальных переменных полон ({self._capacity} записей): поднимите '
                                   f'настройку ёмкости каталога')

    def relocate(self, slot, place):
        WORD.pack_into(self._buf, self._base() + slot * CATALOG_ENTRY + C_PLACE, place)

    def remove(self, slot):
        WORD.pack_into(self._buf, self._base() + slot * CATALOG_ENTRY + C_HASH, TOMBSTONE)
        self._count(H_CATALOG_LIVE, -1)
        self._count(H_CATALOG_DEAD, +1)
        if self.dead() > self._capacity // 4:
            self.repack()

    def entries(self):
        """Живые записи `((слот, хеш, место), …)`."""
        base = self._base()
        out = []
        for slot in range(self._capacity):
            word, place = self._entry(base, slot)
            if word > TOMBSTONE:
                out.append((slot, word, place))
        return tuple(out)

    def repack(self):
        """Переупаковать в другую половину без надгробий и опубликовать её (под write-замком каталога)."""
        entries = self.entries()
        active = WORD.unpack_from(self._buf, H_CATALOG_ACTIVE)[0]
        other = 1 - active
        base = self._layout.catalog_half(other)
        self._buf[base:base + self._capacity * CATALOG_ENTRY] = bytes(self._capacity * CATALOG_ENTRY)
        for _slot, hashed, place in entries:
            slot = hashed % self._capacity
            while WORD.unpack_from(self._buf, base + slot * CATALOG_ENTRY + C_HASH)[0] != EMPTY:
                slot = (slot + 1) % self._capacity
            at = base + slot * CATALOG_ENTRY
            WORD.pack_into(self._buf, at + C_PLACE, place)
            WORD.pack_into(self._buf, at + C_HASH, hashed)
        WORD.pack_into(self._buf, H_CATALOG_ACTIVE, other)                  # публикация половины
        U64.pack_into(self._buf, H_CATALOG_LIVE, len(entries))
        U64.pack_into(self._buf, H_CATALOG_DEAD, 0)

    def recount(self):
        """Пересчитать счётчики (после мёртвого писателя каталога: слова целы, счётчики могли отстать)."""
        live = dead = 0
        base = self._base()
        for slot in range(self._capacity):
            word, _place = self._entry(base, slot)
            if word == TOMBSTONE:
                dead += 1
            elif word > TOMBSTONE:
                live += 1
        U64.pack_into(self._buf, H_CATALOG_LIVE, live)
        U64.pack_into(self._buf, H_CATALOG_DEAD, dead)
