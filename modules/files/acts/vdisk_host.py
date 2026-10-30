# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Дверь хоста либы виртуальных дисков `vbdisk` (контракт — `lib/vbdisk/host.py`, `HostMethods`): чем либа касается
мира, когда работает в системе (арх files §12 «Тело акта»: тома живут в карантине, работа с ними — в телах актов).

Файл лежит в папке тел актов модуля — здесь внешний мир разрешён, и только тела актов (`acts/vdisk.py`, тело
затенения) зовут либу: буфер тома через границу акта не проходит (граница клонирует значения), поэтому либа живёт по
эту сторону. Разделяемая память и межпроцессные замки — слоем примитивов `sync` (сегмент по имени, RW-замок держателей
с heartbeat в разделяемой памяти и байтовым замком файла — переживает смерть держателя, находится посторонним
процессом по имени); поточный замок — замок слоя. Ожидание — Правило 3: дедлайн `timeout` секунд по часам мира
(`deadline_sanity`), вечного нет; истёк — `TimeoutError` (либа превращает в `LockError`); мёртвый писатель —
`PreviousWriterDied` либы (замок к этому моменту свободен — так делает слой: `DeadHolderError` ожидающему).

Мир процесса (pid, часы, живость) — `os_world()` слоя: тела актов берут мир ОС, ядра у них нет (шапка
`sync/interprocess.py`)."""
import os
import tempfile
import time

from modules.files.lib.vbdisk import errors as vbdisk_errors
from modules.files.lib.vbdisk import host as vbdisk_host
from sync.base import deadline_sanity
from sync.errors import DeadHolderError, WaitExhaustedError
from sync.locks import Lock
from sync.os_world import os_world
from sync.shared_memory import FileRangeMutex, LockFile, SharedReadWriteLock, SharedRWLockLayout, SharedSegment

#: Префикс имён сегментов и файлов замков системы: имена дисков — от агента, общий префикс не даёт им совпасть с
#: чужими сегментами машины.
PREFIX = 'fmaos-vd-'
#: Слоты держателей RW-замка: читатели — потоки и процессы системы на одном диске, писатели в очереди.
LAYOUT = SharedRWLockLayout(readers=64, writers=16)
#: Квант ожидания замка тома: секции либы — микросекунды-миллисекунды, 20 мс — коридор канона.
QUANTUM = 0.02
#: Индекс байта служебного мьютекса в файле замков (один файл на замок — индекс один).
STATE_MUTEX = 0
#: Потолок ожидания реестра замков процесса, секунды (секции — микросекунды).
REGISTRY_TIMEOUT = 5.0


def _lock_path(name):
    return os.path.join(tempfile.gettempdir(), f'{PREFIX}{name}.lock')


def _wait(acquire, timeout, world, label):
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0:
        raise ValueError(f'{label}: timeout — конечное число секунд > 0, получено {timeout!r}')
    try:
        acquire(deadline_sanity(timeout, world.monotonic), QUANTUM)
    except DeadHolderError as error:
        raise vbdisk_errors.PreviousWriterDied(f'{label}: прошлый писатель умер, не отпустив замок ({error})') \
            from None
    except WaitExhaustedError:
        raise TimeoutError(f'{label}: замок не взят за {timeout} с') from None


class _RWLock:
    """RW-замок тома по имени: блок держателей — в своём маленьком сегменте, служебный мьютекс — байт файла замков."""

    def __init__(self, name, world):
        self._name = name
        self._world = world
        segment_name = f'{PREFIX}{name}.rw'
        try:
            self._segment = SharedSegment.create(segment_name, LAYOUT.size)
            fresh = True
        except FileExistsError:
            self._segment = SharedSegment.attach(segment_name)
            fresh = False
        self._file = LockFile.open(_lock_path(name), create=True)
        mutex = FileRangeMutex(self._file, STATE_MUTEX, name=f'{name}.state')
        self._lock = SharedReadWriteLock(self._segment.buf, 0, mutex, layout=LAYOUT, world=world, name=name)
        if fresh:
            self._lock.initialize()

    def acquire_read(self, timeout):
        _wait(self._lock.acquire_read, timeout, self._world, f'«{self._name}» (чтение)')

    def release_read(self):
        self._lock.release_read()

    def acquire_write(self, timeout):
        _wait(self._lock.acquire_write, timeout, self._world, f'«{self._name}» (запись)')

    def release_write(self):
        self._lock.release_write()

    @property
    def owns_name(self):
        """Сегмент блока держателей создан этим процессом — снять его имя может только он."""
        return self._segment.is_owner

    def close(self):
        """Отключиться от блока держателей и отпустить файл замков: дескриптор закрывает последний пользователь
        файла в процессе — пока он открыт, на Windows файл не удалить и том с тем же именем не поднять."""
        self._segment.close()
        self._file.close()

    def discard(self):
        """Владелец уничтожил диск: имя блока держателей и файл замков больше не нужны."""
        if self._segment.is_owner:
            self._segment.unlink()
        try:
            os.remove(_lock_path(self._name))
        except FileNotFoundError:
            pass
        except PermissionError:
            # Windows: файл ещё открыт живой ручкой тома в этом процессе (её операции либа закончит `VolumeGone`).
            # Файл остаётся во временной папке пустым: следующий замок с этим именем откроет его заново.
            pass


class _ThreadLock:
    def __init__(self, world):
        self._world = world
        self._lock = Lock('vbdisk.thread', floor_check=False)

    def acquire(self, timeout):
        _wait(self._lock.acquire, timeout, self._world, 'замок процесса vbdisk')

    def release(self):
        self._lock.release()


class _SharedLock:
    """Общий на процесс RW-замок тома и число ручек на нём."""

    __slots__ = ('name', 'lock', 'users')

    def __init__(self, name, lock):
        self.name = name
        self.lock = lock
        self.users = 0


class _RWLockHandle:
    """Ручка замка тома, которую получает либа: у каждого объекта диска своя, замок по имени — общий на процесс и
    закрывается с последней ручкой. Отцепившийся объект (подключение к диску) не ломает замок соседнему объекту того же
    диска в этом процессе (отчёт поставки vbdisk 0.14 §5)."""

    def __init__(self, shared, host):
        self._shared = shared
        self._host = host
        self._closed = False

    def acquire_read(self, timeout):
        self._shared.lock.acquire_read(timeout)

    def release_read(self):
        self._shared.lock.release_read()

    def acquire_write(self, timeout):
        self._shared.lock.acquire_write(timeout)

    def release_write(self):
        self._shared.lock.release_write()

    def close(self):
        if not self._closed:
            self._closed = True
            self._host._release_lock(self._shared)


class SystemHost:
    """Дверь хоста vbdisk в системе: сегменты и замки — слоем `sync`, случайность и время — ОС (тело акта)."""

    def __init__(self):
        # Реестры сегментов — словари с атомарными операциями (`pop`, присваивание по ключу): секций нет. Реестр
        # замков — с числом ручек, поэтому под замком слоя (секции — микросекунды).
        self._world = os_world()
        self._segments = {}              # id(buffer) → сегмент
        self._owned = {}                 # имя → сегмент-владелец (для segment_unlink)
        self._locks = {}                 # имя → _SharedLock
        self._retired = {}               # имя → закрытый _RWLock, чьё имя ещё снимет discard (сегмент создан здесь)
        self._registry = Lock('vbdisk.locks', floor_check=False)

    def _registry_held(self):
        return self._registry.held(deadline_sanity(REGISTRY_TIMEOUT, self._world.monotonic), QUANTUM)

    # --- разделяемая память ---

    def _keep(self, segment):
        buffer = segment.buf
        self._segments[id(buffer)] = segment
        if segment.is_owner:
            self._owned[segment.name] = segment
        return buffer

    def segment_create(self, name, size):
        return self._keep(SharedSegment.create(f'{PREFIX}{name}', size))

    def segment_attach(self, name, size=None):
        return self._keep(SharedSegment.attach(f'{PREFIX}{name}'))

    def segment_close(self, buffer):
        segment = self._segments.pop(id(buffer), None)
        if segment is not None:
            segment.close()

    def segment_unlink(self, name):
        segment = self._owned.pop(f'{PREFIX}{name}', None)
        if segment is None:
            # Так и задумано (решение владельца 23.10): хозяин диска — процесс, который его создал; другие процессы
            # читают и пишут, но снести диск не могут. Передача роли владельца (vbdisk 0.14) системой не используется.
            raise PermissionError(f'segment {name!r} was not created by this process; removing it here is not '
                                  f'supported yet')
        segment.unlink()

    # --- замки ---

    def make_rw_lock(self, name):
        with self._registry_held():
            shared = self._locks.get(name)
            if shared is None:
                shared = self._locks[name] = _SharedLock(name, _RWLock(name, self._world))
            shared.users += 1
        return _RWLockHandle(shared, self)

    def _release_lock(self, shared):
        with self._registry_held():
            shared.users -= 1
            if shared.users:
                return
            if self._locks.get(shared.name) is shared:
                del self._locks[shared.name]
                if shared.lock.owns_name:
                    self._retired[shared.name] = shared.lock     # либа закрывает ручки раньше, чем зовёт discard
        shared.lock.close()

    def discard_rw_lock(self, name):
        """Владелец уничтожил диск: имя замка свободно (новый диск с тем же именем получит новый замок); ручки, что
        ещё живы в процессе, держат прежний до своего закрытия — их операции либа сама закончит `VolumeGone`."""
        with self._registry_held():
            shared = self._locks.pop(name, None)
            retired = self._retired.pop(name, None)
        for lock in (shared.lock if shared is not None else None, retired):
            if lock is not None:
                lock.discard()

    def make_thread_lock(self):
        return _ThreadLock(self._world)

    # --- память ОС ---

    def memory_lock(self, buffer):
        return False, 'mlock не используется системой: память тома может уйти в своп'

    def memory_unlock(self, buffer):
        return None

    def ram_available(self):
        return _meminfo('MemAvailable')

    def ram_total(self):
        return _meminfo('MemTotal')

    # --- случайность и время ---

    def random_bytes(self, n):
        return os.urandom(n)

    def now_unix(self):
        return time.time()


def _meminfo(field):
    """Строка `/proc/meminfo` в байтах (Linux) или `None` — неизвестно (другие ОС: либа работает без оценки)."""
    try:
        with open('/proc/meminfo', encoding='ascii') as handle:
            for line in handle:
                if line.startswith(field + ':'):
                    return int(line.split()[1]) * 1024
    except OSError:
        return None
    return None


_INSTALLED = {}


def install():
    """Подставить дверь системы либе — один раз на процесс: победитель гонки потоков один (`setdefault`), повтор
    `set_host` той же дверью — без эффекта. До первого диска: дверь по умолчанию либы не создаётся никогда."""
    vbdisk_host.set_host(_INSTALLED.setdefault('host', SystemHost()))
