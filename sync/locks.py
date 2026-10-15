# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Замки поточного этажа: `Lock`, `RLock`, `Monitor`, `ReadWriteLock`, `Semaphore` (арх 006 §3; навык §5.2).

Все — Slim по построению и с Правилом 3 (база `WaitablePrimitive`); держатель пишется в тот же миг,
что и захват; отладочный режим трёх уровней; участвуют в иерархии захвата и графе ожидания.

Многопоточность (шапка по концепту 006): поля «кто держит» читаются диагностикой БЕЗ замка и потому
трактуются как «без гарантий»; логика (`release` не владельцем, `wait` без замка) проверяется по
`threading.get_ident()` — это точное знание о себе, а не о чужом потоке. `ReadWriteLock` и `Monitor`
написаны на `threading.Condition`/`Lock` руками: у stdlib нет ни RW-замка, ни монитора с
реентерабельным `wait` по Правилу 3 (`Condition.wait` переберёт замок ВЕЧНО — это и есть то, чего в
системе не существует).
"""
import collections
import threading
import time

from sync import debug, settings
from sync.base import LEVEL_DEFAULT, WaitablePrimitive, resolve_quantum, validate_sanity
from sync.errors import LockUpgradeError, SemaphoreOverflowError

_get_ident = threading.get_ident


class _Held:
    """Контекстный менеджер `with lock.held(sanity, quantum)` — захват на входе, `release` на выходе."""

    __slots__ = ('_lock', '_sanity', '_quantum', '_acquire', '_release')

    def __init__(self, lock, sanity, quantum, acquire, release):
        self._lock = lock
        self._sanity = sanity
        self._quantum = quantum
        self._acquire = acquire
        self._release = release

    def __enter__(self):
        self._acquire(self._sanity, self._quantum)
        return self._lock

    def __exit__(self, *exc):
        self._release()
        return False


def _wait_condition(condition, predicate, timeout):
    """Под уже взятым `condition`: дождаться предиката не дольше `timeout` (0 — проверить один раз)."""
    if predicate():
        return True
    if timeout <= 0:
        return False
    stop_at = time.monotonic() + timeout
    while True:
        remaining = stop_at - time.monotonic()
        if remaining <= 0:
            return predicate()
        condition.wait(remaining)
        if predicate():
            return True


class Lock(WaitablePrimitive):
    """Нереентерабельный замок поверх `threading.Lock` с учётом держателя."""

    kind = 'Lock'
    is_lock = True

    def __init__(self, name=None, *, level=LEVEL_DEFAULT, spin=None, quantum=None, floor_check=True):
        super().__init__(name, level=level, spin=spin, quantum=quantum, floor_check=floor_check)
        self._lock = threading.Lock()
        self._owner = 0
        self._owner_thread = None

    def _try_once(self, timeout):
        acquired = self._lock.acquire(timeout=timeout) if timeout > 0 else self._lock.acquire(blocking=False)
        if acquired:
            self._owner = _get_ident()
            self._owner_thread = threading.current_thread()
        return acquired

    def _holders_alive(self):
        # Ссылка на держателя читается раньше вопроса о живости: в этом окне держатель может отпустить замок и
        # завершиться, а замок — перейти к живому потоку. Мёртвый поток отпустить замок не может, поэтому «мёртв»
        # — правда, только если он и сейчас записан держателем (находка 3.13t отчёта 1.15з).
        thread = self._owner_thread
        return thread is None or thread.is_alive() or self._owner_thread is not thread

    def _holder_info(self):
        owner = self._owner
        return _label_of(owner) if owner else None

    def _holder_threads(self):
        owner = self._owner
        return (owner,) if owner else ()

    def acquire(self, sanity, quantum=None):
        validate_sanity(sanity)
        mode = settings.current().debug
        self._before_acquire(mode)
        if not self._try_once(0):
            self._wait(sanity, quantum, self._try_once)
        self._on_acquired(mode)

    def try_acquire(self):
        mode = settings.current().debug
        self._before_acquire(mode)
        if self._try_once(0):
            self._on_acquired(mode)
            return True
        return False

    def release(self):
        if self._owner != _get_ident():
            raise RuntimeError(f'release «{self._name}» не владельцем: держит {self._holder_info()}, '
                               f'отпускает {_label_of(_get_ident())}')
        self._owner = 0
        self._owner_thread = None
        self._on_released()
        self._lock.release()

    def held(self, sanity, quantum=None):
        return _Held(self, sanity, quantum, self.acquire, self.release)

    def is_held(self):
        return self._owner != 0

    def is_held_by_current_thread(self):
        return self._owner == _get_ident()

    def debug_snapshot(self):
        snapshot = super().debug_snapshot()
        snapshot['locked'] = self._lock.locked()
        return snapshot


class RLock(WaitablePrimitive):
    """Реентерабельный замок: тот же поток входит повторно; отвечает «взят ли мною» (нужно `KernelLock`)."""

    kind = 'RLock'
    is_lock = True

    def __init__(self, name=None, *, level=LEVEL_DEFAULT, spin=None, quantum=None, floor_check=True):
        super().__init__(name, level=level, spin=spin, quantum=quantum, floor_check=floor_check)
        self._lock = threading.RLock()
        self._owner = 0
        self._owner_thread = None
        self._depth = 0

    def _try_once(self, timeout):
        acquired = self._lock.acquire(timeout=timeout) if timeout > 0 else self._lock.acquire(blocking=False)
        if acquired:
            self._owner = _get_ident()
            self._owner_thread = threading.current_thread()
            self._depth += 1
        return acquired

    def _holders_alive(self):
        # Ссылка на держателя читается раньше вопроса о живости: в этом окне держатель может отпустить замок и
        # завершиться, а замок — перейти к живому потоку. Мёртвый поток отпустить замок не может, поэтому «мёртв»
        # — правда, только если он и сейчас записан держателем (находка 3.13t отчёта 1.15з).
        thread = self._owner_thread
        return thread is None or thread.is_alive() or self._owner_thread is not thread

    def _holder_info(self):
        owner = self._owner
        return f'{_label_of(owner)} (глубина {self._depth})' if owner else None

    def _holder_threads(self):
        owner = self._owner
        return (owner,) if owner else ()

    def _reenter(self):
        """Повторный вход владельца: без ожидания, без сторожа иерархии и отладочного стека.

        Повторный вход в тот же замок нарушить иерархию не может по построению (арх 006: «сторож ловит
        нарушение ИЕРАРХИИ захвата, а не повторный вход»), а запись в отладочный стек делается один раз —
        на внешнем захвате. Это горячий путь каскада «атомарная операция → обработчик → атомарная операция».
        """
        self._lock.acquire()
        self._depth += 1

    def acquire(self, sanity, quantum=None):
        validate_sanity(sanity)
        if self._owner == _get_ident():
            self._reenter()
            return
        mode = settings.current().debug
        self._before_acquire(mode)
        if not self._try_once(0):
            self._wait(sanity, quantum, self._try_once)
        self._on_acquired(mode)

    def try_acquire(self):
        if self._owner == _get_ident():
            self._reenter()
            return True
        mode = settings.current().debug
        self._before_acquire(mode)
        if self._try_once(0):
            self._on_acquired(mode)
            return True
        return False

    def release(self):
        if self._owner != _get_ident():
            raise RuntimeError(f'release «{self._name}» не владельцем: держит {self._holder_info()}, '
                               f'отпускает {_label_of(_get_ident())}')
        self._depth -= 1
        if self._depth == 0:
            self._owner = 0
            self._owner_thread = None
            self._on_released()          # парно внешнему захвату: отладочный стек — один пуш, один поп
        self._lock.release()

    def held(self, sanity, quantum=None):
        return _Held(self, sanity, quantum, self.acquire, self.release)

    def is_held(self):
        return self._owner != 0

    def is_held_by_current_thread(self):
        return self._owner == _get_ident()

    @property
    def depth(self):
        return self._depth if self._owner == _get_ident() else 0

    def debug_snapshot(self):
        snapshot = super().debug_snapshot()
        snapshot['depth'] = self._depth
        return snapshot


class Monitor(RLock):
    """Реентерабельный замок + `wait(sanity, quantum)` / `pulse()` / `pulse_all()` (C# `Monitor`).

    `wait` отпускает ВСЕ уровни входа, ждёт пульса по Правилу 3 и берёт замок обратно тем же Правилом
    3 с тем же `sanity`: вечного «переберу замок когда-нибудь» (как у `Condition.wait`) нет.
    """

    kind = 'Monitor'

    def __init__(self, name=None, *, level=LEVEL_DEFAULT, spin=None, quantum=None, floor_check=True):
        super().__init__(name, level=level, spin=spin, quantum=quantum, floor_check=floor_check)
        #: Ожидающие пульса: по замку-«билету» на каждого (взят при входе, отпускается пульсом) — тот же
        #: приём, что у `threading.Condition`, но ожидание билета и перезахват — по Правилу 3.
        self._waiters = collections.deque()

    def _require_owner(self, what):
        if self._owner != _get_ident():
            raise RuntimeError(f'{what} «{self._name}» без удержания замка: держит {self._holder_info()}, '
                               f'зовёт {_label_of(_get_ident())}')

    def wait(self, sanity, quantum=None):
        """Отпустить замок, дождаться `pulse`/`pulse_all` (Правило 3), взять замок обратно."""
        validate_sanity(sanity)
        self._require_owner('wait')
        ticket = threading.Lock()
        ticket.acquire()
        self._waiters.append(ticket)
        depth = self._depth
        self._depth = 0
        self._owner = 0
        self._owner_thread = None
        for _ in range(depth):
            self._lock.release()
        pulsed = False
        try:
            self._wait(sanity, quantum, lambda t: ticket.acquire(timeout=t) if t > 0 else ticket.acquire(blocking=False),
                       what='ожидание пульса', graph=False)
            pulsed = True
        finally:
            if not pulsed:
                try:
                    self._waiters.remove(ticket)
                except ValueError:
                    pass
            self._reacquire(sanity, quantum, depth)

    def _reacquire(self, sanity, quantum, depth):
        def once(timeout):
            acquired = self._lock.acquire(timeout=timeout) if timeout > 0 else self._lock.acquire(blocking=False)
            if acquired:
                self._owner = _get_ident()
                self._owner_thread = threading.current_thread()
                self._depth = 1
            return acquired

        if not once(0):
            self._wait(sanity, quantum, once, what='перезахват после wait')
        for _ in range(depth - 1):
            self._lock.acquire()          # реентерабельный вход владельца — мгновенный, ожидания нет
        self._depth = depth

    def pulse(self):
        """Разбудить одного ожидающего (в порядке очереди)."""
        self._require_owner('pulse')
        if self._waiters:
            self._waiters.popleft().release()

    def pulse_all(self):
        """Разбудить всех ожидающих."""
        self._require_owner('pulse_all')
        while self._waiters:
            self._waiters.popleft().release()

    def debug_snapshot(self):
        snapshot = super().debug_snapshot()
        snapshot['pulse_waiters'] = len(self._waiters)
        return snapshot


class ReadWriteLock(WaitablePrimitive):
    """Много читателей / один писатель; предпочтение писателя по фазам; без upgrade; реентерабелен по потоку.

    Писатель может входить в read (он и так один); читатель, просящий write, — `LockUpgradeError`.

    Порядок фазовый (вердикт архитектора к находке гейта 1.16): новый читатель при ждущем писателе ждёт — поток
    читателей не морит писателя голодом; читатели, ждавшие во время записи, впускаются все разом сразу за ней — даже если
    за это время пришёл писатель, — и писатель ждёт, пока впущенная фаза выйдет. Так ни писатели не морят читателей, ни
    проснувшиеся читатели не засыпают обратно из-за писателя, пришедшего после их пробуждения (стадо: 65 пробуждений на
    операцию при 1000 потоках на 3.13t).
    """

    kind = 'ReadWriteLock'
    is_lock = True

    def __init__(self, name=None, *, level=LEVEL_DEFAULT, spin=None, quantum=None, floor_check=True):
        super().__init__(name, level=level, spin=spin, quantum=quantum, floor_check=floor_check)
        # Один внутренний замок состояния и два условия на нём: читатели ждут на `_condition`, писатели — на своём
        # `_writer_turn`. Отпускание будит тех, кто может войти, а не всё стадо (находка гейта 1.16 на 3.13t: с одним
        # условием и `notify_all` — 60 пробуждений на операцию при 100 писателях).
        state = threading.Lock()
        self._condition = threading.Condition(state)
        self._writer_turn = threading.Condition(state)
        self._writer = 0
        self._writer_thread = None
        self._write_depth = 0
        self._readers = {}          # ident → глубина
        self._reader_threads = {}   # ident → объект потока (живость держателя за O(1))
        self._writers_waiting = 0
        self._readers_waiting = set()   # читатели, стоящие в ожидании
        self._admitted = set()          # впущенная фаза: ждали во время записи, ещё не вошли

    # --- состояние (под self._condition) ---

    def _can_read(self, me):
        return (me in self._readers or me == self._writer
                or (self._writer == 0 and (me in self._admitted or self._writers_waiting == 0)))

    def _can_write(self, me):
        return me == self._writer or (self._writer == 0 and not self._readers and not self._admitted)

    def _offer_to_writer_locked(self):
        """Под `_condition`: замок свободен от читателей и впущенной фазы — войти может один ждущий писатель."""
        if self._writers_waiting and self._writer == 0 and not self._readers and not self._admitted:
            self._writer_turn.notify()

    def _enter_read(self, me):
        self._admitted.discard(me)
        depth = self._readers.get(me, 0)
        if not depth:
            self._reader_threads[me] = threading.current_thread()
        self._readers[me] = depth + 1

    def _enter_write(self, me):
        self._writer = me
        self._writer_thread = threading.current_thread()
        self._write_depth += 1

    def _holders_alive(self):
        # Снимок держателей — под замком состояния: словари читателей мутируют параллельно, а обход словаря
        # мимо замка на свободно-поточной сборке рвётся («dictionary changed size during iteration» — CI 3.13t,
        # стресс лент 1.7). Секция — наносекунды, ожиданий под ней нет.
        with self._condition:
            writer = self._writer_thread
            readers = tuple(self._reader_threads.values())
        dead = [thread for thread in (writer, *readers) if thread is not None and not thread.is_alive()]
        if not dead:
            return True
        # Между снимком и вопросом о живости держатель мог отпустить замок и завершиться. Мёртвый поток отпустить
        # замок не может, поэтому «мёртв» — правда, только если он и сейчас записан держателем (находка 3.13t
        # отчёта 1.15з).
        with self._condition:
            holders = (self._writer_thread, *self._reader_threads.values())
        return not any(thread is holder for thread in dead for holder in holders)

    def _try_read_once(self, timeout):
        me = _get_ident()
        with self._condition:
            if _wait_condition(self._condition, lambda: self._can_read(me), timeout):
                self._enter_read(me)
                return True
            return False

    def _try_write_once(self, timeout):
        me = _get_ident()
        with self._condition:
            if _wait_condition(self._writer_turn, lambda: self._can_write(me), timeout):
                self._enter_write(me)
                return True
            return False

    def _holder_info(self):
        with self._condition:
            return self._holder_info_locked()

    def _holder_info_locked(self):
        """То же под уже взятым `_condition` (он нереентерабельный — из-под него зовётся только эта форма)."""
        writer, depth, readers = self._writer, self._write_depth, tuple(self._readers)
        if writer:
            return f'писатель {_label_of(writer)} (глубина {depth})'
        if readers:
            return f'читатели ({len(readers)}): ' + ', '.join(_label_of(ident) for ident in readers)
        return None

    def _holder_threads(self):
        with self._condition:
            writer, readers = self._writer, tuple(self._readers)
        return ((writer,) if writer else ()) + readers

    # --- read ---

    def acquire_read(self, sanity, quantum=None):
        validate_sanity(sanity)
        mode = settings.current().debug
        self._before_acquire(mode)
        me = _get_ident()
        with self._condition:
            if self._can_read(me):
                self._enter_read(me)
                self._on_acquired(mode)
                return
            self._readers_waiting.add(me)
        try:
            self._wait(sanity, quantum, self._try_read_once, what='захват на чтение', undo=self.release_read)
        finally:
            with self._condition:
                self._readers_waiting.discard(me)
                if me in self._admitted:
                    # Впущенный, но так и не вошедший (ожидание исчерпано, отравлено): его место в фазе снято, иначе
                    # писатель ждал бы призрака вечно.
                    self._admitted.discard(me)
                    self._offer_to_writer_locked()
        self._on_acquired(mode)

    def try_acquire_read(self):
        mode = settings.current().debug
        self._before_acquire(mode)
        if self._try_read_once(0):
            self._on_acquired(mode)
            return True
        return False

    def release_read(self):
        me = _get_ident()
        with self._condition:
            depth = self._readers.get(me)
            if not depth:
                raise RuntimeError(f'release_read «{self._name}» потоком, не держащим read: {_label_of(me)}')
            if depth == 1:
                del self._readers[me]
                self._reader_threads.pop(me, None)
                self._offer_to_writer_locked()          # вышел последний читатель фазы — войти может один писатель
            else:
                self._readers[me] = depth - 1
        self._on_released()

    def read_held(self, sanity, quantum=None):
        return _Held(self, sanity, quantum, self.acquire_read, self.release_read)

    # --- write ---

    def _refuse_upgrade(self, me):
        if me != self._writer and me in self._readers:
            raise LockUpgradeError(
                f'upgrade read→write «{self._name}» запрещён: поток {_label_of(me)} держит read; '
                f'отпусти read и бери write сразу (арх 006 §3)')

    def acquire_write(self, sanity, quantum=None):
        validate_sanity(sanity)
        mode = settings.current().debug
        self._before_acquire(mode)
        me = _get_ident()
        with self._condition:
            self._refuse_upgrade(me)
            if self._can_write(me):
                self._enter_write(me)
                self._on_acquired(mode)
                return
            self._writers_waiting += 1
        try:
            self._wait(sanity, quantum, self._try_write_once, what='захват на запись', undo=self.release_write)
        finally:
            with self._condition:
                self._writers_waiting -= 1
                if self._writer == 0:
                    # Писатель не вошёл (ожидание исчерпано, отравлено), и замок не у писателя: его место в очереди
                    # снято — читатели, которых держало предпочтение писателя, или следующий писатель могут войти.
                    # Вошедшему (и при чужом писателе) будить некого.
                    if not self._writers_waiting and self._readers_waiting:
                        self._condition.notify_all()
                    else:
                        self._offer_to_writer_locked()
        self._on_acquired(mode)

    def try_acquire_write(self):
        mode = settings.current().debug
        self._before_acquire(mode)
        me = _get_ident()
        with self._condition:
            self._refuse_upgrade(me)
            if self._can_write(me):
                self._enter_write(me)
                self._on_acquired(mode)
                return True
            return False

    def release_write(self):
        me = _get_ident()
        with self._condition:
            if self._writer != me:
                raise RuntimeError(f'release_write «{self._name}» не писателем: держит {self._holder_info_locked()}, '
                                   f'отпускает {_label_of(me)}')
            self._write_depth -= 1
            if self._write_depth == 0:
                self._writer = 0
                self._writer_thread = None
                if self._readers_waiting:
                    # Конец записи — фаза читателей: все, кто ждал, впускаются разом, пришедший за это время писатель
                    # ждёт их выхода.
                    self._admitted.update(self._readers_waiting)
                    self._condition.notify_all()
                else:
                    self._offer_to_writer_locked()
        self._on_released()

    def write_held(self, sanity, quantum=None):
        return _Held(self, sanity, quantum, self.acquire_write, self.release_write)

    # --- вопросы ---

    def is_write_held_by_current_thread(self):
        return self._writer == _get_ident()

    def is_read_held_by_current_thread(self):
        return _get_ident() in self._readers

    def debug_snapshot(self):
        snapshot = super().debug_snapshot()
        writer = self._writer
        snapshot['writer'] = _label_of(writer) if writer else None
        snapshot['readers'] = len(self._readers)
        snapshot['writers_waiting'] = self._writers_waiting
        snapshot['readers_waiting'] = len(self._readers_waiting)
        return snapshot


class Semaphore(WaitablePrimitive):
    """Bounded-семафор: `release` сверх начального счётчика — `SemaphoreOverflowError`."""

    kind = 'Semaphore'

    def __init__(self, count, name=None, *, spin=None, quantum=None):
        if not isinstance(count, int) or count < 1:
            raise ValueError(f'счётчик семафора — целое ≥ 1, получено {count!r}')
        super().__init__(name, spin=spin, quantum=quantum)
        self._semaphore = threading.BoundedSemaphore(count)
        self._count = count
        self._held = 0

    def _try_once(self, timeout):
        acquired = (self._semaphore.acquire(timeout=timeout) if timeout > 0
                    else self._semaphore.acquire(blocking=False))
        if acquired:
            self._held += 1
        return acquired

    def _holder_info(self):
        return f'занято {self._held} из {self._count}' if self._held else None

    def acquire(self, sanity, quantum=None):
        validate_sanity(sanity)
        if not self._try_once(0):
            self._wait(sanity, quantum, self._try_once)
        self._on_acquired(settings.current().debug)

    def try_acquire(self):
        if self._try_once(0):
            self._on_acquired(settings.current().debug)
            return True
        return False

    def release(self):
        try:
            self._semaphore.release()
        except ValueError:
            raise SemaphoreOverflowError(
                f'release «{self._name}» сверх начального счётчика {self._count}: баг парности acquire/release') from None
        self._held -= 1

    def held(self, sanity, quantum=None):
        return _Held(self, sanity, quantum, self.acquire, self.release)

    @property
    def count(self):
        return self._count


def _label_of(ident):
    return debug.thread_label(ident)
