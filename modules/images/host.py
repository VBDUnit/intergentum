# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Дверь хоста библиотеки `microimg` в процессе системы (контракт — `lib/microimg/host.py`, `HostMethods`).

В процессе системы либа касается мира только замками: замки — слоя примитивов `sync` (ожидание по Правилу 3, sanity —
живость держателей). Остальное намеренно отсутствует:
- нативного ядра нет (`native_core` не реализован): бинарь грузится только в процессах-воркерах пула, где работают
  кодеки и тяжёлые эффекторы (решение владельца 26.10) — процесс системы ctypes не трогает, результат тот же;
- системных шрифтов нет (`MICROIMG_SYSTEM_FONTS=0`, файловых методов нет): встроенные Noto Sans и STIX, рисунок один
  на любой машине;
- процессов-воркеров либы нет (`start_workers` не реализован): параллелизм — пул менеджера мультимодальности.

В воркере пула работает дверь по умолчанию либы (`host_default`): там ядра нет и мир — его среда."""
from sync.base import holders_alive_sanity
from sync.locks import Lock, RLock

SETTINGS = {'MICROIMG_SYSTEM_FONTS': '0', 'MICROIMG_BACKEND': 'python'}


class _LibraryLock:
    """Замок слоя `sync` под контракт либы: `with`, `acquire(blocking=True) -> bool`, `release()`."""

    __slots__ = ('_lock',)

    def __init__(self, lock):
        self._lock = lock

    def acquire(self, blocking=True):
        if not blocking:
            return self._lock.try_acquire()
        self._lock.acquire(holders_alive_sanity(self._lock))
        return True

    def release(self):
        self._lock.release()

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, *exc):
        self.release()
        return False


class SystemHost:
    """Дверь либы в процессе системы: замки и две настройки."""

    def new_lock(self, reentrant=False):
        lock = RLock('images.microimg', floor_check=False) if reentrant else Lock('images.microimg', floor_check=False)
        return _LibraryLock(lock)

    def setting(self, name):
        return SETTINGS.get(name)
