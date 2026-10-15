# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Низкий слой: кластер — ручки, блоки, аллокатор, пересборка (проект — `design_globals_manager.md` §2.2, §4).

Кластер не знает имён и 078: он хранит байты полезной нагрузки по ручкам. Ручка — индекс в таблице ручек;
СЛОВО РУЧКИ — смещение блока значения (0 — ручка свободна). Замена значения — copy-on-write внутри кластера:
новый блок целиком → публикация слова ручки (одна машинная запись) → освобождение старого блока. Читатель
под read-замком кластера видит слово ручки либо старым, либо новым — никогда смесь.

Порядок записей метаданных таков, что убийство писателя в любой точке оставляет кластер согласованным или с
утечкой (блок занят владельцем, чья ручка на него не указывает); утечки убирает `rebuild()` при восстановлении
после мёртвого писателя. Все методы — под замком кластера (read — `read`; остальное — write), кроме `format`
(кусок ещё никому не выдан).
"""
from kernel.acts.errors import ActRefusedValueError
from sync.shared_memory import as_memory

from .layout import (B_LENGTH, B_OWNER, B_SIZE, BLOCK_HEADER, CLUSTER_HEADER, CLUSTER_MAGIC, HANDLE, K_FLAGS,
                     K_GENERATION, K_HANDLES, K_HINT, K_INDEX, K_LIVE, K_MAGIC, K_SIZE, K_TAIL, K_USED, SPLIT_MIN,
                     U64, WORD, align8, data_start, handle_capacity)


class ClusterView:
    """Вид кластера поверх буфера сегмента (проекция процесса)."""

    __slots__ = ('_memory', 'index', 'generation', 'size', 'capacity', 'start')

    def __init__(self, memory, index, generation):
        self._memory = as_memory(memory)
        buf = self._memory.buf
        if U64.unpack_from(buf, K_MAGIC)[0] != CLUSTER_MAGIC:
            raise ActRefusedValueError(f'кластер №{index}: магии нет — сегмент не размечен или чужой')
        self.index = index
        self.generation = generation
        self.size = U64.unpack_from(buf, K_SIZE)[0]
        self.capacity = U64.unpack_from(buf, K_HANDLES)[0]
        self.start = data_start(self.capacity)

    @staticmethod
    def format(buf, index, generation, size, fat):
        """Разметить пустой кластер (до выдачи: никто его не видит)."""
        capacity = handle_capacity(size, fat)
        start = data_start(capacity)
        buf[:start] = bytes(start)
        for field, value in ((K_INDEX, index), (K_GENERATION, generation), (K_SIZE, size), (K_HANDLES, capacity),
                             (K_HINT, 0), (K_USED, 0), (K_LIVE, 0), (K_FLAGS, 0)):
            U64.pack_into(buf, field, value)
        WORD.pack_into(buf, K_TAIL, start)
        U64.pack_into(buf, K_MAGIC, CLUSTER_MAGIC)

    @staticmethod
    def overhead(fat, size):
        """Байт до области блоков: сколько «съедает» разметка кластера этого размера."""
        return data_start(handle_capacity(size, fat))

    @property
    def _buf(self):
        return self._memory.buf

    # --- поля ---

    def _get(self, field):
        return U64.unpack_from(self._buf, field)[0]

    def _set(self, field, value):
        U64.pack_into(self._buf, field, value)

    def _word(self, at):
        return WORD.unpack_from(self._buf, at)[0]

    def _publish(self, at, value):
        WORD.pack_into(self._buf, at, value)

    def _handle_at(self, handle):
        return CLUSTER_HEADER + handle * HANDLE

    def live_count(self):
        return self._get(K_LIVE)

    def used_bytes(self):
        return self._get(K_USED)

    def free_bytes(self):
        return self.size - self.start - self._get(K_USED)

    # --- чтение ---

    def read(self, handle):
        """Копия полезной нагрузки по ручке; свободная ручка — `None`."""
        if not 0 <= handle < self.capacity:
            return None
        at = self._word(self._handle_at(handle))
        if not at:
            return None
        length = U64.unpack_from(self._buf, at + B_LENGTH)[0]
        begin = at + BLOCK_HEADER
        return bytes(self._buf[begin:begin + length])

    def patch(self, handle, offset, data):
        """Вписать `data` в нагрузку живой ручки со смещения `offset` — только под write-замком переменной (номер
        поколения в записи имени, ТЗ 1.15ж, пакет 6.6): длина и место блока не меняются."""
        at = self._word(self._handle_at(handle))
        if not at:
            raise ActRefusedValueError(f'ручка {handle} кластера {self.index} свободна: вписывать некуда')
        length = U64.unpack_from(self._buf, at + B_LENGTH)[0]
        if offset < 0 or offset + len(data) > length:
            raise ActRefusedValueError(f'вписывание [{offset}, {offset + len(data)}) за нагрузкой длиной {length}')
        begin = at + BLOCK_HEADER + offset
        self._buf[begin:begin + len(data)] = data

    def handles(self):
        """Живые ручки кластера (для пересборки и проверок)."""
        return tuple(h for h in range(self.capacity) if self._word(self._handle_at(h)))

    # --- выделение ---

    def _write_payload(self, at, payload):
        begin = at + BLOCK_HEADER
        self._buf[begin:begin + len(payload)] = payload

    def _alloc(self, payload, owner):
        """Блок под `payload` с владельцем `owner` → смещение или `None`; порядок записей — см. шапку."""
        need = align8(BLOCK_HEADER + len(payload))
        buf = self._buf
        tail = self._word(K_TAIL)
        if tail + need <= self.size:
            U64.pack_into(buf, tail + B_SIZE, need)
            U64.pack_into(buf, tail + B_LENGTH, len(payload))
            U64.pack_into(buf, tail + B_OWNER, owner)
            self._write_payload(tail, payload)
            self._publish(K_TAIL, tail + need)              # за хвостом блока не было — теперь есть целиком
            return tail
        at = self.start
        while at < tail:
            size = U64.unpack_from(buf, at + B_SIZE)[0]
            if U64.unpack_from(buf, at + B_OWNER)[0] == 0:
                following = at + size
                while following < tail and U64.unpack_from(buf, following + B_OWNER)[0] == 0:
                    size += U64.unpack_from(buf, following + B_SIZE)[0]
                    U64.pack_into(buf, at + B_SIZE, size)       # слияние — одна запись размера
                    following = at + size
                if following >= tail:
                    self._publish(K_TAIL, at)                 # свободный хвост области — отдать хвосту
                    if at + need <= self.size:
                        return self._alloc(payload, owner)
                    return None
                if size >= need:
                    if size - need >= SPLIT_MIN:
                        rest = at + need
                        U64.pack_into(buf, rest + B_SIZE, size - need)
                        U64.pack_into(buf, rest + B_LENGTH, 0)
                        U64.pack_into(buf, rest + B_OWNER, 0)
                        U64.pack_into(buf, at + B_SIZE, need)
                    self._write_payload(at, payload)
                    U64.pack_into(buf, at + B_LENGTH, len(payload))
                    U64.pack_into(buf, at + B_OWNER, owner)      # владелец — последним
                    return at
            at += size
        return None

    def _block_size(self, at):
        return U64.unpack_from(self._buf, at + B_SIZE)[0]

    def _free_handle(self):
        hint = self._get(K_HINT)
        for offset in range(self.capacity):
            handle = (hint + offset) % self.capacity
            if not self._word(self._handle_at(handle)):
                return handle
        return None

    def fits(self, length):
        """Грубо: хватит ли места и ручки под нагрузку `length` (точно — только попыткой `put`)."""
        return align8(BLOCK_HEADER + length) <= self.free_bytes()

    def put(self, payload):
        """Новая ручка с нагрузкой → ручка или `None` (нет места или ручки)."""
        handle = self._free_handle()
        if handle is None:
            return None
        at = self._alloc(payload, handle + 1)
        if at is None:
            return None
        self._publish(self._handle_at(handle), at)
        self._set(K_HINT, (handle + 1) % self.capacity)
        self._set(K_LIVE, self._get(K_LIVE) + 1)
        self._set(K_USED, self._get(K_USED) + self._block_size(at))
        return handle

    def replace(self, handle, payload):
        """Copy-on-write: новый блок → публикация ручки → освобождение старого. `False` — места нет."""
        old = self._word(self._handle_at(handle))
        at = self._alloc(payload, handle + 1)
        if at is None:
            return False
        self._publish(self._handle_at(handle), at)
        if old:
            U64.pack_into(self._buf, old + B_OWNER, 0)
            self._set(K_USED, self._get(K_USED) - self._block_size(old))
        self._set(K_USED, self._get(K_USED) + self._block_size(at))
        return True

    def free(self, handle):
        """Освободить ручку и её блок."""
        at = self._word(self._handle_at(handle))
        if not at:
            return
        self._publish(self._handle_at(handle), 0)
        U64.pack_into(self._buf, at + B_OWNER, 0)
        self._set(K_USED, self._get(K_USED) - self._block_size(at))
        self._set(K_LIVE, max(0, self._get(K_LIVE) - 1))
        self._set(K_HINT, handle)

    def rebuild(self):
        """Пересчитать кластер по ручкам: блок живой ⇔ его ручка указывает на него; иначе — свободен.

        Вызывается писателем после восстановления замка от мёртвого писателя. Возвращает число освобождённых
        утечек. Битый размер блока (зомби-запись поверх заголовка) обрезает область на этом месте: ручки, что
        указывают дальше, освобождаются — их значения недостоверны.
        """
        buf = self._buf
        tail = self._word(K_TAIL)
        live_blocks = {}
        freed = 0
        at = self.start
        end_live = self.start
        while at < tail:
            size = U64.unpack_from(buf, at + B_SIZE)[0]
            if size < BLOCK_HEADER or size % 8 or at + size > tail:
                tail = at
                break
            owner = U64.unpack_from(buf, at + B_OWNER)[0]
            if owner and owner - 1 < self.capacity and self._word(self._handle_at(owner - 1)) == at:
                live_blocks[at] = size
                end_live = at + size
            elif owner:
                U64.pack_into(buf, at + B_OWNER, 0)
                freed += 1
            at += size
        live = 0
        for handle in range(self.capacity):
            word = self._word(self._handle_at(handle))
            if not word:
                continue
            if word in live_blocks:
                live += 1
            else:
                self._publish(self._handle_at(handle), 0)
                freed += 1
        self._publish(K_TAIL, end_live)
        self._set(K_USED, sum(live_blocks.values()))
        self._set(K_LIVE, live)
        self._set(K_HINT, 0)
        return freed
