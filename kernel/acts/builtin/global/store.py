# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Высокий слой: одно хранилище глобальных переменных (обычное или ядерное) — проект `design_globals_manager.md`.

Хранилище = управляющий сегмент (шапка, заявки, блоки держателей замков, таблица кластеров, каталог) + куски-
кластеры + файл байтовых замков. Операции над переменными — синхронные, из тел актов `global.var.*`.

Порядок замков (иерархия, дедлок невозможен по построению): каталог → кластеры по возрастанию номера → пул.
Все захваты кластеров — под замком каталога (R или W), поэтому под write-замком каталога кластерные замки ни у кого
больше не взяты. Разбор и укладка 078 — вне замков (кроме Interlocked: сравнение требует прежнего значения под
write-замком кластера). Полезная нагрузка блока: `[длина имени u16][имя UTF-8][блок 078]` — свёртка и конечная
магия 078 ловят порванное значение при чтении (диагностика, не тихая порча).

Мёртвый писатель: захват получает `DeadHolderError` (слот стёрт, замок свободен) → кластер помечается «пересобрать»
(каталог — «пересчитать») → захват повторяется → следующий писатель пересобирает кластер по ручкам; происшествие —
в журнал крючков (менеджер превратит его в оповещение).
"""
from kernel.acts.errors import ActRefusedRuntimeError, ActRefusedTypeError, ActRefusedValueError
import contextlib
import os
import sys
import tempfile

from sync.errors import DeadHolderError
from sync.locks import Lock
from sync.base import holders_alive_sanity
from sync.world import World
from sync.shared_memory import FileRangeMutex, LockFile, SharedReadWriteLock, SharedRWLockLayout, SharedSegment

from .catalog import Catalog, name_hash, pack_place, unpack_place
from .cluster import ClusterView
from .layout import (BLOCK_HEADER, CATALOG_MUTEX_INDEX, GENERATION_MUTEX_INDEX, H_MIRROR_GENERATION, WORD, CLUSTER_MAGIC, CLUSTER_MUTEX_BASE, CONTROL_MAGIC, F64,
                     FLAG_CLOSING, H_CATALOG_CAPACITY, H_CLUSTER_BYTES, H_FLAGS, H_LONG_HOLD, H_KIND,
                     H_LOCK_PATH_LENGTH, H_MAGIC, H_MAX_CLUSTERS, H_MAX_FREE, H_MIN_FREE, H_READER_SLOTS,
                     H_ROOT_HEARTBEAT, H_ROOT_PID, H_ROOT_TOKEN, HEADER_BYTES, PATH_AREA,
                     H_VERSION, H_WRITER_SLOTS, I64, LAYOUT_VERSION, POOL_MUTEX_INDEX, T_FLAG_FAT, U64,
                     ControlLayout, align8)
from .pool import ClusterPool

KIND_ORDINARY = 'ordinary'
KIND_KERNEL = 'kernel'
_KIND_CODE = {KIND_ORDINARY: 0, KIND_KERNEL: 1}
_KIND_LETTER = {KIND_ORDINARY: 'g', KIND_KERNEL: 'k'}
#: Флаг управляющего сегмента: счётчики каталога пересчитать (мёртвый писатель каталога).
_FLAG_CATALOG_RECOUNT = 2
#: Флаг записи таблицы кластера: кластер пересобрать (мёртвый писатель кластера).
_T_FLAG_REBUILD = 2

#: Уровни иерархии замков хранилища — ЛИСТЬЯ (самые высокие): под ними только память и кеши процесса; брать их
#: можно из-под любого замка системы, из-под них — ничего (код под замком кластера не зовёт домен `KernelLock`,
#: арх 040 §5.1). Каталог внешний к кластерам, кластеры — к пулу; служебные замки состояния — самые внутренние.
LEVEL_CATALOG = 100_000
LEVEL_CLUSTER = 100_001
LEVEL_POOL = 100_002
LEVEL_STATE = 100_003
#: Полоса уровней ядерного хранилища — выше обычного: согласованная пачка из обоих хранилищ берёт обычное первым.
LEVEL_BAND = {KIND_ORDINARY: 0, KIND_KERNEL: 10}
#: Замок поколения зеркала — лист над листьями обеих полос: его берут, держа замок изменяемой переменной (кластер или
#: каталог любого из двух хранилищ), на время чтения-прибавления-записи одного слова.
LEVEL_GENERATION = 100_020
#: Ворота процесса — внешние ко всем замкам хранилищ (пачка из двух хранилищ берёт ворота обоих ДО их замков).
LEVEL_GATE = {KIND_ORDINARY: 99_990, KIND_KERNEL: 99_991}


def _lock_path(name):
    return os.path.join(tempfile.gettempdir(), f'{name}.locks')


#: Запись имени (раскладка 5; ТЗ 1.15ж, пакет 6.6, решение к отчёту — вопрос 3): длина имени (2 байта), имя UTF-8,
#: поколение зеркала изменения (8 байт), длина автора (2 байта), автор, блоб 078 значения. Автор — идентичность
#: хранилища-источника в байтах 078 для значения, пришедшего волной или слепком; пусто — своя запись этого хранилища.
#: Поколение своей записи вписывается под замком переменной в момент, когда оно присвоено (до того — 0: изменение
#: волной не едет или процесс умер между записью и вписыванием — «старее всего»).
_NAME_LENGTH = 2
_ORIGIN_LENGTH = 2


def encode_payload(folded, blob, generation=0, origin=b''):
    raw = folded.encode('utf-8')
    return (len(raw).to_bytes(_NAME_LENGTH, 'little') + raw + U64.pack(generation)
            + len(origin).to_bytes(_ORIGIN_LENGTH, 'little') + origin + blob)


def decode_attributed(payload):
    """`(имя, поколение, автор, блоб)` записи имени."""
    length = int.from_bytes(payload[:_NAME_LENGTH], 'little')
    at = _NAME_LENGTH + length
    name = payload[_NAME_LENGTH:at].decode('utf-8')
    generation = U64.unpack_from(payload, at)[0]
    at += U64.size
    origin_length = int.from_bytes(payload[at:at + _ORIGIN_LENGTH], 'little')
    at += _ORIGIN_LENGTH
    return name, generation, payload[at:at + origin_length], payload[at + origin_length:]


def decode_payload(payload):
    name, _generation, _origin, blob = decode_attributed(payload)
    return name, blob


def generation_offset(folded):
    """Смещение поколения в записи имени `folded`."""
    return _NAME_LENGTH + len(folded.encode('utf-8'))


class MirrorGeneration:
    """Поколение зеркала пары хранилищ (ТЗ 1.15ж, пакет 6.6): слово в шапке обычного хранилища и межпроцессный
    замок на него. Писателей много (процессы одной машины), поэтому счётчик — в сегменте, не в процессе.

    `advance` зовут ВНУТРИ критической секции изменения — пока держится замок изменяемой переменной (кластер на месте,
    каталог при переезде и удалении): два изменения одного имени получают поколения в порядке самих изменений, а
    согласованный слепок (замки на чтение всех кластеров и каталога) видит слово, которое не растёт под ним."""

    __slots__ = ('_buf', '_mutex')

    def __init__(self, control, lock_file, name):
        self._buf = control.buf
        self._mutex = FileRangeMutex(lock_file, GENERATION_MUTEX_INDEX, name=f'{name}.generation',
                                     level=LEVEL_GENERATION)

    def advance(self, sanity):
        """+1 под замком поколения; вернуть новое значение."""
        with self._mutex.held(sanity):
            value = WORD.unpack_from(self._buf, H_MIRROR_GENERATION)[0] + 1
            WORD.pack_into(self._buf, H_MIRROR_GENERATION, value)
        return value

    def current(self):
        """Текущее значение — одно выровненное слово (запись целиком, см. шапку раскладки)."""
        return WORD.unpack_from(self._buf, H_MIRROR_GENERATION)[0]


class _Commit:
    """Отметка одной мутации: растить ли поколение зеркала и что получилось — по вызову, не полем хранилища (ворота
    процесса отпускаются посреди переезда, пока ребёнок ждёт кусок, и соседний поток успел бы переписать поле)."""

    __slots__ = ('_store', '_advance', 'generation')

    def __init__(self, store, advance):
        self._store = store
        self._advance = advance
        self.generation = None

    def done(self, view=None, handle=None, folded=None):
        """Изменение легло в память — под замком изменяемой переменной. `view`/`handle` — где лежит записанная
        запись имени `folded` (у удаления — нет): присвоенное поколение вписывается в неё под тем же замком, так что
        поколение в записи и поколение волны — одно число."""
        if self._advance:
            store = self._store
            self.generation = store.generation.advance(store.sanity)
            if view is not None:
                view.patch(handle, generation_offset(folded), U64.pack(self.generation))


class GlobalStore:
    """Одно хранилище: каталог + пул + замки; операции над переменными по casefold-имени и байтам 078."""

    def __init__(self, name, kind, control, lock_file, params, is_root, world):
        if not isinstance(world, World):
            raise ActRefusedTypeError(f'world — World (поставщик сведений о мире), получено {type(world).__name__}')
        self.name = name
        self.kind = kind
        self.control = control
        self.lock_file = lock_file
        self.is_root = is_root
        self.cluster_bytes = params['cluster_bytes']
        self._long_hold = params['long_hold']
        #: Мир (pid, монотонные часы heartbeat, живость процессов) — один на хранилище и все его замки.
        self.world = world
        self._band = LEVEL_BAND[kind]
        self.lock_layout = SharedRWLockLayout(readers=params['reader_slots'], writers=params['writer_slots'])
        self.layout = ControlLayout(params['max_clusters'], params['catalog_capacity'], self.lock_layout.size)
        self.pool_mutex = FileRangeMutex(lock_file, POOL_MUTEX_INDEX, name=f'{name}.pool',
                                         level=LEVEL_POOL + self._band)
        self.catalog_lock = SharedReadWriteLock(
            control, self.layout.lock_block(0),
            FileRangeMutex(lock_file, CATALOG_MUTEX_INDEX, name=f'{name}.catalog.state',
                           level=LEVEL_STATE + self._band),
            layout=self.lock_layout, world=world, name=f'{name}.catalog', long_hold=self._long_hold,
            on_long_hold=self._on_long_hold,
            level=LEVEL_CATALOG + self._band)
        self.catalog = Catalog(control, self.layout)
        self.pool = ClusterPool(self)
        #: Ворота процесса: одна операция хранилища в процессе за раз. Замер (записка §7): без ворот восемь потоков
        #: одного процесса, толкаясь за служебные замки состояния, дают конвой GIL — 1,4 мс на операцию против
        #: 0,19 мс в одиночку; с воротами — 0,33 мс. Между процессами ворот нет: там синхронизация — замки в памяти.
        self._gate = Lock(f'{name}.gate', level=LEVEL_GATE[kind], floor_check=False)
        self._gate_holders_alive = holders_alive_sanity(self._gate)
        self.hooks = None
        #: Поколение зеркала пары: своё у обычного хранилища, ядерное получает ссылку на него (`share_generation`).
        self.generation = MirrorGeneration(control, lock_file, name) if kind == KIND_ORDINARY else None
        self._closed = False

    def share_generation(self, owner):
        """Ядерное хранилище считает поколение счётчиком обычного: волна несёт идентичность пары."""
        self.generation = owner.generation

    # --- рождение и подключение ---

    @classmethod
    def create(cls, base, kind, params, world):
        """Корень: создать управляющий сегмент и файл замков, разметить шапку, наполнить пул."""
        if sys.byteorder != 'little':
            raise ActRefusedRuntimeError('хранилище глобальных переменных рассчитано на little-endian машину')
        name = base + _KIND_LETTER[kind]
        lock_path = _lock_path(name)
        encoded_path = lock_path.encode('utf-8')
        if len(encoded_path) > PATH_AREA:
            raise ActRefusedRuntimeError(f'путь файла замков длиннее {PATH_AREA} байт: {lock_path}')
        lock_file = LockFile.open(lock_path, create=True)
        lock_layout = SharedRWLockLayout(readers=params['reader_slots'], writers=params['writer_slots'])
        layout = ControlLayout(params['max_clusters'], params['catalog_capacity'], lock_layout.size)
        control = SharedSegment.create(name + 'c', layout.size)
        buf = control.buf
        for field, value in ((H_VERSION, LAYOUT_VERSION), (H_KIND, _KIND_CODE[kind]),
                             (H_CLUSTER_BYTES, params['cluster_bytes']), (H_MAX_CLUSTERS, params['max_clusters']),
                             (H_CATALOG_CAPACITY, params['catalog_capacity']),
                             (H_READER_SLOTS, params['reader_slots']), (H_WRITER_SLOTS, params['writer_slots']),
                             (H_MIN_FREE, params['min_free']), (H_MAX_FREE, params['max_free'])):
            U64.pack_into(buf, field, value)
        me = world.current()
        I64.pack_into(buf, H_ROOT_PID, me.pid)
        U64.pack_into(buf, H_ROOT_TOKEN, me.start_token)
        buf[HEADER_BYTES:HEADER_BYTES + len(encoded_path)] = encoded_path      # ребёнок берёт путь отсюда, не из TMPDIR
        U64.pack_into(buf, H_LOCK_PATH_LENGTH, len(encoded_path))
        F64.pack_into(buf, H_LONG_HOLD, params['long_hold'])
        F64.pack_into(buf, H_ROOT_HEARTBEAT, world.monotonic())
        U64.pack_into(buf, H_MAGIC, CONTROL_MAGIC)                     # магия — последней: разметка готова
        store = cls(name, kind, control, lock_file, params, True, world)
        store.maintain()
        return store

    @classmethod
    def attach(cls, base, kind, world):
        """Ребёнок: подключиться к хранилищу корня по имени; раскладка — из шапки."""
        name = base + _KIND_LETTER[kind]
        control = SharedSegment.attach(name + 'c')
        buf = control.buf
        from kernel.globals.errors import GlobalStoreStateError
        if U64.unpack_from(buf, H_MAGIC)[0] != CONTROL_MAGIC:
            control.close()
            raise GlobalStoreStateError(f'сегмент «{name}c» не размечен как хранилище глобальных переменных')
        version = U64.unpack_from(buf, H_VERSION)[0]
        if version != LAYOUT_VERSION or U64.unpack_from(buf, H_KIND)[0] != _KIND_CODE[kind]:
            control.close()
            raise GlobalStoreStateError(f'хранилище «{name}»: раскладка версии {version} или чужой вид — ожидается '
                                        f'версия {LAYOUT_VERSION}, вид {kind}')
        params = {'cluster_bytes': U64.unpack_from(buf, H_CLUSTER_BYTES)[0],
                  'max_clusters': U64.unpack_from(buf, H_MAX_CLUSTERS)[0],
                  'catalog_capacity': U64.unpack_from(buf, H_CATALOG_CAPACITY)[0],
                  'reader_slots': U64.unpack_from(buf, H_READER_SLOTS)[0],
                  'writer_slots': U64.unpack_from(buf, H_WRITER_SLOTS)[0],
                  'min_free': U64.unpack_from(buf, H_MIN_FREE)[0], 'max_free': U64.unpack_from(buf, H_MAX_FREE)[0],
                  'long_hold': F64.unpack_from(buf, H_LONG_HOLD)[0]}
        length = U64.unpack_from(buf, H_LOCK_PATH_LENGTH)[0]
        lock_path = bytes(buf[HEADER_BYTES:HEADER_BYTES + length]).decode('utf-8')
        lock_file = LockFile.open(lock_path)
        return cls(name, kind, control, lock_file, params, False, world)

    def make_cluster_lock(self, index):
        return SharedReadWriteLock(
            self.control, self.layout.lock_block(1 + index),
            FileRangeMutex(self.lock_file, CLUSTER_MUTEX_BASE + index, name=f'{self.name}.k{index}.state',
                           level=LEVEL_STATE + self._band),
            layout=self.lock_layout, name=f'{self.name}.k{index}', long_hold=self._long_hold, world=self.world,
            on_long_hold=self._on_long_hold,
            level=LEVEL_CLUSTER + self._band)

    # --- жизнь ---

    def root_pid(self):
        return I64.unpack_from(self.control.buf, H_ROOT_PID)[0]

    @property
    def identity(self):
        """Идентичность хранилища в дереве процессов: имя сегмента + личность корня (pid и жетон старта). У
        контейнера своё пространство разделяемой памяти — одних имён для различения мало."""
        return (self.name, self.root_pid(), U64.unpack_from(self.control.buf, H_ROOT_TOKEN)[0])

    def sanity(self):
        """Ожидание осмысленно: хранилище открыто, не закрывается, корень жив."""
        if self._closed:
            return False
        if U64.unpack_from(self.control.buf, H_FLAGS)[0] & FLAG_CLOSING:
            return False
        if self.is_root:
            return True
        # Корень жив — по доказательству: pid жив и жетон старта тот же (переиспользованный pid — не наш корень).
        return self.world.is_same(self.root_pid(), U64.unpack_from(self.control.buf, H_ROOT_TOKEN)[0])

    def _check_open(self):
        if self._closed:
            from kernel.globals.errors import GlobalStoreStateError
            raise GlobalStoreStateError(f'хранилище «{self.name}» закрыто')

    def maintain(self):
        """Обслуживание пула (только корень): 2/4, толстые по заявкам, снос опустевших, heartbeat корня.

        Через ворота процесса: такт фона и закрытие хранилища не пересекаются (закрытие ждёт конца такта)."""
        with self._gate.held(self._gate_sanity):
            outcome = self._maintain_unguarded()
        self.pool.flush_fat_answers()               # ответы заявителям — после ворот: укладка берёт замки ниже ворот
        return outcome

    def _maintain_unguarded(self):
        """Такт обслуживания под уже взятыми воротами (корень, ждущий кусок посреди своей операции)."""
        if not self.is_root:
            raise PermissionError(f'хранилище «{self.name}»: обслуживает пул только корень')
        self._check_open()
        return self.pool.maintain(self.world.monotonic())

    def _gate_sanity(self):
        return not self._closed

    @contextlib.contextmanager
    def gate_released(self):
        """Ребёнок ждёт корня — без ворот процесса: заявка рассылкой берёт замки слоя (ворота в иерархии — лист), а
        ожидание до периода повтора не должно стопорить остальные операции процесса. Состояние хранилища на этом
        участке не держится (`_place` перечитывает всё после ожидания); вернув ворота — проверка «открыто»."""
        if not self._gate.is_held_by_current_thread():
            yield
            return
        self._gate.release()
        try:
            yield
        finally:
            self._gate.acquire(self._gate_holders_alive)
            self._check_open()

    def close(self):
        """Отключиться; корень — пометить «закрывается», снести куски, управляющий сегмент и файл замков."""
        if self._closed:
            return
        with self._gate.held(self._gate_sanity):          # дождаться конца идущей операции или такта фона
            self._close_unguarded()

    def _close_unguarded(self):
        if self._closed:
            return
        if self.is_root:
            flags = U64.unpack_from(self.control.buf, H_FLAGS)[0]
            U64.pack_into(self.control.buf, H_FLAGS, flags | FLAG_CLOSING)
        self._closed = True
        self.pool.close()
        self.catalog_lock = None
        self.control.close()
        if self.is_root:
            self.control.unlink()
            self.lock_file.unlink()
        else:
            self.lock_file.close()

    # --- происшествия ---

    def _incident(self, code, text):
        hooks = self.hooks
        if hooks is not None:
            hooks.note_incident(code, f'хранилище «{self.name}»: {text}')

    def _on_long_hold(self, role, pid, seconds):
        """Живой держатель дольше порога: замок НЕ отбирается (вердикт 1.8, вопрос 9) — только предупреждение."""
        who = {'writer': 'писатель', 'reader': 'читатель'}.get(role, role)
        self._incident('globals.long_hold', f'{who} pid {pid} держит замок уже {seconds:.1f} с (порог '
                                            f'{self._long_hold} с); держатель жив — замок не отбирается, ждём')

    def _on_dead_cluster_writer(self, index, error):
        with self.pool_mutex.held(self.sanity):
            at = self.layout.table_entry(index)
            flags = U64.unpack_from(self.control.buf, at + 8)[0]
            U64.pack_into(self.control.buf, at + 8, flags | _T_FLAG_REBUILD)
        self._incident('globals.writer_recovered', f'кластер №{index}: {error}')

    def _on_dead_catalog_writer(self, error):
        flags = U64.unpack_from(self.control.buf, H_FLAGS)[0]
        U64.pack_into(self.control.buf, H_FLAGS, flags | _FLAG_CATALOG_RECOUNT)
        self._incident('globals.writer_recovered', f'каталог: {error}')

    # --- замки с восстановлением ---

    def _catalog(self, write):
        lock = self.catalog_lock
        while True:
            try:
                (lock.acquire_write if write else lock.acquire_read)(self.sanity)
                break
            except DeadHolderError as error:
                self._on_dead_catalog_writer(error)
        if write and U64.unpack_from(self.control.buf, H_FLAGS)[0] & _FLAG_CATALOG_RECOUNT:
            self.catalog.recount()
            flags = U64.unpack_from(self.control.buf, H_FLAGS)[0]
            U64.pack_into(self.control.buf, H_FLAGS, flags & ~_FLAG_CATALOG_RECOUNT)
        return lock

    def _release_catalog(self, write):
        (self.catalog_lock.release_write if write else self.catalog_lock.release_read)()

    def _cluster(self, index, write):
        lock = self.pool.lock(index)
        while True:
            try:
                (lock.acquire_write if write else lock.acquire_read)(self.sanity)
                break
            except DeadHolderError as error:
                self._on_dead_cluster_writer(index, error)
        if write:
            at = self.layout.table_entry(index)
            if U64.unpack_from(self.control.buf, at + 8)[0] & _T_FLAG_REBUILD:
                view = self.pool.view(index)
                freed = view.rebuild()
                self.pool.note_usage(view)
                with self.pool_mutex.held(self.sanity):
                    flags = U64.unpack_from(self.control.buf, at + 8)[0]
                    U64.pack_into(self.control.buf, at + 8, flags & ~_T_FLAG_REBUILD)
                self._incident('globals.cluster_rebuilt', f'кластер №{index} пересобран, утечек убрано: {freed}')
        return lock

    @staticmethod
    def _release(lock, write):
        (lock.release_write if write else lock.release_read)()

    # --- поиск ---

    def _locate(self, folded, hashed, write):
        """Под замком каталога: найти запись имени, сверив имя в блоке под замком кластера.

        Возврат `(слот, кластер, ручка, нагрузка-блоб, замок кластера — ВЗЯТ)` или `None`. Кандидаты с чужим именем
        или со свободной ручкой (убитое посреди удаление) — не эта переменная."""
        for slot, place in self.catalog.candidates(hashed):
            index, handle = unpack_place(place)
            lock = self._cluster(index, write)
            try:
                payload = self.pool.view(index).read(handle)
            except BaseException:
                self._release(lock, write)
                raise
            if payload is not None:
                name, blob = decode_payload(payload)
                if name == folded:
                    return slot, index, handle, blob, lock
            self._release(lock, write)
        return None

    # --- операции ---

    def _read_unguarded(self, folded):
        """Блоб 078 значения или `None` — переменной нет."""
        self._check_open()
        self._catalog(False)
        try:
            found = self._locate(folded, name_hash(folded), False)
            if found is None:
                return None
            self._release(found[4], False)
            return found[3]
        finally:
            self._release_catalog(False)

    def contains(self, folded):
        return self.read(folded) is not None

    # --- публичные операции: через ворота процесса ---

    def read(self, folded):
        """Блоб 078 значения или `None` — переменной нет."""
        with self._gate.held(self.sanity):
            return self._read_unguarded(folded)

    # `after(итог)` у мутаций — вызов под теми же воротами сразу за изменением (ТЗ 1.15ж, пакет 1.9: snap-04): кто
    # пишет вслед за изменением куда-то ещё (журнал снимков, журнал стока), делает это в той же критической секции —
    # порядок записей там равен порядку изменений по построению. Ворота — лист иерархии замков: `after` не берёт
    # замков коллекций и не ждёт (неблокирующие очереди — можно).

    # `advance=True` — изменение уходит волной зеркала: поколение пары растёт внутри критической секции изменения, а
    # `after` получает вторым аргументом новое поколение (`None` — не росло: ничего не изменилось или не просили).

    def write(self, folded, blob, after=None, advance=False, origin=b'', origin_generation=0):
        """Записать блоб 078 значения. `origin`/`origin_generation` — автор и поколение значения, пришедшего волной
        или слепком (своё поколение тогда не растёт: применённое волной обратно не едет)."""
        if origin and advance:
            raise ActRefusedValueError('значение чужого источника своё поколение не двигает: origin и advance — вместе нельзя')
        with self._gate.held(self.sanity):
            commit = _Commit(self, advance)
            result = self._write_unguarded(folded, blob, commit, origin, origin_generation)
            if after is not None:
                after(result, commit.generation)
            return result

    def remove(self, folded, after=None, advance=False):
        """Удалить → было ли."""
        with self._gate.held(self.sanity):
            commit = _Commit(self, advance)
            removed = self._remove_unguarded(folded, commit)
            if after is not None:
                after(removed, commit.generation)
            return removed

    def update(self, folded, compute, after=None, advance=False):
        """Interlocked над одной переменной → результат `compute` (он может быть позван дважды — быстрый путь и путь
        через каталог; `after` — ровно один раз, с итогом)."""
        with self._gate.held(self.sanity):
            commit = _Commit(self, advance)
            result = self._update_unguarded(folded, compute, commit)
            if after is not None:
                after(result, commit.generation)
            return result

    def _write_unguarded(self, folded, blob, commit=None, origin=b'', origin_generation=0):
        """Записать блоб 078 значения: на месте (copy-on-write в том же кластере) или создать/переселить."""
        self._check_open()
        commit = commit if commit is not None else _Commit(self, False)
        payload = encode_payload(folded, blob, origin_generation, origin)
        hashed = name_hash(folded)
        if self._replace_in_place(folded, hashed, payload, commit):
            return
        self._place(folded, hashed, lambda _found, _old: payload, commit)

    def _need(self, payload):
        need = align8(BLOCK_HEADER + len(payload))
        fat = need > self.cluster_bytes - ClusterView.overhead(False, self.cluster_bytes)
        return need, fat

    def _replace_in_place(self, folded, hashed, payload, commit):
        self._catalog(False)
        try:
            found = self._locate(folded, hashed, True)
            if found is None:
                return False
            _slot, index, handle, _old, lock = found
            try:
                if bool(self.pool.entry(index)[1] & T_FLAG_FAT) != self._need(payload)[1]:
                    return False                            # толстая ↔ обычная — переезд через каталог
                view = self.pool.view(index)
                if view.replace(handle, payload):
                    self.pool.note_usage(view)
                    commit.done(view, handle, folded)
                    return True
                return False
            finally:
                self._release(lock, True)
        finally:
            self._release_catalog(False)

    def _place(self, folded, hashed, make_payload, commit):
        """Под write-замком каталога: создать или переселить. `make_payload(found, old_blob)` → нагрузка | `None`
        (не писать). Место под нагрузку заказывается у пула ДО замков; не хватило — повтор."""
        need, fat = None, False
        while True:
            if need is not None:
                self.pool.ensure_room(need, fat, strict=True)
            self._catalog(True)
            held = []
            try:
                found = self._locate(folded, hashed, True)
                if found is not None:
                    held.append(found[4])
                payload = make_payload(found is not None, found[3] if found is not None else None)
                if payload is None:
                    return None
                size, is_fat = self._need(payload)
                target = self._put(payload, size, is_fat, found[1] if found is not None else None, held)
                if target is None:
                    need, fat = size, is_fat
                    continue
                index, handle = target
                if found is None:
                    self.catalog.insert(hashed, pack_place(index, handle))
                    commit.done(self.pool.view(index), handle, folded)
                    return None
                slot, old_index, old_handle, _old, _lock = found
                if (index, handle) != (old_index, old_handle):
                    self.catalog.relocate(slot, pack_place(index, handle))
                    old = self.pool.view(old_index)
                    old.free(old_handle)
                    self.pool.note_usage(old)
                    if old.live_count() == 0:
                        self.pool.release(old_index)
                commit.done(self.pool.view(index), handle, folded)
                return None
            finally:
                for lock in reversed(held):
                    self._release(lock, True)
                self._release_catalog(True)

    def _put(self, payload, size, fat, held_index, held):
        """Положить нагрузку в подходящий кластер (под write-замком каталога) → `(кластер, ручка)` | `None`."""
        if held_index is not None:
            view = self.pool.view(held_index)
            entry_fat = bool(self.pool.entry(held_index)[1] & T_FLAG_FAT)
            if entry_fat == fat:
                handle = self._put_into(view, payload)
                if handle is not None:
                    return held_index, handle
        if fat:
            index = self.pool.claim_fat(size)
            return None if index is None else self._put_claimed(index, payload, held_index, held)
        for index in self.pool.candidates(size):
            if index == held_index:
                continue
            lock = self._cluster(index, True)
            view = self.pool.view(index)
            handle = self._put_into(view, payload)
            if handle is not None:
                held.append(lock)
                return index, handle
            self._release(lock, True)
        index = self.pool.claim_free()
        return None if index is None else self._put_claimed(index, payload, held_index, held)

    def _put_into(self, view, payload):
        handle = view.put(payload)
        if handle is not None:
            self.pool.note_usage(view)
        return handle

    def _put_claimed(self, index, payload, held_index, held):
        lock = self._cluster(index, True)
        held.append(lock)
        handle = self._put_into(self.pool.view(index), payload)
        if handle is None:
            from kernel.globals.errors import GlobalStoreFullError
            raise GlobalStoreFullError(f'хранилище «{self.name}»: свежий кусок №{index} не вместил значение '
                                       f'({len(payload)} байт) — рассогласование расчёта размера')
        return index, handle

    def _remove_unguarded(self, folded, commit=None):
        """Удалить → было ли. Сначала ручка, потом надгробие каталога (§4 записки)."""
        self._check_open()
        commit = commit if commit is not None else _Commit(self, False)
        hashed = name_hash(folded)
        self._catalog(True)
        try:
            found = self._locate(folded, hashed, True)
            if found is None:
                return False
            slot, index, handle, _old, lock = found
            try:
                view = self.pool.view(index)
                view.free(handle)
                self.pool.note_usage(view)
                empty = view.live_count() == 0
            finally:
                self._release(lock, True)
            self.catalog.remove(slot)
            if empty:
                self.pool.release(index)
            commit.done()                                  # write-замок каталога ещё держится
            return True
        finally:
            self._release_catalog(True)

    def _update_unguarded(self, folded, compute, commit=None):
        """Interlocked: `compute(есть, старый_блоб) → (новый_блоб | None, результат)` под write-замком кластера.

        Быстрый путь — на месте; не влезло или переменной нет — через write-замок каталога (там `compute`
        зовётся снова по текущему значению — оно могло измениться между отпуском и захватом)."""
        self._check_open()
        commit = commit if commit is not None else _Commit(self, False)
        hashed = name_hash(folded)
        self._catalog(False)
        try:
            found = self._locate(folded, hashed, True)
            if found is not None:
                _slot, index, handle, old, lock = found
                try:
                    blob, result = compute(True, old)
                    if blob is None:
                        return result
                    view = self.pool.view(index)
                    if view.replace(handle, encode_payload(folded, blob)):
                        self.pool.note_usage(view)
                        commit.done(view, handle, folded)
                        return result
                finally:
                    self._release(lock, True)
        finally:
            self._release_catalog(False)
        outcome = []

        def make_payload(exists, old):
            blob, result = compute(exists, old)
            outcome[:] = [result]
            return None if blob is None else encode_payload(folded, blob)
        self._place(folded, hashed, make_payload, commit)
        return outcome[0]

    def snapshot(self, names=None):
        """Согласованный снимок одного хранилища: `((имя, блоб | None), …)`; `names=None` — все переменные."""
        return snapshot_stores(((self, names),))[0]

    def _snapshot_lock(self, names):
        """Фаза 1: каталог R → все нужные кластеры R разом, по возрастанию номера; вернуть `(взятые, что читать)`."""
        self._check_open()
        self._catalog(False)
        held = []
        try:
            if names is None:
                wanted = [(None, unpack_place(place)) for _slot, _hash, place in self.catalog.entries()]
            else:
                wanted = [(folded, unpack_place(place)) for folded in names
                          for _slot, place in self.catalog.candidates(name_hash(folded))]
            for index in sorted({index for _name, (index, _handle) in wanted}):
                held.append(self._cluster(index, False))
        except BaseException:
            self._snapshot_release(held)
            raise
        return held, wanted

    def _snapshot_read(self, names, wanted, attributed=False):
        """Фаза 2 (замки взяты): копии нагрузок, сверка имён. `attributed` — вместо блоба `(блоб, поколение,
        автор)` записи имени (слепок зеркала)."""
        got = {}
        order = []
        for folded, (index, handle) in wanted:
            payload = self.pool.view(index).read(handle)
            if payload is None:
                continue
            name, generation, origin, blob = decode_attributed(payload)
            if folded is not None and name != folded:
                continue
            if name not in got:
                order.append(name)
            got[name] = (blob, generation, origin) if attributed else blob
        if names is None:
            return tuple((name, got[name]) for name in order)
        return tuple((folded, got.get(folded)) for folded in names)

    def _snapshot_release(self, held):
        for lock in reversed(held):
            self._release(lock, False)
        self._release_catalog(False)

    # --- диагностика ---

    def stats(self):
        """Снимок для `debug_snapshot` — без гарантий согласованности (диагностика)."""
        placement = {}
        if not self._closed:
            for _slot, _hash, place in self.catalog.entries():
                index, handle = unpack_place(place)
                try:
                    payload = self.pool.view(index).read(handle)
                except (FileNotFoundError, ValueError):
                    continue
                if payload is not None:
                    placement[decode_payload(payload)[0]] = (index, handle)
        clusters = self.pool.describe() if not self._closed else {}
        return {'segment': self.name, 'kind': self.kind, 'root_pid': self.root_pid() if not self._closed else 0,
                'is_root': self.is_root, 'variables': len(placement), 'placement': placement, 'clusters': clusters,
                'free_clusters': sum(1 for c in clusters.values() if c['state'] == 'free' and not c['fat']),
                'catalog_capacity': self.layout.catalog_capacity, 'cluster_bytes': self.cluster_bytes}


def snapshot_stores(requests, generation=None, attributed=False):
    """Согласованный снимок нескольких хранилищ разом: `requests` — `((хранилище, имена | None), …)` в порядке
    иерархии (обычное, затем ядерное). Все замки всех хранилищ держатся одновременно — снимок одного мгновения.

    `generation` — список-приёмник: в него кладётся поколение зеркала, прочитанное под теми же замками (пакет 6.6);
    `attributed` — пары несут автора и поколение каждой записи (слепок зеркала)."""
    gates = []
    taken = []
    try:
        for store, _names in requests:
            store._gate.acquire(store.sanity)
            gates.append(store._gate)
        for store, names in requests:
            taken.append((store, names) + store._snapshot_lock(names))
        if generation is not None:
            generation.append(requests[0][0].generation.current())
        return tuple(store._snapshot_read(names, wanted, attributed) for store, names, _held, wanted in taken)
    finally:
        for store, _names, held, _wanted in reversed(taken):
            store._snapshot_release(held)
        for gate in reversed(gates):
            gate.release()


def cleanup_orphans(world, prefix='fm'):
    """Уборка осиротевших сегментов прошлых запусков (корень умер, не убрав): имя `fm<pid корня hex>_…`, pid мёртв,
    внутри — магия хранилища. Только там, где сегменты видны файлами (`/dev/shm`); вернуть число убранных."""
    removed = 0
    shm_dir = '/dev/shm'
    if os.path.isdir(shm_dir):
        for entry in os.listdir(shm_dir):
            pid = _orphan_pid(entry, prefix)
            if pid is None or world.process_alive(pid):
                continue
            path = os.path.join(shm_dir, entry)
            try:
                with open(path, 'rb') as handle:
                    magic = handle.read(8)
            except OSError:
                continue
            if len(magic) == 8 and int.from_bytes(magic, 'little') in (CONTROL_MAGIC, CLUSTER_MAGIC):
                try:
                    os.unlink(path)
                    removed += 1
                except OSError:
                    pass
    tmp = tempfile.gettempdir()
    for entry in os.listdir(tmp):
        if entry.endswith('.locks'):
            pid = _orphan_pid(entry, prefix)
            if pid is not None and not world.process_alive(pid):
                try:
                    os.unlink(os.path.join(tmp, entry))
                    removed += 1
                except OSError:
                    pass
    return removed


def _orphan_pid(entry, prefix):
    if not entry.startswith(prefix) or '_' not in entry:
        return None
    head = entry[len(prefix):entry.index('_')]
    try:
        return int(head, 16)
    except ValueError:
        return None
