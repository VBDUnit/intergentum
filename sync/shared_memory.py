# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Межпроцессный этаж «по имени»: сегмент разделяемой памяти, файл байтовых замков, RW-замок держателей.

(арх 006 «Межпроцессный этаж»: «собираем нужное сами из мьютекса и shared memory»; арх 040 §5.1; проект —
`docs_ru/design/design_globals_manager.md` §0–§3.) Дети системы — отдельные запуски, которые находят общее ПО ИМЕНИ
(арх 030 §4.2, 070 §5): `multiprocessing`-примитив, созданный корнем, им не передать. Поэтому здесь всё находится
по имени:

- `SharedSegment` — именованный кусок разделяемой памяти; подключившийся процесс снимает его с учёта трекера
  ресурсов stdlib — иначе на Python < 3.13 его выход удалил бы чужой сегмент;
- `LockFile` + `FileRangeMutex` — мьютекс одного байта файла замков: замок записи ОС (`fcntl.lockf` /
  `msvcrt.locking`) находится по пути и **отпускается ОС при смерти процесса** — heartbeat ему не нужен. Замок
  записи ОС принадлежит процессу целиком (все потоки процесса для ОС — один держатель), поэтому поверх него —
  поточный замок процесса на тот же байт: сначала потоки процесса между собой, потом процесс с процессами;
- `SharedReadWriteLock` — RW-замок, чьё состояние — байтовый блок в разделяемой памяти (канон 040 §5.1: «замок — не
  флаг, а список держателей»): слот писателя (pid, id потока, heartbeat, эпоха), слоты ожидающих писателей и слоты
  читателей (pid, счётчик, heartbeat). Переходы состояния — под `FileRangeMutex` (микросекунды). Живость держателя —
  pid жив И жетон старта процесса совпал (переиспользованный pid отличим); мёртвые выметаются попутно; предпочтение
  писателя; без upgrade. Heartbeat — монотонные часы мира (вердикт по вопросу 3 второго ревью) и диагностика:
  держатель дольше порога — обратный вызов «долгое удержание», но не смерть (вердикт архитектора по вопросу 9
  отчёта 1.8). Свой pid, часы и суждения о живости замок берёт у поставщика `World` (`sync/world.py`), данного при
  создании, — сам к ОС не ходит (вердикт по вопросу 6 второго ревью); субстрат (сегмент, байтовый замок файла) —
  сам примитив.

Правило реакции на мёртвого держателя — как у всего этажа (шапка `sync/interprocess.py`): мёртвый писатель → слот
стирается, ТЕКУЩИЙ ожидающий получает `DeadHolderError` с pid (защищённое состояние могло остаться недописанным),
следующий захват проходит; мёртвые читатели и ожидающие писатели выметаются без ошибки.

Почему не спин-замок флагами в той же памяти: атомарных операций над разделяемой памятью (CAS) в Python нет, а
алгоритмы взаимного исключения на простых чтениях и записях требуют последовательной согласованности памяти, которой
процессоры без барьеров не дают. Байтовый замок файла — единственный stdlib-примитив, который находится по имени и
который ОС отпускает сама; захват+отпуск ≈ 1 мкс.

