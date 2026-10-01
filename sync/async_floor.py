# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Асинхронный этаж: зеркальные классы для корутин с теми же сигнатурами ожидания (арх 006 §3; навык §5.3).

`AsyncLock`, `AsyncRLock`, `AsyncMonitor`, `AsyncReadWriteLock`, `AsyncManualResetEvent`,
`AsyncAutoResetEvent`, `AsyncSemaphore`, `AsyncQueue`: `await acquire(sanity, quantum)`, вечного
`await lock.acquire()` нет. Написаны на futures event loop'а руками, а не поверх `asyncio.Lock` и
прочих: у stdlib-примитивов нет ни реентерабельности по задаче, ни монитора с `wait` по Правилу 3,
а `wait_for` с отменой на таймауте — источник гонок «отменили ровно в момент выдачи».

Идентичность держателя — asyncio-задача (`asyncio.current_task()`); все операции однопоточны в
потоке лупа (переключение только на `await`), поэтому состояние не нуждается в замке. Из потока
(не корутины) этаж не зовётся — этажи не смешивают.
"""
import asyncio
import collections

from sync.base import AsyncWaitablePrimitive, _AsyncWaiters, call_in_loop, task_key, task_label, validate_sanity
from sync.errors import LockUpgradeError, SemaphoreOverflowError


def _me():
    task = asyncio.current_task()
    return task if task is not None else _NO_TASK


_NO_TASK = object()


class _AsyncHeld:
    __slots__ = ('_lock', '_sanity', '_quantum', '_acquire', '_release')

    def __init__(self, lock, sanity, quantum, acquire, release):
        self._lock = lock
        self._sanity = sanity
        self._quantum = quantum
        self._acquire = acquire
        self._release = release

    async def __aenter__(self):
        await self._acquire(self._sanity, self._quantum)
        return self._lock

    async def __aexit__(self, *exc):
        self._release()
        return False


class AsyncLock(AsyncWaitablePrimitive):
    kind = 'AsyncLock'
    is_lock = True

    def __init__(self, name=None, *, quantum=None):
        super().__init__(name, quantum=quantum)
        self._owner = None
        self._owner_label = None
        self._waiters = _AsyncWaiters()

    def _take(self):
        self._owner = _me()
        self._owner_label = task_label()

    def _holder_info(self):
        return self._owner_label

    def _holder_threads(self):
        return (('task', id(self._owner)),) if self._owner is not None else ()

    async def _try_once(self, timeout):
        if self._owner is None:
            self._take()
            return True
        if timeout <= 0:
            return False
        await self._waiters.wait(timeout)
        if self._owner is None:
            self._take()
            return True
        return False

    async def acquire(self, sanity, quantum=None):
        validate_sanity(sanity)
        if not await self._try_once(0):
            await self._wait_async(sanity, quantum, self._try_once)
        self._on_acquired()

    def try_acquire(self):
        if self._owner is None:
            self._take()
            self._on_acquired()
            return True
        return False

    def release(self):
        if self._owner is not _me():
            raise RuntimeError(f'release «{self._name}» не владельцем: держит {self._owner_label}, '
                               f'отпускает {task_label()}')
        self._owner = None
        self._owner_label = None
        self._waiters.notify(1)

    def held(self, sanity, quantum=None):
        return _AsyncHeld(self, sanity, quantum, self.acquire, self.release)

    def is_held(self):
        return self._owner is not None

    def is_held_by_current_task(self):
        return self._owner is not None and self._owner is _me()


class AsyncRLock(AsyncWaitablePrimitive):
    kind = 'AsyncRLock'
    is_lock = True

    def __init__(self, name=None, *, quantum=None):
        super().__init__(name, quantum=quantum)
        self._owner = None
        self._owner_label = None
        self._depth = 0
        self._waiters = _AsyncWaiters()

    def _holder_info(self):
        return f'{self._owner_label} (глубина {self._depth})' if self._owner is not None else None

    def _holder_threads(self):
        return (('task', id(self._owner)),) if self._owner is not None else ()

    def _try_take(self):
        me = _me()
        if self._owner is None:
            self._owner = me
            self._owner_label = task_label()
            self._depth = 1
            return True
        if self._owner is me:
            self._depth += 1
            return True
        return False

    async def _try_once(self, timeout):
        if self._try_take():
            return True
        if timeout <= 0:
            return False
        await self._waiters.wait(timeout)
        return self._try_take()

    async def acquire(self, sanity, quantum=None):
        validate_sanity(sanity)
        if not await self._try_once(0):
            await self._wait_async(sanity, quantum, self._try_once)
        self._on_acquired()

    def try_acquire(self):
        if self._try_take():
            self._on_acquired()
            return True
        return False

    def release(self):
        if self._owner is not _me():
            raise RuntimeError(f'release «{self._name}» не владельцем: держит {self._owner_label}, '
                               f'отпускает {task_label()}')
        self._depth -= 1
        if self._depth == 0:
            self._owner = None
            self._owner_label = None
            self._waiters.notify(1)

    def held(self, sanity, quantum=None):
        return _AsyncHeld(self, sanity, quantum, self.acquire, self.release)

    def is_held(self):
        return self._owner is not None

    def is_held_by_current_task(self):
        return self._owner is not None and self._owner is _me()

    @property
    def depth(self):
        return self._depth if self.is_held_by_current_task() else 0

    def debug_snapshot(self):
        snapshot = super().debug_snapshot()
        snapshot['depth'] = self._depth
        return snapshot


class AsyncMonitor(AsyncRLock):
    """Реентерабельный замок + `wait`/`pulse`/`pulse_all` для задач."""

    kind = 'AsyncMonitor'

    def __init__(self, name=None, *, quantum=None):
        super().__init__(name, quantum=quantum)
        self._pulse_waiters = _AsyncWaiters()

    def _require_owner(self, what):
        if self._owner is not _me():
            raise RuntimeError(f'{what} «{self._name}» без удержания замка: держит {self._owner_label}, '
                               f'зовёт {task_label()}')

    async def wait(self, sanity, quantum=None):
        validate_sanity(sanity)
        self._require_owner('wait')
        depth = self._depth
        self._depth = 0
        self._owner = None
        self._owner_label = None
        self._waiters.notify(1)
        try:
            await self._wait_async(sanity, quantum, self._pulse_waiters.wait, what='ожидание пульса', graph=False)
        finally:
            if not await self._try_once(0):
                await self._wait_async(sanity, quantum, self._try_once, what='перезахват после wait')
            self._depth = depth

    def pulse(self):
        self._require_owner('pulse')
        self._pulse_waiters.notify(1)

    def pulse_all(self):
        self._require_owner('pulse_all')
        self._pulse_waiters.notify_all()

    def debug_snapshot(self):
        snapshot = super().debug_snapshot()
        snapshot['waiting'] = len(self._pulse_waiters)
        snapshot['pulse_waiters'] = len(self._pulse_waiters)
        return snapshot


class AsyncReadWriteLock(AsyncWaitablePrimitive):
    """Много читателей / один писатель для задач; предпочтение писателя; без upgrade; реентерабелен."""

    kind = 'AsyncReadWriteLock'
    is_lock = True

    def __init__(self, name=None, *, quantum=None):
        super().__init__(name, quantum=quantum)
        self._writer = None
        self._writer_label = None
        self._write_depth = 0
        self._readers = {}
        self._writers_waiting = 0
        self._waiters = _AsyncWaiters()

    def _can_read(self, me):
        return me in self._readers or me is self._writer or (self._writer is None and self._writers_waiting == 0)

    def _can_write(self, me):
        return me is self._writer or (self._writer is None and not self._readers)

    def _holder_info(self):
        if self._writer is not None:
            return f'писатель {self._writer_label} (глубина {self._write_depth})'
        if self._readers:
            return f'читатели ({len(self._readers)})'
        return None

    def _holder_threads(self):
        keys = [('task', id(task)) for task in self._readers]
        if self._writer is not None:
            keys.append(('task', id(self._writer)))
        return tuple(keys)

    async def _try_read_once(self, timeout):
        me = _me()
        if not self._can_read(me):
            if timeout <= 0:
                return False
            await self._waiters.wait(timeout)
            if not self._can_read(me):
                return False
        self._readers[me] = self._readers.get(me, 0) + 1
        return True

    async def _try_write_once(self, timeout):
        me = _me()
        if not self._can_write(me):
            if timeout <= 0:
                return False
            await self._waiters.wait(timeout)
            if not self._can_write(me):
                return False
        self._writer = me
        self._writer_label = task_label()
        self._write_depth += 1
        return True

    def _refuse_upgrade(self, me):
        if me is not self._writer and me in self._readers:
            raise LockUpgradeError(f'upgrade read→write «{self._name}» запрещён: задача {task_label()} держит read; '
                                   f'отпусти read и бери write сразу (арх 006 §3)')

    async def acquire_read(self, sanity, quantum=None):
        validate_sanity(sanity)
        if not await self._try_read_once(0):
            await self._wait_async(sanity, quantum, self._try_read_once, what='захват на чтение',
                                   undo=self.release_read)
        self._on_acquired()

    def try_acquire_read(self):
        me = _me()
        if self._can_read(me):
            self._readers[me] = self._readers.get(me, 0) + 1
            self._on_acquired()
            return True
        return False

    def release_read(self):
        me = _me()
        depth = self._readers.get(me)
        if not depth:
            raise RuntimeError(f'release_read «{self._name}» задачей, не держащей read: {task_label()}')
        if depth == 1:
            del self._readers[me]
        else:
            self._readers[me] = depth - 1
        self._waiters.notify_all()

    async def acquire_write(self, sanity, quantum=None):
        validate_sanity(sanity)
        me = _me()
        self._refuse_upgrade(me)
        if await self._try_write_once(0):
            self._on_acquired()
            return
        self._writers_waiting += 1
        try:
            await self._wait_async(sanity, quantum, self._try_write_once, what='захват на запись',
                                   undo=self.release_write)
        finally:
            self._writers_waiting -= 1
            self._waiters.notify_all()
        self._on_acquired()

    def try_acquire_write(self):
        me = _me()
        self._refuse_upgrade(me)
        if self._can_write(me):
            self._writer = me
            self._writer_label = task_label()
            self._write_depth += 1
            self._on_acquired()
            return True
        return False

    def release_write(self):
        if self._writer is not _me():
            raise RuntimeError(f'release_write «{self._name}» не писателем: держит {self._writer_label}, '
                               f'отпускает {task_label()}')
        self._write_depth -= 1
        if self._write_depth == 0:
            self._writer = None
            self._writer_label = None
        self._waiters.notify_all()

    def read_held(self, sanity, quantum=None):
        return _AsyncHeld(self, sanity, quantum, self.acquire_read, self.release_read)

    def write_held(self, sanity, quantum=None):
        return _AsyncHeld(self, sanity, quantum, self.acquire_write, self.release_write)

    def is_write_held_by_current_task(self):
        return self._writer is not None and self._writer is _me()

    def is_read_held_by_current_task(self):
        return _me() in self._readers

    def debug_snapshot(self):
        snapshot = super().debug_snapshot()
        snapshot['writer'] = self._writer_label
        snapshot['readers'] = len(self._readers)
        snapshot['writers_waiting'] = self._writers_waiting
        return snapshot


class AsyncManualResetEvent(AsyncWaitablePrimitive):
    kind = 'AsyncManualResetEvent'

    def __init__(self, name=None, *, quantum=None):
        super().__init__(name, quantum=quantum)
        self._set = False
        self._waiters = _AsyncWaiters()

    async def _try_once(self, timeout):
        if self._set:
            return True
        if timeout <= 0:
            return False
        await self._waiters.wait(timeout)
        return self._set

    async def wait(self, sanity, quantum=None):
        validate_sanity(sanity)
        if not self._set:
            await self._wait_async(sanity, quantum, self._try_once, what='ожидание события')

    def try_wait(self):
        return self._set

    async def try_wait_for(self, timeout):
        """Одна попытка дождаться сигнала не дольше `timeout` секунд (одна ступень Правила 3 наружу, как у
        `AsyncAutoResetEvent`): `True` — событие взведено."""
        if not isinstance(timeout, (int, float)) or timeout < 0:
            raise ValueError(f'timeout — неотрицательные секунды, получено {timeout!r}')
        return await self._try_once(timeout)

    def set(self):
        self._set = True
        self._waiters.notify_all()

    def set_from_thread(self, loop):
        """Взвести из любого потока: исполняется в потоке `loop` (`call_in_loop`); `False` — цикл закрыт."""
        return call_in_loop(loop, self.set)

    def clear(self):
        self._set = False

    def is_set(self):
        return self._set

    def debug_snapshot(self):
        snapshot = super().debug_snapshot()
        snapshot['is_set'] = self._set
        return snapshot


class AsyncAutoResetEvent(AsyncWaitablePrimitive):
    kind = 'AsyncAutoResetEvent'

    def __init__(self, name=None, *, quantum=None):
        super().__init__(name, quantum=quantum)
        self._signaled = False
        self._waiters = _AsyncWaiters()

    def _consume(self):
        if self._signaled:
            self._signaled = False
            return True
        return False

    async def _try_once(self, timeout):
        if self._consume():
            return True
        if timeout <= 0:
            return False
        # Разбудили — значит `set` отдал сигнал именно нам (hand-off), флаг не трогаем.
        return await self._waiters.wait(timeout)

    async def wait(self, sanity, quantum=None):
        validate_sanity(sanity)
        if not self._consume():
            await self._wait_async(sanity, quantum, self._try_once, what='ожидание события')

    def try_wait(self):
        return self._consume()

    async def try_wait_for(self, timeout):
        """Одна попытка дождаться сигнала не дольше `timeout` секунд: `True` — сигнал получен и потреблён.

        Это одна ступень Правила 3, отданная наружу (аналог `AutoResetEvent.WaitOne(timeout)` в C#): цикл
        квантов и проверку «ждать ли дальше» делает вызывающий — так устроен `AsyncPeriodicTimer`
        (`sync/timers.py`), которому между квантами нужно спрашивать не «жив ли держатель», а «не пора ли»."""
        if not isinstance(timeout, (int, float)) or timeout < 0:
            raise ValueError(f'timeout — неотрицательные секунды, получено {timeout!r}')
        return await self._try_once(timeout)

    def set(self):
        """Разбудить ровно одну ожидающую задачу (hand-off); без ожидающих — запомнить один сигнал."""
        if not self._waiters.notify(1):
            self._signaled = True

    def set_from_thread(self, loop):
        """Взвести из любого потока: исполняется в потоке `loop` (`call_in_loop`); `False` — цикл закрыт."""
        return call_in_loop(loop, self.set)

    def debug_snapshot(self):
        snapshot = super().debug_snapshot()
        snapshot['is_set'] = self._signaled
        return snapshot


class AsyncSemaphore(AsyncWaitablePrimitive):
    kind = 'AsyncSemaphore'

    def __init__(self, count, name=None, *, quantum=None):
        if not isinstance(count, int) or count < 1:
            raise ValueError(f'счётчик семафора — целое ≥ 1, получено {count!r}')
        super().__init__(name, quantum=quantum)
        self._count = count
        self._free = count
        self._waiters = _AsyncWaiters()

    def _holder_info(self):
        held = self._count - self._free
        return f'занято {held} из {self._count}' if held else None

    def _take(self):
        if self._free > 0:
            self._free -= 1
            return True
        return False

    async def _try_once(self, timeout):
        if self._take():
            return True
        if timeout <= 0:
            return False
        await self._waiters.wait(timeout)
        return self._take()

    async def acquire(self, sanity, quantum=None):
        validate_sanity(sanity)
        if not self._take():
            await self._wait_async(sanity, quantum, self._try_once)
        self._on_acquired()

    def try_acquire(self):
        if self._take():
            self._on_acquired()
            return True
        return False

    def release(self):
        if self._free >= self._count:
            raise SemaphoreOverflowError(
                f'release «{self._name}» сверх начального счётчика {self._count}: баг парности acquire/release')
        self._free += 1
        self._waiters.notify(1)

    def held(self, sanity, quantum=None):
        return _AsyncHeld(self, sanity, quantum, self.acquire, self.release)


class AsyncQueue(AsyncWaitablePrimitive):
    """Неограниченная очередь для задач: `enqueue` без ожидания, `dequeue(sanity, quantum)` по Правилу 3."""

    kind = 'AsyncQueue'

    def __init__(self, name=None, *, quantum=None):
        super().__init__(name, quantum=quantum)
        self._items = collections.deque()
        self._waiters = _AsyncWaiters()

    def enqueue(self, item):
        self._items.append(item)
        self._waiters.notify(1)

    async def dequeue(self, sanity, quantum=None):
        validate_sanity(sanity)
        if self._items:
            return self._items.popleft()

        async def once(timeout):
            if self._items:
                return True
            if timeout <= 0:
                return False
            await self._waiters.wait(timeout)
            return bool(self._items)

        await self._wait_async(sanity, quantum, once, what='ожидание элемента')
        return self._items.popleft()

    def try_dequeue(self):
        if self._items:
            return True, self._items.popleft()
        return False, None

    def size(self):
        return len(self._items)

    def snapshot(self):
        return tuple(self._items)

    def debug_snapshot(self):
        snapshot = super().debug_snapshot()
        snapshot['size'] = len(self._items)
        return snapshot
