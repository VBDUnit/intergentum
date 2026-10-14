# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Допущение слоя: таймаутный `threading.Lock.acquire(timeout)` под массой потоков не теряет замок.

Слой строит `Lock`/`Condition`-ожидания на таймаутных захватах stdlib. Тест гоняет ГОЛЫЙ `threading.Lock`
без кода слоя под тысячей потоков: если он падает — дефект в CPython, и слою нужен обход. На `3.13t` в CI
(прогон 20, 2026-09-22) прошёл — так был исключён CPython как виновник зависания теста пула. Слой `soak`:
стадо потоков только под `--slow`.
"""
import threading

from tests._support import world
from tests.base import FmaosTestCase

#: Потоков и итераций: как в тесте пула — тысяча потоков, по три захвата.
N_THREADS = 1000
N_ITER = 3
#: Таймаут одной попытки — квант массовых тестов.
TIMEOUT = 0.1
#: Дедлайн: под GIL тест идёт секунду; 30 с — «замок потерян».
DEADLINE = 30.0


class StdlibTimedLockTest(FmaosTestCase):
    def _run(self, make_lock, label):
        lock = make_lock()
        gate = threading.Event()
        failures = []
        stuck = []
        counter = [0]

        def body(index):
            gate.wait()
            for _ in range(N_ITER):
                stop_at = world.monotonic() + DEADLINE
                while not lock.acquire(timeout=TIMEOUT):
                    if world.monotonic() > stop_at:
                        stuck.append(index)
                        return
                try:
                    counter[0] += 1
                finally:
                    lock.release()

        threads = [threading.Thread(target=body, args=(i,), name=f'{label}-{i}', daemon=True) for i in range(N_THREADS)]
        for thread in threads:
            thread.start()
        gate.set()
        for thread in threads:
            thread.join(DEADLINE * 2)
            if thread.is_alive():
                failures.append(thread.name)
        self.assertEqual(stuck, [], f'{label}: потоки не взяли свободный замок за {DEADLINE} с: {len(stuck)}; '
                                    f'locked={lock.locked() if hasattr(lock, "locked") else "?"}')
        self.assertEqual(failures, [])
        self.assertEqual(counter[0], N_THREADS * N_ITER)

    def test_threading_lock_timed_acquire_under_thousand_threads(self):
        self._run(threading.Lock, 'lock')

    def test_threading_rlock_timed_acquire_under_thousand_threads(self):
        self._run(threading.RLock, 'rlock')