Многопоточность/процессность: всё состояние блока держателей читается и пишется только под `FileRangeMutex`
(системный вызов замка — полный барьер памяти); ожидание — Правило 3 (`sanity` + квант), вечного нет.
"""
import os
import struct
import sys
import threading
import time
from multiprocessing import shared_memory

from sync import settings
from sync.base import LEVEL_DEFAULT, SpinWait, WaitablePrimitive, holders_alive_sanity, validate_sanity
from sync.errors import DeadHolderError, LockLostError, LockUpgradeError
from sync.locks import _Held
from sync.world import World

if sys.platform == 'win32':
    import msvcrt
else:
    import fcntl

#: Порог долгого удержания по умолчанию: 10 с — на четыре порядка больше честного удержания (микросекунды). Живой
#: держатель дольше порога замок НЕ теряет (вердикт 1.8, вопрос 9): ожидающий получает повод для предупреждения.
DEFAULT_LONG_HOLD = 10.0


class _PosixAttachment:
    """Подключение к чужому POSIX-сегменту без трекера ресурсов: `shm_open` + `mmap`, как внутри stdlib, но без
    регистрации. Регистрация с последующей отменой (обход Python < 3.13) ломается там, где трекер общий у владельца
    и подключившегося (процессы, запущенные `multiprocessing`): отмена снимает и учёт владельца."""

    __slots__ = ('_fd', '_mmap', 'buf', 'size')

    def __init__(self, name):
        import _posixshmem
        import mmap
        self._fd = _posixshmem.shm_open('/' + name, os.O_RDWR, mode=0o600)
        try:
            self.size = os.fstat(self._fd).st_size
            self._mmap = mmap.mmap(self._fd, self.size)
        except OSError:
            os.close(self._fd)
            raise
        self.buf = memoryview(self._mmap)

    def close(self):
        if self.buf is not None:
            self.buf.release()
            self.buf = None
        if self._mmap is not None:
            self._mmap.close()
            self._mmap = None
        if self._fd >= 0:
            os.close(self._fd)
            self._fd = -1

    def unlink(self):
        raise PermissionError('подключившийся процесс сегмент не удаляет')


def _attach_untracked(name):
    """Подключение к сегменту без учёта трекером ресурсов (сегмент чужой — удалять его при выходе нельзя)."""
    if sys.platform == 'win32':
        return shared_memory.SharedMemory(name=name)          # трекера на Windows нет: память живёт по ручкам
    try:
        return shared_memory.SharedMemory(name=name, track=False)          # Python ≥ 3.13
    except TypeError:
        return _PosixAttachment(name)


def _reserve(shm, name, size):
    """Выделить место под сегмент сразу. На Linux разделяемая память — tmpfs с ленивым выделением: если места нет
    (в докере `/dev/shm` по умолчанию 64 МБ), процесс падает сигналом SIGBUS на первом касании страницы, а не получает
    исключение. `posix_fallocate` превращает это в `OSError` при создании; где его нет — выделение остаётся ленивым."""
    fallocate = getattr(os, 'posix_fallocate', None)
    fd = getattr(shm, '_fd', -1)
    if fallocate is None or fd < 0:
        return
    try:
        fallocate(fd, 0, size)
    except OSError as error:
        shm.close()
        shm.unlink()
        raise OSError(error.errno, f'не хватает разделяемой памяти ОС под сегмент «{name}» ({size} байт): '
                                   f'{error.strerror}; на Linux это размер /dev/shm') from None


class SharedSegment:
    """Именованный кусок разделяемой памяти: владелец создаёт и удаляет, остальные подключаются по имени.

    `buf` — СВОЙ `memoryview` у каждого потока поверх отображения сегмента: на свободно-поточной сборке счётчик
    экспортов одного `memoryview` не потокобезопасен — `struct.pack_into` из многих потоков разом его портит
    («negative export count», CI 3.13t захода 1.8). Держать `buf` в полях объектов нельзя: брать при обращении.
    """

    __slots__ = ('_shm', '_owner', '_name', '_mmap', '_local', '_views', '_guard', '_closed')

    def __init__(self, shm, owner, name):
        self._shm = shm
        self._owner = owner
        self._name = name
        self._mmap = shm._mmap
        self._local = threading.local()
        self._views = []
        self._guard = threading.Lock()
        self._closed = False

    @classmethod
    def create(cls, name, size):
        """Создать сегмент не меньше `size` байт (память обнулена ОС); существующее имя — `FileExistsError`."""
        if not isinstance(size, int) or size < 1:
            raise ValueError(f'размер сегмента — целое ≥ 1, получено {size!r}')
        try:
            shm = shared_memory.SharedMemory(name=name, create=True, size=size)
        except FileExistsError:
            raise FileExistsError(f'сегмент разделяемой памяти «{name}» уже существует') from None
        _reserve(shm, name, size)
        return cls(shm, True, name)

    @classmethod
    def attach(cls, name):
        """Подключиться к существующему сегменту по имени; нет такого — `FileNotFoundError` с именем."""
        try:
            shm = _attach_untracked(name)
        except FileNotFoundError:
            raise FileNotFoundError(f'сегмент разделяемой памяти «{name}» не найден') from None
        return cls(shm, False, name)

    @property
    def name(self):
        return self._name

    @property
    def buf(self):
        """`memoryview` сегмента для ТЕКУЩЕГО потока (создаётся при первом обращении потока)."""
        view = getattr(self._local, 'view', None)
        if view is None:
            with self._guard:
                if self._closed:
                    raise ValueError(f'сегмент «{self._name}» закрыт')
                view = memoryview(self._mmap)
                self._views.append(view)
            self._local.view = view
        return view

    @property
    def size(self):
        return self._shm.size

    @property
    def is_owner(self):
        return self._owner

    def close(self):
        """Отключиться (проекция процесса снимается); держать срезы `buf` после этого нельзя."""
        with self._guard:
            self._closed = True
            views, self._views = self._views, []
        for view in views:
            view.release()
        try:
            self._shm.close()
        except BufferError as error:
            raise BufferError(f'сегмент «{self._name}»: живые срезы памяти мешают закрыть проекцию ({error})') from None

    def unlink(self):
        """Удалить имя сегмента (только владелец); память освобождается, когда отключатся все."""
        if not self._owner:
            raise PermissionError(f'сегмент «{self._name}» удаляет только владелец')
        try:
            self._shm.unlink()
        except FileNotFoundError:
            pass                                           # уже удалён (уборка сироты) — цель достигнута

    def __repr__(self):
        return f'SharedSegment({self._name!r}, size={self.size}, owner={self._owner})'


class LockFile:
    """Файл байтовых замков: ОДИН дескриптор на процесс и путь (POSIX: закрытие любого дескриптора файла снимает
    ВСЕ замки процесса на нём), поточные замки процесса по индексу байта — здесь же, общие для всех мьютексов."""

    _registry = {}
    _registry_guard = threading.Lock()

    def __init__(self, path, fd):
        self._path = path
        self._fd = fd
        self._users = 0
        self._local = {}
        self._local_guard = threading.Lock()
        self._seek_guard = threading.Lock()               # Windows: позиция файла общая у потоков процесса

    @classmethod
    def open(cls, path, *, create=False):
        """Открыть (или взять уже открытый процессом) файл замков; `create` — владелец создаёт файл."""
        path = os.path.abspath(os.fspath(path))
        with cls._registry_guard:
            lock_file = cls._registry.get(path)
            if lock_file is None:
                flags = os.O_RDWR | (os.O_CREAT if create else 0)
                try:
                    fd = os.open(path, flags, 0o600)
                except FileNotFoundError:
                    raise FileNotFoundError(f'файл замков «{path}» не найден') from None
                lock_file = cls._registry[path] = cls(path, fd)
            lock_file._users += 1
            return lock_file

    @property
    def path(self):
        return self._path

    def local_lock(self, index):
        """Поточный замок процесса для байта `index` — один на процесс, общий для всех мьютексов этого байта."""
        with self._local_guard:
            lock = self._local.get(index)
            if lock is None:
                lock = self._local[index] = threading.Lock()
            return lock

    def local_condition(self, index):
        """Условие процесса «замок байта `index` освободился» — будит ждущих потоков ЭТОГО процесса сразу (чужие
        процессы узнают об освобождении опросом: межпроцессного будильника без атомиков нет)."""
        key = ('condition', index)
        with self._local_guard:
            condition = self._local.get(key)
            if condition is None:
                condition = self._local[key] = threading.Condition(threading.Lock())
            return condition

    def try_lock(self, index):
        """Эксклюзивно занять байт `index` без ожидания; занят другим процессом — `False`."""
        if sys.platform == 'win32':
            with self._seek_guard:
                os.lseek(self._fd, index, os.SEEK_SET)
                try:
                    msvcrt.locking(self._fd, msvcrt.LK_NBLCK, 1)
                except OSError:
                    return False
                return True
        try:
            fcntl.lockf(self._fd, fcntl.LOCK_EX | fcntl.LOCK_NB, 1, index, os.SEEK_SET)
        except OSError:
            return False
        return True

    def unlock(self, index):
        if sys.platform == 'win32':
            with self._seek_guard:
                os.lseek(self._fd, index, os.SEEK_SET)
                msvcrt.locking(self._fd, msvcrt.LK_UNLCK, 1)
            return
        fcntl.lockf(self._fd, fcntl.LOCK_UN, 1, index, os.SEEK_SET)

    def close(self):
        """Отпустить своё пользование; последний пользователь процесса закрывает дескриптор."""
        with self._registry_guard:
            self._users -= 1
            if self._users > 0:
                return
            self._registry.pop(self._path, None)
            os.close(self._fd)
            self._fd = -1

    def unlink(self):
        """Закрыть и удалить файл (владелец)."""
        self.close()
        try:
            os.unlink(self._path)
        except FileNotFoundError:
            pass

    def __repr__(self):
        return f'LockFile({self._path!r}, users={self._users})'


class FileRangeMutex(WaitablePrimitive):
    """Мьютекс байта `index` файла замков: поточный замок процесса + замок записи ОС. Не реентерабелен.

    ОС отпускает замок записи при смерти процесса — мёртвый держатель не держит по построению. Ожидание:
    лестница `SpinWait` внутри кванта (у ОС нет ожидания замка записи с таймаутом), между квантами — `sanity`.
    Проверка этажей выключена: секция — микросекунды, мьютекс берут атомарные акты из любого контекста
    (как замки коллекций слоя и `KernelLock`, вердикты 1.1 и 1.3).
    """

    kind = 'FileRangeMutex'
    is_lock = True
    heavy = True

    def __init__(self, lock_file, index, name=None, *, level=LEVEL_DEFAULT, quantum=None):
        super().__init__(name if name is not None else f'FileRangeMutex({lock_file.path}#{index})', level=level,
                         spin=0, quantum=quantum, floor_check=False)
        if not isinstance(index, int) or index < 0:
            raise ValueError(f'индекс байта — целое ≥ 0, получено {index!r}')
        self._file = lock_file
        self._index = index
        self._local = lock_file.local_lock(index)
        self._owner = None
        self._owner_thread = None       # объект потока-держателя этого процесса: живость за O(1) (арх 006 §2)

    @property
    def index(self):
        return self._index

    def _try_once(self, timeout):
        if timeout <= 0:
            if not self._local.acquire(False):
                return False
            if self._file.try_lock(self._index):
                self._owner = threading.get_ident()
                self._owner_thread = threading.current_thread()
                return True
            self._local.release()
            return False
        stop_at = time.monotonic() + timeout
        if not self._local.acquire(True, timeout):
            return False
        ladder = SpinWait()
        while True:
            if self._file.try_lock(self._index):
                self._owner = threading.get_ident()
                self._owner_thread = threading.current_thread()
                return True
            if time.monotonic() >= stop_at:
                self._local.release()
                return False
            ladder.spin_once()

    def _holder_info(self):
        if self._owner is not None:
            return f'поток {self._owner} этого процесса'
        return f'другой процесс (байт {self._index} файла {self._file.path})'

    def _holders_alive(self):
        """Минимум для ожидающего: поток-держатель этого процесса жив; держатель в другом процессе — ОС отпустит
        замок записи при его смерти сама, поэтому проверять нечего."""
        owner = self._owner_thread
        return owner is None or owner.is_alive()

    def acquire(self, sanity, quantum=None):
        validate_sanity(sanity)
        if not self._try_once(0):
            self._wait(sanity, quantum, self._try_once)
        self._on_acquired(settings.debug_mode())

    def try_acquire(self):
        if self._try_once(0):
            self._on_acquired(settings.debug_mode())
            return True
        return False

    def release(self):
        if self._owner != threading.get_ident():
            raise RuntimeError(f'release «{self._name}»: мьютекс не взят этим потоком (держит {self._owner})')
        self._owner = None
        self._owner_thread = None
        try:
            self._file.unlock(self._index)
        finally:
            self._local.release()
        self._on_released()

    def held(self, sanity, quantum=None):
        return _Held(self, sanity, quantum, self.acquire, self.release)


class BufferMemory:
    """Обёртка обычного буфера (`bytearray`) под интерфейс «память с `buf`» — для тестов и частной памяти."""

    __slots__ = ('buf',)

    def __init__(self, buffer):
        self.buf = buffer


def as_memory(memory):
    """Память с атрибутом `buf` (сегмент — свой `memoryview` на поток) или обёртка голого буфера."""
    return memory if hasattr(memory, 'buf') and not isinstance(memory, memoryview) else BufferMemory(memory)


# --- раскладка блока держателей ---

_HEADER = 64
_SLOT = 32
# Шапка блока: писатель (pid, id потока, heartbeat, эпоха) + итоги + счётчик эпох.
_W_PID, _W_TID, _W_HB, _W_EPOCH, _READERS_TOTAL, _WAITING_TOTAL, _EPOCH_COUNTER, _W_TOKEN = 0, 8, 16, 24, 32, 40, 48, 56
# Слот держателя: pid, счётчик, heartbeat, жетон старта.
_S_PID, _S_COUNT, _S_HB, _S_TOKEN = 0, 8, 16, 24

_q = struct.Struct('<q')
_Q = struct.Struct('<Q')
_d = struct.Struct('<d')
_HEAD = struct.Struct('<qqdQqqQQ')     # писатель pid, id потока, heartbeat, эпоха; итоги читателей, ожидающих;
                                      # счётчик эпох; жетон старта писателя
_SLOT_STRUCT = struct.Struct('<qqdQ')  # слот: pid, счётчик, heartbeat, жетон старта процесса
#: Первые шаги ожидания — чистые повторы (секция держателя — микросекунды), потом ожидание условия процесса с
#: растущим таймаутом: поток своего процесса будит освобождение сразу, чужой процесс виден по истечении таймаута.
_PURE_SPINS = 10
_WAIT_MIN = 0.0002
_WAIT_MAX = 0.002


class SharedRWLockLayout:
    """Раскладка блока держателей: шапка 64 байта + слоты ожидающих писателей + слоты читателей (по 32 байта)."""

    __slots__ = ('readers', 'writers', 'writers_at', 'readers_at', 'size')

    def __init__(self, readers=64, writers=16):
        for label, value in (('readers', readers), ('writers', writers)):
            if not isinstance(value, int) or isinstance(value, bool) or value < 1:
                raise ValueError(f'{label} — целое ≥ 1, получено {value!r}')
        self.readers = readers
        self.writers = writers
        self.writers_at = _HEADER
        self.readers_at = _HEADER + writers * _SLOT
        self.size = self.readers_at + readers * _SLOT

    def __repr__(self):
        return f'SharedRWLockLayout(readers={self.readers}, writers={self.writers}, size={self.size})'


class SharedReadWriteLock(WaitablePrimitive):
    """RW-замок со списком держателей в разделяемой памяти; служебный замок состояния — `FileRangeMutex`.

    Читатель — слот на процесс со счётчиком (потоков-читателей процесса бывает много, процессов — десятки);
    писатель — один поток одного процесса. Поточный учёт (сколько чтений держит этот поток, пишет ли он) — в
    `threading.local`: по нему отказ upgrade и проверка отпускания. Подсказка «мой слот» — поле объекта процесса
    (гонка подсказки безвредна: слот проверяется под служебным замком). Освобождение будит ждущих потоков своего
    процесса условием (`LockFile.local_condition`), чужие процессы видят его опросом.
    """

    kind = 'SharedReadWriteLock'
    is_lock = True
    heavy = True

    def __init__(self, memory, offset, mutex, *, layout, world, name=None, long_hold=DEFAULT_LONG_HOLD,
                 on_long_hold=None, level=LEVEL_DEFAULT, quantum=None):
        super().__init__(name, level=level, spin=0, quantum=quantum, floor_check=False)
        if not isinstance(layout, SharedRWLockLayout):
            raise TypeError('layout — SharedRWLockLayout')
        if not isinstance(world, World):
            raise TypeError(f'world — World (поставщик сведений о мире), получено {type(world).__name__}')
        if not isinstance(mutex, FileRangeMutex):
            raise TypeError('mutex — FileRangeMutex (служебный замок состояния)')
        if not isinstance(long_hold, (int, float)) or long_hold <= 0:
            raise ValueError(f'long_hold — положительные секунды, получено {long_hold!r}')
        if on_long_hold is not None and not callable(on_long_hold):
            raise TypeError('on_long_hold — вызываемый (роль, pid, секунды) или None')
        self._memory = as_memory(memory)
        length = len(self._memory.buf)
        if offset < 0 or offset + layout.size > length:
            raise ValueError(f'блок держателей [{offset}, {offset + layout.size}) вне буфера длиной {length}')
        self._at = offset
        self._mutex = mutex
        #: `sanity` внутренних захватов служебного мьютекса — минимум «держатель жив» (арх 006 §2), не константа.
        self._mutex_sanity = holders_alive_sanity(mutex)
        self._layout = layout
        self._readers_at = offset + layout.readers_at
        self._writers_at = offset + layout.writers_at
        self._long_hold = float(long_hold)
        self._world = world
        #: «Долгое удержание»: `(роль, pid, секунды)` — зовётся вне служебного замка, раз на одно удержание.
        self._on_long_hold = on_long_hold
        self._reported = {}
        self._thread = threading.local()
        self._condition = mutex._file.local_condition(mutex.index)
        self._reader_hint = 0
        self._waiter_hint = 0

    # --- память блока (только под служебным замком) ---

    @property
    def _buf(self):
        return self._memory.buf

    def _head(self):
        return _HEAD.unpack_from(self._buf, self._at)

    def _set_q(self, field, value):
        _q.pack_into(self._buf, self._at + field, value)

    def _get_q(self, field):
        return _q.unpack_from(self._buf, self._at + field)[0]

    def _slot(self, base, index):
        return _SLOT_STRUCT.unpack_from(self._buf, base + index * _SLOT)

    def _set_slot(self, base, index, pid, count, heartbeat, token=0):
        _SLOT_STRUCT.pack_into(self._buf, base + index * _SLOT, pid, count, heartbeat, token)

    @property
    def world(self):
        """Поставщик сведений о мире, данный при создании."""
        return self._world

    def _alive(self, pid, token):
        """Жив ли держатель: pid жив И жетон старта совпал — только по доказательству (вердикт 1.8, вопрос 9)."""
        return self._world.is_same(pid, token)

    def _my_token(self):
        return self._world.current().start_token

    def _note_hold(self, notes, role, pid, heartbeat, now):
        """Под служебным замком: держатель дольше порога — в список для обратного вызова (раз на удержание)."""
        if self._on_long_hold is None or not heartbeat or now - heartbeat < self._long_hold:
            return
        key = (role, pid, heartbeat)
        if key in self._reported:
            return
        if len(self._reported) > 1024:
            self._reported.clear()
        self._reported[key] = True
        notes.append((role, pid, now - heartbeat))

    def _report(self, notes):
        for role, pid, seconds in notes:
            self._on_long_hold(role, pid, seconds)

    def initialize(self):
        """Обнулить блок держателей (владелец памяти, до первого использования)."""
        self._buf[self._at:self._at + self._layout.size] = bytes(self._layout.size)

    # --- поточный учёт ---

    def _reads(self):
        return getattr(self._thread, 'reads', 0)

    def _writing(self):
        return getattr(self._thread, 'epoch', 0)

    # --- слоты ---

    def _find_slot(self, base, count, pid, hint):
        """Индекс слота процесса `pid` или свободного (сначала — подсказка); нет ни того, ни другого — -1."""
        if 0 <= hint < count:
            owner = _q.unpack_from(self._buf, base + hint * _SLOT)[0]
            if owner == pid:
                return hint
        free = -1
        buf = self._buf
        unpack = _q.unpack_from
        for index in range(count):
            owner = unpack(buf, base + index * _SLOT)[0]
            if owner == pid:
                return index
            if owner == 0 and free < 0:
                free = index
        return free

    def _sweep_slots(self, base, count, total_field, now, notes=None, role='reader'):
        """Вымести мёртвые слоты (pid мёртв или жетон старта другой), вычесть их счётчики из итога; вернуть живых.

        Живой, но долгий держатель остаётся; при `notes` он попадает в список «долгое удержание»."""
        live = 0
        for index in range(count):
            pid, held, heartbeat, token = self._slot(base, index)
            if not pid:
                continue
            if self._alive(pid, token):
                live += held
                if notes is not None:
                    self._note_hold(notes, role, pid, heartbeat, now)
            else:
                self._set_slot(base, index, 0, 0, 0.0)
                self._set_q(total_field, self._get_q(total_field) - held)
        return live

    def _writer_state(self, head, now, notes=None):
        """Писатель: 0 — свободно; pid живого — занято; мёртвый — слот стёрт, вернуть `-pid` (для ошибки)."""
        pid, heartbeat, token = head[0], head[2], head[7]
        if not pid:
            return 0
        if self._alive(pid, token):
            if notes is not None:
                self._note_hold(notes, 'writer', pid, heartbeat, now)
            return pid
        self._clear_writer()
        return -pid

    def _clear_writer(self):
        _q.pack_into(self._buf, self._at + _W_PID, 0)
        _q.pack_into(self._buf, self._at + _W_TID, 0)
        _d.pack_into(self._buf, self._at + _W_HB, 0.0)
        _q.pack_into(self._buf, self._at + _W_EPOCH, 0)
        _Q.pack_into(self._buf, self._at + _W_TOKEN, 0)

    def _dead_writer(self, pid, what):
        return DeadHolderError(self._name, elapsed=0.0, quanta=0, holder=f'писатель pid {pid} (МЁРТВ)', what=what,
                               reason=f'писатель pid {pid} мёртв (процесса нет или pid переиспользован — жетон старта '
                                      f'другой); замок восстановлен, следующий захват пройдёт')

    def _wake_local(self):
        condition = self._condition
        with condition:
            condition.notify_all()

    def _poll(self, attempt, timeout, sanity):
        """Попытки в пределах `timeout`: чистые повторы, потом ожидание условия процесса с растущим таймаутом."""
        if attempt(sanity):
            return True
        if timeout <= 0:
            return False
        stop_at = time.monotonic() + timeout
        spins = 0
        wait = _WAIT_MIN
        condition = self._condition
        while True:
            remaining = stop_at - time.monotonic()
            if remaining <= 0:
                return False
            if spins < _PURE_SPINS:
                spins += 1
            else:
                with condition:
                    condition.wait(min(wait, remaining))
                wait = min(wait * 2, _WAIT_MAX)
            if attempt(sanity):
                return True

    # --- read ---

    def _attempt_read(self, sanity):
        me = self._world.pid()
        notes = []
        try:
            with self._mutex.held(sanity):
                now = self._world.monotonic()
                head = self._head()
                writer = self._writer_state(head, now, notes)
                if writer > 0:
                    return False
                if writer == 0:
                    if head[5] > 0 and self._sweep_slots(self._writers_at, self._layout.writers, _WAITING_TOTAL,
                                                         now) > 0:
                        return False                           # предпочтение писателя
                    index = self._find_slot(self._readers_at, self._layout.readers, me, self._reader_hint)
                    if index < 0:
                        raise RuntimeError(f'«{self._name}»: все {self._layout.readers} слотов читателей заняты '
                                           f'живыми процессами — процессов больше, чем рассчитан замок')
                    pid, held, _, _ = self._slot(self._readers_at, index)
                    self._set_slot(self._readers_at, index, me, held + 1 if pid == me else 1, now, self._my_token())
                    self._set_q(_READERS_TOTAL, head[4] + 1)
                    self._reader_hint = index
                    return True
        finally:
            self._report(notes)
        raise self._dead_writer(-writer, 'захват на чтение')

    def acquire_read(self, sanity, quantum=None):
        validate_sanity(sanity)
        if self._writing():
            raise RuntimeError(f'«{self._name}»: чтение под собственной записью в том же потоке — самоподхват')
        if not self._attempt_read(sanity):
            self._wait(sanity, quantum, lambda timeout: self._poll(self._attempt_read, timeout, sanity),
                       what='захват на чтение')
        self._thread.reads = self._reads() + 1
        self._on_acquired(settings.debug_mode())

    def try_acquire_read(self):
        if self._writing():
            return False
        if self._attempt_read(self._mutex_sanity):
            self._thread.reads = self._reads() + 1
            self._on_acquired(settings.debug_mode())
            return True
        return False

    def release_read(self):
        if self._reads() <= 0:
            raise RuntimeError(f'release_read «{self._name}»: этот поток чтения не держит')
        me = self._world.pid()
        self._thread.reads = self._reads() - 1
        with self._mutex.held(self._mutex_sanity):
            index = self._find_slot(self._readers_at, self._layout.readers, me, self._reader_hint)
            pid, held, heartbeat, token = self._slot(self._readers_at, index) if index >= 0 else (0, 0, 0.0, 0)
            lost = pid != me or held <= 0
            if not lost:
                if held == 1:
                    self._set_slot(self._readers_at, index, 0, 0, 0.0)
                else:
                    self._set_slot(self._readers_at, index, me, held - 1, heartbeat, token)
                self._set_q(_READERS_TOTAL, self._get_q(_READERS_TOTAL) - 1)
        self._on_released()
        self._wake_local()
        if lost:
            raise LockLostError(f'«{self._name}»: слот читателя процесса {me} выметен, пока он держал чтение '
                                f'(его сочли мёртвым — pid или жетон старта не совпали)')

    def reading(self, sanity, quantum=None):
        return _Held(self, sanity, quantum, self.acquire_read, self.release_read)

    # --- write ---

    def _register_waiting(self, sanity, delta):
        me = self._world.pid()
        with self._mutex.held(sanity):
            now = self._world.monotonic()
            index = self._find_slot(self._writers_at, self._layout.writers, me, self._waiter_hint)
            if index < 0:
                raise RuntimeError(f'«{self._name}»: все {self._layout.writers} слотов ожидающих писателей заняты')
            pid, held, _, _ = self._slot(self._writers_at, index)
            held = (held if pid == me else 0) + delta
            if held > 0:
                self._set_slot(self._writers_at, index, me, held, now, self._my_token())
            else:
                self._set_slot(self._writers_at, index, 0, 0, 0.0)
            self._set_q(_WAITING_TOTAL, max(0, self._get_q(_WAITING_TOTAL) + delta))
            self._waiter_hint = index
        if delta < 0:
            self._wake_local()                                 # читатели процесса ждали, пока писатель в очереди

    def _attempt_write(self, sanity):
        me = self._world.pid()
        notes = []
        try:
            with self._mutex.held(sanity):
                now = self._world.monotonic()
                head = self._head()
                writer = self._writer_state(head, now, notes)
                if writer > 0:
                    self._touch_waiting(me, now)
                    return False
                if writer == 0:
                    if head[4] > 0 and self._sweep_slots(self._readers_at, self._layout.readers, _READERS_TOTAL, now,
                                                         notes) > 0:
                        self._touch_waiting(me, now)
                        return False
                    epoch = head[6] + 1
                    _HEAD.pack_into(self._buf, self._at, me, threading.get_ident(), now, epoch,
                                    self._get_q(_READERS_TOTAL), self._get_q(_WAITING_TOTAL), epoch, self._my_token())
                    self._thread.epoch = epoch
                    return True
        finally:
            self._report(notes)
        raise self._dead_writer(-writer, 'захват на запись')

    def _touch_waiting(self, me, now):
        index = self._find_slot(self._writers_at, self._layout.writers, me, self._waiter_hint)
        if index >= 0 and self._slot(self._writers_at, index)[0] == me:
            _d.pack_into(self._buf, self._writers_at + index * _SLOT + _S_HB, now)

    def acquire_write(self, sanity, quantum=None):
        validate_sanity(sanity)
        if self._reads() > 0:
            raise LockUpgradeError(f'upgrade read→write «{self._name}» запрещён: поток держит чтение; отпусти чтение '
                                   f'и бери запись сразу (арх 006 §3)')
        if self._writing():
            raise RuntimeError(f'«{self._name}»: повторный захват записи тем же потоком — замок не реентерабелен')
        if not self._attempt_write(sanity):
            self._register_waiting(sanity, +1)
            try:
                self._wait(sanity, quantum, lambda timeout: self._poll(self._attempt_write, timeout, sanity),
                           what='захват на запись')
            finally:
                self._register_waiting(self._mutex_sanity, -1)
        self._on_acquired(settings.debug_mode())

    def try_acquire_write(self):
        if self._reads() > 0 or self._writing():
            return False
        if self._attempt_write(self._mutex_sanity):
            self._on_acquired(settings.debug_mode())
            return True
        return False

    def release_write(self):
        epoch = self._writing()
        if not epoch:
            raise RuntimeError(f'release_write «{self._name}»: этот поток запись не держит')
        self._thread.epoch = 0
        with self._mutex.held(self._mutex_sanity):
            head = self._head()
            owned = head[0] == self._world.pid() and head[1] == threading.get_ident() and head[3] == epoch
            if owned:
                self._clear_writer()
        self._on_released()
        self._wake_local()
        if not owned:
            raise LockLostError(f'«{self._name}»: запись отобрана у потока {threading.get_ident()} процесса '
                                f'{self._world.pid()} — его признали мёртвым по протухшему heartbeat, пока он держал')

    def writing(self, sanity, quantum=None):
        return _Held(self, sanity, quantum, self.acquire_write, self.release_write)

    def write_epoch(self):
        """Эпоха текущего захвата записи этим потоком (0 — не пишет): маркер ограждения публикаций."""
        return self._writing()

    def still_writer(self, epoch):
        """Под служебным замком: этот поток всё ещё писатель с эпохой `epoch` (замок не отобран)."""
        if not epoch:
            return False
        with self._mutex.held(self._mutex_sanity):
            head = self._head()
            return head[0] == self._world.pid() and head[1] == threading.get_ident() and head[3] == epoch

    def refresh(self):
        """Обновить heartbeat своего удержания (долгая работа под замком: копия толстого значения)."""
        me = self._world.pid()
        with self._mutex.held(self._mutex_sanity):
            now = self._world.monotonic()
            if self._writing() and self._get_q(_W_PID) == me:
                _d.pack_into(self._buf, self._at + _W_HB, now)
            if self._reads():
                index = self._find_slot(self._readers_at, self._layout.readers, me, self._reader_hint)
                if index >= 0 and self._slot(self._readers_at, index)[0] == me:
                    _d.pack_into(self._buf, self._readers_at + index * _SLOT + _S_HB, now)

    # --- вопросы и снимки (без гарантий согласованности — диагностика) ---

    def writer_pid(self):
        return self._get_q(_W_PID)

    def reader_pids(self):
        return tuple(pid for pid in (self._slot(self._readers_at, i)[0] for i in range(self._layout.readers)) if pid)

    def sweep_dead(self):
        """Вымести мёртвых держателей; вернуть pid мёртвого писателя (слот стёрт) или 0."""
        with self._mutex.held(self._mutex_sanity):
            now = self._world.monotonic()
            self._sweep_slots(self._readers_at, self._layout.readers, _READERS_TOTAL, now)
            self._sweep_slots(self._writers_at, self._layout.writers, _WAITING_TOTAL, now)
            writer = self._writer_state(self._head(), now)
            return -writer if writer < 0 else 0

    def _holder_info(self):
        writer = self._get_q(_W_PID)
        if writer:
            return f'писатель pid {writer} ({"жив" if self._world.process_alive(writer) else "МЁРТВ"})'
        readers = self.reader_pids()
        return 'читатели pid: ' + ', '.join(map(str, readers)) if readers else None

    def debug_snapshot(self):
        snapshot = super().debug_snapshot()
        head = self._head()
        snapshot.update(writer_pid=head[0], readers=head[4], waiting_writers=head[5], reader_pids=self.reader_pids(),
                        epoch=head[6])
        return snapshot
