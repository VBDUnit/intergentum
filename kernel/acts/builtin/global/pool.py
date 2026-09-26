# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Пул кусков хранилища: кто выделяет сегменты, выдача, возврат, политика 2/4 (проект — §2.2).

Канон: сегменты выделяет ТОЛЬКО корень (иначе смерть ребёнка уносит чужие переменные). Кусок = кластер = свой
сегмент разделяемой памяти с поколением в имени. Таблица кластеров — в управляющем сегменте; её переходы — под
замком пула (байт 0 файла замков; иерархия: каталог → кластеры → пул). Ребёнок, которому не хватило места,
пишет заявку в почтовый ящик управляющего сегмента (счётчик заявок на пополнение / слот заявки на толстый кластер)
и ждёт по Правилу 3 с `sanity` «корень жив»; фон корня (`maintain`) исполняет заявки и держит свободных 2..4.

Кеши процесса («номер → проекция», «номер → замок») — обычные словари с `setdefault`: в CPython (и с GIL, и без)
это атомарные операции, а замок коллекции здесь нельзя — эти кеши трогаются под замками хранилища, которые
стоят в иерархии листьями (под ними — только память).
"""
import os

from sync.base import SpinWait
from sync.interprocess import pid_alive
from sync.shared_memory import SharedReadWriteLock, SharedSegment

from .cluster import ClusterView
from .layout import (ABSENT, ACTIVE, CREATING, F_CLUSTER, F_PID, F_SIZE, F_STATUS, FAT_CREATING, FAT_READY,
                     FAT_REFUSED, FLAG_EXHAUSTED, H_FLAGS, H_REFILL_SERVED,
                     FAT_REQUESTED, FAT_SLOT, FAT_SLOTS, FREE, H_GENERATION, H_MAX_FREE, H_MIN_FREE,
                     H_REFILL_REQUESTS, H_ROOT_HEARTBEAT, H_ROOT_PID, RETIRING, STATE_NAMES, T_FLAG_FAT, T_FLAGS,
                     T_FREE, T_GENERATION, T_LIVE, T_SIZE, T_STATE, F64, I64, U64, align8)


class ClusterPool:
    """Таблица кластеров, проекции процесса, замки кластеров, выдача и возврат кусков, обслуживание корнем."""

    def __init__(self, store):
        self._store = store
        self._layout = store.layout
        #: номер → (поколение, сегмент, вид). Корень держит свои сегменты владельцем (удалять — ему).
        self._views = {}
        #: номер → RW-замок кластера (объект процесса над блоком держателей в управляющем сегменте).
        self._locks = {}
        #: Корень: номер → сегмент-владелец (созданные им куски).
        self._owned = {}

    @property
    def _buf(self):
        return self._store.control.buf            # свой memoryview на поток (см. `SharedSegment.buf`)

    # --- таблица ---

    def _entry_at(self, index):
        return self._layout.table_entry(index)

    def entry(self, index):
        """`(состояние, флаги, размер, поколение, свободно, живых)` — чтение без замка (диагностика, подбор)."""
        at = self._entry_at(index)
        return tuple(U64.unpack_from(self._buf, at + field)[0]
                     for field in (T_STATE, T_FLAGS, T_SIZE, T_GENERATION, T_FREE, T_LIVE))

    def _set_entry(self, index, **fields):
        at = self._entry_at(index)
        names = {'state': T_STATE, 'flags': T_FLAGS, 'size': T_SIZE, 'generation': T_GENERATION, 'free': T_FREE,
                 'live': T_LIVE}
        for name, value in fields.items():
            U64.pack_into(self._buf, at + names[name], value)

    def note_usage(self, view):
        """После записи в кластер (под его write-замком): оценка свободного места и живых — для подбора."""
        self._set_entry(view.index, free=view.free_bytes(), live=view.live_count())

    def count(self, state, fat=None):
        total = 0
        for index in range(self._layout.max_clusters):
            entry = self.entry(index)
            if entry[0] == state and (fat is None or bool(entry[1] & T_FLAG_FAT) == fat):
                total += 1
        return total

    # --- проекции и замки процесса ---

    def segment_name(self, index, generation):
        return f'{self._store.name}k{index:x}g{generation:x}'

    def view(self, index):
        """Вид кластера `index` текущего поколения; устаревшая проекция закрывается, новая подключается."""
        _state, _flags, _size, generation, _free, _live = self.entry(index)
        cached = self._views.get(index)
        if cached is not None and cached[0] == generation:
            return cached[2]
        if cached is not None:
            self._drop_view(index, cached)
        owned = self._owned.get(index)
        if owned is not None and owned[0] == generation:
            segment = owned[1]
        else:
            segment = SharedSegment.attach(self.segment_name(index, generation))
        view = ClusterView(segment, index, generation)
        record = self._views.setdefault(index, (generation, segment, view))
        return record[2]

    def _drop_view(self, index, record):
        if self._views.get(index) is record:
            self._views.pop(index, None)
        _generation, segment, _view = record
        if not segment.is_owner:
            segment.close()

    def lock(self, index):
        lock = self._locks.get(index)
        if lock is None:
            lock = self._locks.setdefault(index, self._store.make_cluster_lock(index))
        return lock

    # --- выдача ---

    def candidates(self, need):
        """Кластеры «в работе» (не толстые) с оценкой свободного ≥ `need` — по возрастанию номера."""
        out = []
        for index in range(self._layout.max_clusters):
            state, flags, _size, _generation, free, _live = self.entry(index)
            if state == ACTIVE and not flags & T_FLAG_FAT and free >= need:
                out.append(index)
        return out

    def claim_free(self):
        """Выдать свободный обычный кусок в работу (под замком пула) → номер или `None`."""
        with self._store.pool_mutex.held(self._store.sanity):
            for index in range(self._layout.max_clusters):
                state, flags, size, generation, _free, _live = self.entry(index)
                if state == FREE and not flags & T_FLAG_FAT:
                    self._activate(index, generation, size, fat=False)
                    return index
        return None

    def _activate(self, index, generation, size, fat):
        """Под замком пула: разметить кусок заново (после прежней жизни в нём мусор) и выдать в работу."""
        view = self.view(index)
        ClusterView.format(self._views[index][1].buf, index, generation, size, fat)
        self._set_entry(index, state=ACTIVE, free=view.free_bytes(), live=0)

    def claim_fat(self, need):
        """Выдать готовый толстый кусок по своей заявке (под замком пула) → номер или `None`."""
        me = os.getpid()
        with self._store.pool_mutex.held(self._store.sanity):
            for slot in range(FAT_SLOTS):
                at = self._layout.fat_at + slot * FAT_SLOT
                pid, size, status, index = (I64.unpack_from(self._buf, at + F_PID)[0],
                                            U64.unpack_from(self._buf, at + F_SIZE)[0],
                                            U64.unpack_from(self._buf, at + F_STATUS)[0],
                                            U64.unpack_from(self._buf, at + F_CLUSTER)[0])
                if pid == me and status == FAT_READY and size >= need:
                    state, flags, csize, generation, _free, _live = self.entry(index)
                    if state != FREE or not flags & T_FLAG_FAT:
                        continue
                    self._activate(index, generation, csize, fat=True)
                    self._clear_fat_slot(at)
                    return index
        return None

    def _clear_fat_slot(self, at):
        for field in (F_SIZE, F_STATUS, F_CLUSTER):
            U64.pack_into(self._buf, at + field, 0)
        I64.pack_into(self._buf, at + F_PID, 0)

    def fat_size(self, need):
        """Размер толстого куска под нагрузку `need`: разметка + блок, округлено до 64 КиБ."""
        overhead = ClusterView.overhead(True, need)
        return align8(overhead + need + 64 * 1024 - 1) // (64 * 1024) * (64 * 1024)

    def release(self, index):
        """Опустевший кластер (под его write-замком и write-замком каталога): обычный — в пул, толстый — на снос."""
        with self._store.pool_mutex.held(self._store.sanity):
            _state, flags, _size, _generation, _free, _live = self.entry(index)
            self._set_entry(index, state=RETIRING if flags & T_FLAG_FAT else FREE, live=0)

    # --- заявки корню ---

    def ensure_room(self, need, fat, strict=False):
        """Без замков каталога и кластеров: место есть или будет (заявка корню + ожидание по Правилу 3).

        `strict` — прошлая попытка положить не удалась, хотя оценки свободного места обещали: оценкам не верить,
        ждать свободный кусок (фрагментация или кончились ручки)."""
        if fat:
            if self._fat_ready(need):
                return
            self._request_fat(need)
            self._wait(lambda: self._fat_ready(need), refused=lambda: self._fat_refused(need))
            return
        if self.count(FREE, fat=False) or (not strict and self.candidates(need)):
            return
        with self._store.pool_mutex.held(self._store.sanity):
            ticket = U64.unpack_from(self._buf, H_REFILL_REQUESTS)[0] + 1
            U64.pack_into(self._buf, H_REFILL_REQUESTS, ticket)
        # Отказу верим только от прохода корня, начатого ПОСЛЕ нашей заявки: флаг прошлого прохода мог устареть.
        self._wait(lambda: self.count(FREE, fat=False) > 0,
                   refused=lambda: self._exhausted() and U64.unpack_from(self._buf, H_REFILL_SERVED)[0] >= ticket)

    def _exhausted(self):
        return bool(U64.unpack_from(self._buf, H_FLAGS)[0] & FLAG_EXHAUSTED)

    def _set_exhausted(self, value):
        """Под замком пула: флаг «корень не может выдать кусок — номера кончились»."""
        flags = U64.unpack_from(self._buf, H_FLAGS)[0]
        U64.pack_into(self._buf, H_FLAGS, (flags | FLAG_EXHAUSTED) if value else (flags & ~FLAG_EXHAUSTED))

    def _fat_refused(self, need):
        me = os.getpid()
        for slot in range(FAT_SLOTS):
            at = self._layout.fat_at + slot * FAT_SLOT
            if (I64.unpack_from(self._buf, at + F_PID)[0] == me
                    and U64.unpack_from(self._buf, at + F_STATUS)[0] == FAT_REFUSED):
                with self._store.pool_mutex.held(self._store.sanity):
                    self._clear_fat_slot(at)
                return True
        return False

    def _fat_ready(self, need):
        me = os.getpid()
        for slot in range(FAT_SLOTS):
            at = self._layout.fat_at + slot * FAT_SLOT
            if (I64.unpack_from(self._buf, at + F_PID)[0] == me and U64.unpack_from(self._buf, at + F_STATUS)[0]
                    == FAT_READY and U64.unpack_from(self._buf, at + F_SIZE)[0] >= need):
                return True
        return False

    def _request_fat(self, need):
        me = os.getpid()
        with self._store.pool_mutex.held(self._store.sanity):
            for slot in range(FAT_SLOTS):
                at = self._layout.fat_at + slot * FAT_SLOT
                pid = I64.unpack_from(self._buf, at + F_PID)[0]
                if pid and pid != me and not pid_alive(pid):
                    self._abandon_fat(at)                       # заявка мертвеца: кусок — на снос, слот свободен
                    pid = 0
                if pid == 0 or (pid == me and U64.unpack_from(self._buf, at + F_STATUS)[0] == FAT_REQUESTED):
                    I64.pack_into(self._buf, at + F_PID, me)
                    U64.pack_into(self._buf, at + F_SIZE, need)
                    U64.pack_into(self._buf, at + F_CLUSTER, 0)
                    U64.pack_into(self._buf, at + F_STATUS, FAT_REQUESTED)
                    break
            else:
                from kernel.globals.errors import GlobalStoreFullError
                raise GlobalStoreFullError(f'хранилище «{self._store.name}»: все {FAT_SLOTS} слотов заявок на толстые '
                                           f'кластеры заняты живыми процессами')

    def _abandon_fat(self, at):
        if U64.unpack_from(self._buf, at + F_STATUS)[0] == FAT_READY:
            index = U64.unpack_from(self._buf, at + F_CLUSTER)[0]
            self._set_entry(index, state=RETIRING)
        self._clear_fat_slot(at)

    def _wait(self, ready, refused):
        """Ожидание корня: лестница `SpinWait`; выход — готово, отказ корня (`GlobalStoreFullError`) или `sanity`
        хранилища «нет» (корень мёртв, хранилище закрывается). Вечного ожидания нет: корень, которому некуда
        расти, отвечает отказом, а не молчанием."""
        from kernel.globals.errors import GlobalStoreFullError, GlobalStoreStateError
        if self._store.is_root:
            self._store.maintain()
            if ready():
                return
            if refused():
                raise GlobalStoreFullError(self._full_text())
        spin = SpinWait()
        while not ready():
            if refused():
                raise GlobalStoreFullError(self._full_text())
            if not self._store.sanity():
                raise GlobalStoreStateError(f'хранилище «{self._store.name}»: корень (pid '
                                            f'{I64.unpack_from(self._buf, H_ROOT_PID)[0]}) не выдал кусок и мёртв '
                                            f'или хранилище закрывается')
            spin.spin_once()

    def _full_text(self):
        return (f'хранилище глобальных переменных «{self._store.name}» заполнено: все {self._layout.max_clusters} '
                f'номеров кластеров по {self._store.cluster_bytes} байт заняты — поднимите настройку предела '
                f'кластеров или удалите ненужные переменные')

    # --- обслуживание: только корень ---

    def maintain(self, heartbeat):
        """Пул 2/4, заявки на толстые, снос опустевших; вернуть `(создано, снесено)`. Только корень."""
        created = removed = 0
        F64.pack_into(self._buf, H_ROOT_HEARTBEAT, heartbeat)
        with self._store.pool_mutex.held(self._store.sanity):
            serving = U64.unpack_from(self._buf, H_REFILL_REQUESTS)[0]
        min_free = U64.unpack_from(self._buf, H_MIN_FREE)[0]
        max_free = U64.unpack_from(self._buf, H_MAX_FREE)[0]
        # Толстые по заявкам.
        for slot in range(FAT_SLOTS):
            at = self._layout.fat_at + slot * FAT_SLOT
            with self._store.pool_mutex.held(self._store.sanity):
                pid = I64.unpack_from(self._buf, at + F_PID)[0]
                status = U64.unpack_from(self._buf, at + F_STATUS)[0]
                if pid and not pid_alive(pid):
                    self._abandon_fat(at)
                    continue
                if status != FAT_REQUESTED:
                    continue
                size = self.fat_size(U64.unpack_from(self._buf, at + F_SIZE)[0])
                index, generation = self._reserve_slot(size, fat=True)
                if index is None:
                    U64.pack_into(self._buf, at + F_STATUS, FAT_REFUSED)      # номеров нет — отказ, не молчание
                    continue
                # Заявка — «создаётся»: параллельное обслуживание (фон корня и ожидание в потоке корня) её не повторит.
                U64.pack_into(self._buf, at + F_STATUS, FAT_CREATING)
            self._create(index, generation, size, fat=True)
            with self._store.pool_mutex.held(self._store.sanity):
                still = (I64.unpack_from(self._buf, at + F_PID)[0] == pid
                         and U64.unpack_from(self._buf, at + F_STATUS)[0] == FAT_CREATING)
                if still:
                    self._set_entry(index, state=FREE)
                    U64.pack_into(self._buf, at + F_CLUSTER, index)
                    U64.pack_into(self._buf, at + F_STATUS, FAT_READY)
                else:
                    self._set_entry(index, state=RETIRING)      # заявитель умер, слот ушёл — кусок на снос
            created += 1
        # Снос помеченных и лишних свободных.
        with self._store.pool_mutex.held(self._store.sanity):
            doomed = []
            free_standard = []
            for index in range(self._layout.max_clusters):
                state, flags, _size, _generation, _free, _live = self.entry(index)
                if state == RETIRING:
                    doomed.append(index)
                elif state == FREE and not flags & T_FLAG_FAT:
                    free_standard.append(index)
            surplus = free_standard[max_free:]
            doomed += surplus
            for index in doomed:
                self._set_entry(index, state=ABSENT, free=0, live=0)
            shortage = max(0, min_free - (len(free_standard) - len(surplus)))
            reserved = []
            for _ in range(shortage):
                index, generation = self._reserve_slot(self._store.cluster_bytes, fat=False)
                if index is None:
                    break
                reserved.append((index, generation))
            # Исчерпан, если свободных обычных не будет вовсе: ни оставшихся, ни создаваемых сейчас.
            self._set_exhausted(len(free_standard) - len(surplus) + len(reserved) == 0)
            U64.pack_into(self._buf, H_REFILL_SERVED, serving)
        for index in doomed:
            self._destroy(index)
            removed += 1
        for index, generation in reserved:
            self._create(index, generation, self._store.cluster_bytes, fat=False)
            with self._store.pool_mutex.held(self._store.sanity):
                self._set_entry(index, state=FREE)
            created += 1
        return created, removed

    def _reserve_slot(self, size, fat):
        """Под замком пула: свободный номер → «создаётся» с новым поколением; нет номеров — `(None, None)`."""
        for index in range(self._layout.max_clusters):
            if self.entry(index)[0] == ABSENT:
                generation = U64.unpack_from(self._buf, H_GENERATION)[0] + 1
                U64.pack_into(self._buf, H_GENERATION, generation)
                self._set_entry(index, state=CREATING, flags=T_FLAG_FAT if fat else 0, size=size,
                                generation=generation, free=0, live=0)
                return index, generation
        return None, None

    def _create(self, index, generation, size, fat):
        segment = SharedSegment.create(self.segment_name(index, generation), size)
        ClusterView.format(segment.buf, index, generation, size, fat)
        previous = self._owned.pop(index, None)
        if previous is not None:
            self._close_owned(index, previous[1])
        self._owned[index] = (generation, segment)

    def _destroy(self, index):
        record = self._views.pop(index, None)
        owned = self._owned.pop(index, None)
        if owned is not None:
            self._close_owned(index, owned[1])
        elif record is not None and not record[1].is_owner:
            record[1].close()

    def _close_owned(self, index, segment):
        cached = self._views.get(index)
        if cached is not None and cached[1] is segment:
            self._views.pop(index, None)
        segment.close()
        segment.unlink()

    # --- жизнь ---

    def describe(self):
        """Снимок таблицы для `debug_snapshot`: номер → поля (только присутствующие куски)."""
        out = {}
        for index in range(self._layout.max_clusters):
            state, flags, size, generation, free, live = self.entry(index)
            if state != ABSENT:
                out[index] = {'state': STATE_NAMES[state], 'fat': bool(flags & T_FLAG_FAT), 'size': size,
                              'generation': generation, 'free': free, 'live': live}
        return out

    def close(self):
        """Отключить все проекции процесса; корень — удалить свои сегменты."""
        for index, record in tuple(self._views.items()):
            if not record[1].is_owner:
                record[1].close()
        self._views.clear()
        for _generation, segment in tuple(self._owned.values()):
            segment.close()
            segment.unlink()
        self._owned.clear()
        self._locks.clear()
