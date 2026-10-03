# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Пул воркеров (ТЗ 1.11в §2.6) — объект, не подсистема: потолок всех воркеров, потолок свободных, воркеры наружу не
отдаются. Выдача и возврат — `AsyncObjectPool` слоя `sync/`: фабрика создаёт незапущенный `RemoteWorker` (процесс
стартует при первой задаче), деструктор — гибридная остановка. Хост-постметод задачи по исходу возвращает воркер
(исход «цел») или списывает его (умер, убит, сломан) — по завершении задачи воркер сам возвращается в пул.

Воркеры рождаются в контексте создателя пула: талоны их процессов принадлежат владельцу пула, задачи дают любые модули.
Пул гасит его владелец (`close_async`); владельца гасит остановка системы (канон 070 §6).
"""
import contextvars

from kernel import system_acts
from kernel.acts import names as act_names
from kernel.workers.errors import RemoteWorkerPoolClosedError
from kernel.workers.worker import MODE_PROCESS, MODES, STOP_EMERGENCY, STOP_HYBRID, RemoteWorker
from sync.async_pool import AsyncObjectPool
from sync.errors import PoolClosedError, WaitExhaustedError


def _check_count(label, value, minimum):
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ValueError(f'{label} — целое ≥ {minimum}, получено {value!r}')
    return value


class RemoteWorkerPool:
    def __init__(self, kernel, *, max_workers=None, max_free=None, mode=MODE_PROCESS, name, task_timeout=None,
                 pack_modes=None):
        if kernel is None:
            raise TypeError('RemoteWorkerPool: нужно ядро')
        if mode not in MODES:
            raise ValueError(f'режим воркеров — один из {MODES}, получено {mode!r}')
        if not isinstance(name, str) or not name:
            raise TypeError('имя пула обязательно — по нему он и его воркеры видны в диагностике')
        cpus = kernel.acts.kernel_get_act_atomic(act_names.CPU_COUNT_ACT_NAME).run().value
        self._kernel = kernel
        self._name = name
        self._mode = mode
        self._task_timeout = task_timeout
        self._pack_modes = pack_modes
        self._max_workers = _check_count('max_workers', max_workers if max_workers is not None else max(2, cpus), 1)
        self._max_free = _check_count('max_free', max_free if max_free is not None else min(3, cpus), 0)
        self._quantum = kernel.settings.transport_wait_quantum
        self._owner_context = contextvars.copy_context()
        self._serial = 0
        self._closed = False
        self._pool = AsyncObjectPool(self._make_worker, destructor=self._destroy_worker, max_total=self._max_workers,
                                     max_idle=self._max_free, name=f'workers.{name}', quantum=self._quantum)

    # --- свойства ---

    @property
    def name(self):
        return self._name

    @property
    def max_workers(self):
        return self._max_workers

    @property
    def max_free(self):
        return self._max_free

    def worker_count(self):
        return self._pool.idle_count() + self._pool.issued_count()

    def idle_count(self):
        return self._pool.idle_count()

    # --- фабрика и деструктор ---

    async def _make_worker(self):
        self._serial += 1
        return self._owner_context.copy().run(RemoteWorker, self._kernel, mode=self._mode,
                                              name=f'{self._name}-{self._serial}', pack_modes=self._pack_modes)

    @staticmethod
    async def _destroy_worker(worker):
        await worker.stop_async(STOP_HYBRID)

    def _open(self):
        return not self._closed and self._kernel.is_alive()

    # --- задачи ---

    async def run_async(self, fn, args=(), kwargs=None, *, timeout=None):
        """Исполнить задачу свободным воркером (или новым, или дождавшись освободившегося); вернуть результат."""
        if self._closed:
            raise RemoteWorkerPoolClosedError(f'пул воркеров «{self._name}» закрыт')
        try:
            worker = await self._pool.acquire_async(self._open, self._quantum)
        except (PoolClosedError, WaitExhaustedError) as error:
            raise RemoteWorkerPoolClosedError(f'пул воркеров «{self._name}» закрыт') from error
        pool = self._pool

        def post(outcome):
            (pool.release if outcome.worker_usable else pool.discard)(worker)

        return await worker.run_async(fn, args, kwargs, timeout=timeout if timeout is not None else self._task_timeout,
                                      post=post)

    # --- закрытие ---

    def _kernel_alive(self):
        return self._kernel.is_alive()

    async def _kill_issued(self):
        for worker in self._pool.issued_snapshot():
            await worker.stop_async(STOP_EMERGENCY)

    async def close_async(self, emergency=False, timeout=None):
        """Закрыть: новые задачи отвергаются. Штатно — занятые дожидаются (до `timeout` секунд, `None` — пока живо
        ядро), затем все гасятся гибридно; аварийно — занятые убиваются сразу. Повторный вызов — без эффекта."""
        self._closed = True
        if emergency:
            await self._kill_issued()
        if timeout is None:
            await self._pool.close_async(self._kernel_alive, self._quantum)
            return
        deadline = system_acts.monotonic() + timeout
        try:
            await self._pool.close_async(lambda: system_acts.monotonic() < deadline, self._quantum)
        except WaitExhaustedError:
            await self._kill_issued()
            await self._pool.close_async(self._kernel_alive, self._quantum)

    def debug_snapshot(self):
        snapshot = self._pool.debug_snapshot()
        snapshot.update(name=self._name, mode=self._mode, max_workers=self._max_workers, max_free=self._max_free,
                        closed=self._closed)
        return snapshot
