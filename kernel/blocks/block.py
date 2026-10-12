# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`ByteBlock` — блок байт, internal-носитель тела бинарного чанка (концепт 010 «Блок байт»; арх 010 §4).

Один класс на три категории; температура — тип хранилища (`Header` / `FullBody`), у меняющих температуру
хранилище лежит в `Atomic` и меняется только `CompareExchange` менеджера, у остальных — `FixedStorage`.
Байты неизменяемы; мутабельны температура, статистика чтений, флаг «ошибочный», категория (одна смена —
переклассификация ошибочного в вечно холодный), запись о файле и удалённая подложка (ТЗ 1.15е §2.8: тело у другого
мира; снимается один раз — когда тело скопировано в свой своп при нагреве). Ленивые кеши свойств содержимого (заход 7) —
здесь же, вне снимков.

Многопоточность: путь чтения замков блока не берёт (вердикт 2): читает ссылки, которые пишутся целиком под
write-замком блока (`ReadWriteLock` уровня `LEVEL_BLOCK`, создаётся лениво — у большинства блоков мутаций не
бывает). Функции снятия флага «ошибочный» не существует и создавать её запрещено (концепт 010).
"""
import functools
import weakref

from kernel.blocks.model import (ALWAYS_COLD, ALWAYS_HOT, CATEGORIES, CHANGING, FixedStorage, FullBody, Header)
from sync.atomic import Atomic
from sync.base import LEVEL_COLLECTION, LEVEL_META, holders_alive_sanity
from sync.locks import ReadWriteLock

#: Уровень замка блока в иерархии захвата: между замками коллекций менеджера (10) и `Meta` (20) — под замком
#: блока реестры не трогаются, а мета сущностей может (арх 040 §2; `design_block_manager.md` §3.11).
LEVEL_BLOCK = (LEVEL_COLLECTION + LEVEL_META) // 2


class ByteBlock:
    """Блок байт: наружу — свойства; всё, что меняет состояние, делает только менеджер блоков."""

    __slots__ = ('_key', '_size', '_header_len', '_category', '_storage', '_reads', '_corrupted',
                 '_corruption_reason', '_file', '_remote', '_op', '_lock', '_slot', '_caches', '__weakref__')

    def __init__(self, key, size, header_len, category, storage, file=None, mutable=None, remote=None):
        if category not in CATEGORIES:
            raise ValueError(f'категория блока — одна из {CATEGORIES}, получено {category!r}')
        self._key = key
        self._size = size
        self._header_len = header_len
        self._category = category
        # Хранилище меняется (CompareExchange по тождеству объекта) у меняющих температуру и у вечно холодного,
        # рождённого из байт (один раз: тело → шапка после записи в своп); у остальных — неизменяемая ссылка.
        if mutable is None:
            mutable = category == CHANGING
        self._storage = Atomic(storage) if mutable else FixedStorage(storage)
        # Статистика — только у меняющих температуру (концепт 010): единственная запись на пути чтения.
        self._reads = Atomic(0) if category == CHANGING else None
        self._corrupted = False
        self._corruption_reason = None
        self._file = file
        self._remote = remote
        self._op = Atomic(None)
        self._lock = None
        self._slot = None
        self._caches = None

    # --- свойства наружу (для чанка, заход 7) ---

    @property
    def key(self):
        return self._key

    @property
    def size(self):
        return self._size

    @property
    def header_size(self):
        return self._header_len

    @property
    def category(self):
        return self._category

    @property
    def is_hot(self):
        return type(self._storage.get()) is FullBody

    @property
    def is_corrupted(self):
        return self._corrupted

    @property
    def corruption_reason(self):
        return self._corruption_reason

    @property
    def is_remote(self):
        """Тело у другого мира: читается окнами через удалённую подложку, пока не скопировано в свой своп."""
        return self._remote is not None

    @property
    def can_cool(self):
        return self._category != ALWAYS_HOT

    @property
    def can_warm(self):
        return self._category == CHANGING

    def __repr__(self):
        return (f'ByteBlock(key={self._key}, size={self._size}, category={self._category}, '
                f'{"hot" if self.is_hot else "cold"}{", corrupted" if self._corrupted else ""})')

    # --- мутации: только менеджер, только под write-замком блока ---

    def _write_lock(self):
        lock = self._lock
        if lock is None:
            lock = ReadWriteLock(f'block:{self._key}', level=LEVEL_BLOCK, floor_check=False)
            # Гонка двух создателей безобидна: оба замка живут микросекунды, а поле пишет тот, кто первый;
            # проигравший возьмёт чужой — оба видят одну ссылку после первой записи (атомарное присваивание).
            if self._lock is None:
                self._lock = lock
            lock = self._lock
        return lock.write_held(holders_alive_sanity(lock))

    def _mark_corrupted(self, reason):
        """Взвести флаг (зовёт `kernel_mark_block_corrupted_atomic`); повторно — без изменений. Снять — нельзя."""
        with self._write_lock():
            if self._corrupted:
                return False
            self._corrupted = True
            self._corruption_reason = reason
            return True

    def _set_file(self, backing, *, drop_remote=False):
        """Запись о файле; `drop_remote` — тело скопировано в свой своп, удалённая подложка больше не нужна (одной
        записью под замком блока: читатель видит либо подложку, либо файл — не «ничего»)."""
        with self._write_lock():
            self._file = backing
            if drop_remote:
                self._remote = None
            slot = self._slot
            if slot is not None:
                slot.file = backing

    def _reclassify_always_cold(self):
        """Единственная смена категории: ошибочный меняющий температуру → вечно холодный (арх 010 §4)."""
        with self._write_lock():
            if self._category == ALWAYS_COLD:
                return False
            self._category = ALWAYS_COLD
            slot = self._slot
            if slot is not None:
                slot.category = ALWAYS_COLD
            return True

    # --- диагностика ---

    def debug_snapshot(self):
        storage = self._storage.get()
        backing = self._file
        op = self._op.get()
        slot = self._slot
        return {
            'key': self._key, 'size': self._size, 'header_size': self._header_len, 'category': self._category,
            'storage': type(storage).__name__, 'body': storage.data if type(storage) is FullBody else None,
            'corrupted': self._corrupted, 'reason': self._corruption_reason,
            'operation': op.kind if op is not None else None,
            'reads': self._reads.get() if self._reads is not None else None,
            'remote': self._remote.name if self._remote is not None else None,
            'hashes': len(backing.hashes) if backing is not None and backing.hashes is not None else None,
            'file': ({'kind': backing.kind, 'path': backing.path, 'fingerprint': backing.fingerprint,
                      'hashes': len(backing.hashes) if backing.hashes is not None else None,
                      'talon': backing.talon is not None} if backing is not None else None),
            'slot': slot.debug_snapshot() if slot is not None else None,
        }


class Slot:
    """Учётная запись менеджера о блоке: слабая ссылка плюс статистика; пишет её один писатель — такт."""

    __slots__ = ('key', 'ref', 'size', 'header_len', 'category', 'file', 'reads', 'seen', 'presence', 'popcount',
                 'idle', 'born_tick', 'last_flip_tick', 'last_cool_tick', 'failed_until_tick', 'warn_tick',
                 'warn_count', 'dead')

    def __init__(self, block, tick, on_dead):
        self.key = block._key
        # Обратный вызов держит слот, слот — слабую ссылку: цикл слот ↔ ссылка без единой сильной ссылки на блок.
        self.ref = weakref.ref(block, functools.partial(on_dead, self))
        self.size = block._size
        self.header_len = block._header_len
        self.category = block._category
        self.file = block._file
        self.reads = block._reads              # тот же `Atomic`, что у блока: слот блок не удерживает
        self.seen = 0
        self.presence = 0
        self.popcount = 0
        self.idle = 0
        self.born_tick = tick
        self.last_flip_tick = tick
        self.last_cool_tick = None
        self.failed_until_tick = 0
        self.warn_tick = -1
        self.warn_count = 0
        self.dead = False

    def debug_snapshot(self):
        return {'key': self.key, 'size': self.size, 'category': self.category, 'seen': self.seen,
                'presence': self.presence, 'popcount': self.popcount, 'idle': self.idle, 'born_tick': self.born_tick,
                'last_flip_tick': self.last_flip_tick, 'last_cool_tick': self.last_cool_tick,
                'failed_until_tick': self.failed_until_tick,
                'file': self.file.path if self.file is not None else None, 'alive': self.ref() is not None}
