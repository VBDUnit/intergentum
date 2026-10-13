# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Слой примитивов синхронизации (канон 006) — фундамент ниже ядра; через него идёт ВСЯ синхронизация.

Голые `threading.*`, `asyncio.Lock/Event/Semaphore/Queue`, `concurrent.futures`, `asyncio.to_thread`,
`loop.run_in_executor` в коде ядра и модулей запрещены (линтер бьёт по импортам) — берётся класс отсюда.
Примитивы всегда настоящие; вечного ожидания не существует: `acquire(sanity, quantum)` / `wait(sanity,
quantum)`, у `sanity` умолчания нет; все ожидающие — Slim по построению.

Таблица соответствий имён (навык `sync-primitives` §8):

| наше                     | threading / asyncio            | C#                          | Java                          |
|--------------------------|--------------------------------|-----------------------------|-------------------------------|
| `Lock`                   | `threading.Lock`               | `SpinLock`/`lock` без входа | `ReentrantLock` (нереентер.)  |
| `RLock`                  | `threading.RLock`              | `Monitor.Enter/Exit`        | `ReentrantLock`               |
| `Monitor`                | `RLock` + `Condition`          | `Monitor.Wait/Pulse`        | `synchronized`+`wait/notify`  |
| `ReadWriteLock`          | — (нет)                        | `ReaderWriterLockSlim`      | `ReentrantReadWriteLock`      |
| `Semaphore`              | `threading.BoundedSemaphore`   | `SemaphoreSlim`             | `Semaphore`                   |
| `ManualResetEvent`       | `threading.Event`              | `ManualResetEventSlim`      | `CountDownLatch(1)`           |
| `AutoResetEvent`         | — (нет)                        | `AutoResetEvent`            | —                             |
| `BlockingQueue`          | `queue.Queue` (без Правила 3)  | `BlockingCollection`        | `LinkedBlockingQueue`         |
| `SpinWait`               | — (нет)                        | `SpinWait`                  | `Thread.onSpinWait`           |
| `Atomic`                 | — (нет)                        | `Interlocked`               | `AtomicReference/AtomicLong`  |
| `ReadWriteDict/List/Set/Queue` | — (нет)                  | `Dictionary`+`RWLockSlim`   | `Collections.synchronized*`   |
| `ConcurrentDict`         | — (нет)                        | `ConcurrentDictionary`      | `ConcurrentHashMap`           |
| `ConcurrentQueue`        | `collections.deque`            | `ConcurrentQueue`           | `ConcurrentLinkedQueue`       |
| `ObjectPool`             | — (нет)                        | `ObjectPool<T>`             | `commons-pool`                |
| `Async*`                 | `asyncio.Lock/Event/…` (без Правила 3) | —                   | —                             |
| `AsyncPeriodicTimer`     | `asyncio.sleep` в цикле (запрещён)     | `PeriodicTimer`     | `ScheduledExecutorService`    |
| `Mailbox`                | — (нет)                        | `BlockingCollection`+`Event`| `LinkedBlockingQueue`+`Condition` |
| `Interprocess*`          | `multiprocessing.*` + heartbeat| `Mutex`/`Semaphore` (named) | —                             |
| `spawn_thread`/`run_in_pool`/`run_blocking` | `Thread`/`ThreadPoolExecutor`/`to_thread` | `Task.Run` | `ExecutorService` |

`threading.Event` — это наш `ManualResetEvent`; `threading.Condition` — часть нашего `Monitor`;
`threading.Lock` в коде системы не пишется — только `sync.Lock`.

Раскладка пакета: `settings` (настройки слоя), `errors`, `context` (что читает слой из `contextvars`),
`base` (`SpinWait`, `WaitablePrimitive`, цикл Правила 3), `locks`, `signals`, `queues`, `atomic`,
`mutable` (`MutableObject` — временно, до захода 1.2), `collections_rw`, `collections_concurrent`,
`pool`, `async_pool` (асинхронный пул объектов), `async_floor`, `timers` (периодический таймер), `mailbox` (почтовый ящик с двумя тропами побудки), `threads`, `interprocess`, `debug` (диагностика: потоки, иерархия, граф).
"""
from sync.async_floor import (AsyncAutoResetEvent, AsyncLock, AsyncManualResetEvent, AsyncMonitor, AsyncQueue,
                              AsyncReadWriteLock, AsyncRLock, AsyncSemaphore)
from sync.async_pool import AsyncObjectPool
from sync.atomic import Atomic
from sync.base import LEVEL_COLLECTION, LEVEL_DEFAULT, LEVEL_KERNEL_LOCK, LEVEL_META, SpinWait
from sync.busy_cell import CLOSE_ALREADY, CLOSE_BUSY, CLOSE_DONE, BusyCell
from sync.collections_concurrent import ConcurrentDict, ConcurrentQueue
from sync.collections_rw import ReadWriteDict, ReadWriteList, ReadWriteQueue, ReadWriteSet
from sync.errors import (DeadHolderError, DeadlockCycleError, FloorViolationError, LockHierarchyError,
                         LockUpgradeError, PoolClosedError, SemaphoreOverflowError, SyncError, WaitExhaustedError)
from sync.interprocess import (InterprocessManualResetEvent, InterprocessMutex,
                               InterprocessReadWriteLock, InterprocessSemaphore)
from sync.locks import Lock, Monitor, ReadWriteLock, RLock, Semaphore
from sync.mailbox import Mailbox
from sync.mutable import MutableObject
from sync.os_world import os_world
from sync.pool import ObjectPool
from sync.queues import BlockingQueue
from sync.settings import DEBUG_MINIMAL, DEBUG_OFF, DEBUG_VERBOSE, SyncSettings, configure, current
from sync.signals import AutoResetEvent, ManualResetEvent
from sync.threads import PoolTask, ThreadHandle, current_thread_wanted, run_blocking, run_in_pool, spawn_thread
from sync.timers import AsyncPeriodicTimer
from sync.world import ProcessIdentity, World

__all__ = [name for name in dir() if not name.startswith('_')]
