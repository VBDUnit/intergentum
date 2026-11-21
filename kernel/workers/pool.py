# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Пул воркеров (ТЗ 1.11в §2.6, допил — ТЗ 1.11г §2.2) — объект, не подсистема: потолок всех воркеров, потолок
свободных, воркеры наружу не отдаются. Выдача и возврат — `AsyncObjectPool` слоя `sync/`: фабрика создаёт незапущенный
`RemoteWorker` (процесс стартует при первой задаче), деструктор — гибридная остановка. Хост-постметод задачи по исходу
возвращает воркер (исход «цел») или списывает его (умер, убит, сломан).

Аренда (`lease_async`) — один воркер на время блока: удалённые объекты и задачи над ними. При выходе воркер очищает
таблицу объектов; остатки, утечка, сбой очистки, потолок аренд решают «вернуть или списать». Простой аренды дольше
предела — воркер убит и списан. Лимит по ключу — потолок одновременных задач и аренд одного ключа, место берётся до
выдачи воркера. События воркеров и пула — менеджером событий ядра; оповещения о них — по настройке ядра.

Воркеры рождаются в контексте создателя пула: талоны их процессов принадлежат владельцу пула, задачи дают любые модули.
Пул гасит его владелец (`close_async`); владельца гасит остановка системы (канон 070 §6). Пул живёт в потоке цикла,
к которому привязан (`AsyncObjectPool`); учёт ключей и аренд меняется только там, между точками ожидания.
"""
import contextvars
import weakref

from kernel import system_acts
from kernel.events import FORM_SYNC
from kernel.notifications import SEVERITY_INFO, SEVERITY_WARNING
from kernel.settings import LEFTOVER_DISCARD, LEFTOVER_POLICIES, LEFTOVER_WARN
from kernel.tasks import schedule_or_defer_kernel_task
from kernel.workers.errors import (RemoteLeaseExpiredError, RemoteTaskTimeoutError, RemoteWorkerError,
                                   RemoteWorkerPoolClosedError, RemoteWorkerStoppedError)
from kernel.workers.events import (REASON_CLEAR_FAILED, REASON_EXPIRED, REASON_LEAKED, REASON_LEFTOVERS,
                                   REASON_MAX_LEASES, WORKER_ACQUIRED, WORKER_DISCARDED, WORKER_EVENTS,
                                   WORKER_RELEASED, emit_worker_event, notification_code)
from kernel.workers.worker import MODE_PROCESS, MODES, STOP_EMERGENCY, STOP_HYBRID, RemoteWorker
from sync.async_floor import AsyncAutoResetEvent, AsyncLock, AsyncSemaphore
from sync.async_pool import AsyncObjectPool
from sync.base import deadline_sanity
from sync.errors import PoolClosedError, WaitExhaustedError
from sync.tasks import TaskHandle

__all__ = ['RemoteWorkerPool', 'WorkerLease', 'LEFTOVER_DISCARD', 'LEFTOVER_WARN']


def _check_count(label, value, minimum):
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ValueError(f'{label} — целое ≥ {minimum}, получено {value!r}')
    return value


def _check_seconds(label, value):
    """Положительные секунды или `None` (нет предела)."""
    if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0):
        raise ValueError(f'{label} — положительные секунды или None, получено {value!r}')
    return value


class _KeyGate:
    """Место по ключу: семафор асинхронного этажа и число держателей и ждущих (запись живёт, пока оно не ноль)."""

    __slots__ = ('semaphore', 'users')

    def __init__(self, semaphore):
        self.semaphore = semaphore
        self.users = 0


class RemoteWorkerPool:
    def __init__(self, kernel, *, max_workers=None, max_free=None, mode=MODE_PROCESS, name, task_timeout=None,
                 pack_modes=None, max_per_key=0, leftover_policy=None, lease_idle_timeout=None, max_leases=None,
                 clock=None):
        if kernel is None:
            raise TypeError('RemoteWorkerPool: нужно ядро')
        if mode not in MODES:
            raise ValueError(f'режим воркеров — один из {MODES}, получено {mode!r}')
        if not isinstance(name, str) or not name:
            raise TypeError('имя пула обязательно — по нему он и его воркеры видны в диагностике')
        settings = kernel.settings
        cpus = kernel.cpu_count
        self._kernel = kernel
        self._name = name
        self._mode = mode
        self._task_timeout = _check_seconds('task_timeout', task_timeout)
        self._pack_modes = pack_modes
        self._max_workers = _check_count('max_workers', max_workers if max_workers is not None else max(2, cpus), 1)
        self._max_free = _check_count('max_free', max_free if max_free is not None else min(3, cpus), 0)
        self._max_per_key = _check_count('max_per_key', max_per_key, 0)
        policy = leftover_policy if leftover_policy is not None else settings.workers_leftover_objects
        if policy not in LEFTOVER_POLICIES:
            raise ValueError(f'реакция на остатки объектов — одна из {LEFTOVER_POLICIES}, получено {policy!r}')
        self._leftover_policy = policy
        self._lease_idle_timeout = _check_seconds('lease_idle_timeout', lease_idle_timeout if lease_idle_timeout is not None
                                                  else settings.workers_lease_idle_timeout)
        self._max_leases = _check_count('max_leases', max_leases if max_leases is not None
                                        else settings.workers_max_leases_per_worker, 0)
        self._quantum = settings.transport_wait_quantum
        #: Часы сроков аренды — дедлайна и простоя (ТЗ 1.15з §2.5): дал создатель; мультимодальность — рабочие часы
        #: (`sys.time.work`: на паузе мира цепочка стоит на границе шага, и её аренда не стареет); по умолчанию —
        #: монотонные. Таймаут одного вызова воркера — всегда монотонный: идущий шаг работает по-настоящему.
        if clock is not None and not callable(clock):
            raise TypeError('часы пула — вызываемый без аргументов, возвращающий секунды, или None')
        self._clock = clock if clock is not None else system_acts.monotonic
        self._owner_context = contextvars.copy_context()
        self._serial = 0
        self._closed = False
        self._keys = {}
        self._lease_counts = weakref.WeakKeyDictionary()
        self._pool = AsyncObjectPool(self._make_worker, destructor=self._destroy_worker, max_total=self._max_workers,
                                     max_idle=self._max_free, name=f'workers.{name}', quantum=self._quantum)
        self._trace_subscriptions = ()
        if settings.workers_trace_notifications:
            self._trace_subscriptions = tuple(kernel.events.kernel_subscribe_atomic(event, self._trace, FORM_SYNC)
                                              for event in WORKER_EVENTS)

    # --- свойства ---

    @property
    def name(self):
        return self._name

    @property
    def is_closed(self):
        """Пул закрыт (`close_async` отработал): выдач больше нет."""
        return self._closed

    @property
    def max_workers(self):
        return self._max_workers

    @property
    def max_free(self):
        return self._max_free

    @property
    def max_per_key(self):
        return self._max_per_key

    @property
    def leftover_policy(self):
        return self._leftover_policy

    @property
    def lease_idle_timeout(self):
        return self._lease_idle_timeout

    @property
    def max_leases(self):
        return self._max_leases

    def worker_count(self):
        return self._pool.idle_count() + self._pool.issued_count()

    def idle_count(self):
        return self._pool.idle_count()

    def key_count(self):
        """Сколько ключей сейчас учтено (у ключа есть держатели или ждущие)."""
        return len(self._keys)

    # --- оповещения о событиях (по настройке ядра) ---

    def _trace(self, payload):
        if payload.pool == self._name:
            detail = payload.status or payload.reason
            self._kernel.notifications.kernel_notify_atomic(
                SEVERITY_INFO, notification_code(payload.event),
                f'пул «{self._name}», воркер «{payload.worker}»' + (f': {detail}' if detail else ''))

    def _untrace(self):
        subscriptions, self._trace_subscriptions = self._trace_subscriptions, ()
        for subscription in subscriptions:
            self._owner_context.copy().run(self._kernel.events.kernel_unsubscribe_atomic, subscription)

    # --- фабрика и деструктор ---

    async def _make_worker(self):
        self._serial += 1
        return self._owner_context.copy().run(RemoteWorker, self._kernel, mode=self._mode,
                                              name=f'{self._name}-{self._serial}', pack_modes=self._pack_modes,
                                              pool_name=self._name)

    @staticmethod
    async def _destroy_worker(worker):
        await worker.stop_async(STOP_HYBRID)

    def _open(self):
        return not self._closed and self._kernel.is_alive()

    def _emit(self, event, worker, reason=None):
        emit_worker_event(self._kernel, event, pool=self._name, worker=worker.name, reason=reason)

    # --- выдача, возврат, списание ---

    async def _acquire(self):
        if self._closed:
            raise RemoteWorkerPoolClosedError(f'пул воркеров «{self._name}» закрыт')
        try:
            worker = await self._pool.acquire_async(self._open, self._quantum)
        except (PoolClosedError, WaitExhaustedError) as error:
            raise RemoteWorkerPoolClosedError(f'пул воркеров «{self._name}» закрыт') from error
        self._emit(WORKER_ACQUIRED, worker)
        return worker

    def _give_back(self, worker):
        self._emit(WORKER_RELEASED, worker)
        self._pool.release(worker)

    def _discard(self, worker, reason):
        self._lease_counts.pop(worker, None)
        self._emit(WORKER_DISCARDED, worker, reason)
        self._pool.discard(worker)

    # --- лимит по ключу ---

    async def _enter_key(self, key):
        """Место по ключу (или по каждому ключу кортежа — в порядке сортировки: общий порядок захвата исключает
        взаимную блокировку двух держателей пересекающихся наборов); вернуть взятое для `_leave_key`."""
        if key is None or not self._max_per_key:
            return None
        if isinstance(key, tuple):
            taken = []
            try:
                for single in sorted(set(key)):
                    taken.append((single, await self._enter_single_key(single)))
            except BaseException:
                for single, gate in reversed(taken):
                    self._leave_single_key(single, gate)
                raise
            return tuple(taken)
        return ((key, await self._enter_single_key(key)),)

    async def _enter_single_key(self, key):
        gate = self._keys.get(key)
        if gate is None:
            gate = self._keys[key] = _KeyGate(AsyncSemaphore(self._max_per_key, name=f'workers.{self._name}.key',
                                                             quantum=self._quantum))
        gate.users += 1
        try:
            await gate.semaphore.acquire(self._open, self._quantum)
        except BaseException as error:
            self._forget_key(key, gate)
            if isinstance(error, WaitExhaustedError):
                raise RemoteWorkerPoolClosedError(f'пул воркеров «{self._name}» закрыт') from error
            raise
        return gate

    def _leave_key(self, key, taken):
        if taken is not None:
            for single, gate in reversed(taken):
                self._leave_single_key(single, gate)

    def _leave_single_key(self, key, gate):
        gate.semaphore.release()
        self._forget_key(key, gate)

    def _forget_key(self, key, gate):
        gate.users -= 1
        if gate.users == 0 and self._keys.get(key) is gate:
            del self._keys[key]

    # --- задачи ---

    async def run_async(self, fn, args=(), kwargs=None, *, timeout=None, key=None):
        """Исполнить задачу свободным воркером (или новым, или дождавшись освободившегося); вернуть результат.
        `key` — ключ лимита одновременных задач (`max_per_key`) или кортеж ключей; место по ключу берётся до выдачи
        воркера."""
        gate = await self._enter_key(key)
        try:
            worker = await self._acquire()

            def post(outcome):
                if outcome.worker_usable:
                    self._give_back(worker)
                else:
                    self._discard(worker, outcome.status)

            return await worker.run_async(fn, args, kwargs,
                                          timeout=timeout if timeout is not None else self._task_timeout, post=post)
        finally:
            self._leave_key(key, gate)

    @property
    def clock(self):
        """Часы сроков аренды (дедлайн и простой): их момент — `deadline` в `lease_async`."""
        return self._clock

    def lease_async(self, key=None, deadline=None):
        """Аренда воркера: `async with pool.lease_async() as lease:` — объекты и задачи на одном воркере.
        `deadline` — момент по часам пула (`clock`), до которого аренда живёт (ТЗ 1.15ж, пакет 6.4): вызов, не
        уложившийся в остаток, пул обрывает убийством воркера; после момента вызовы отвергаются, воркер списывается."""
        if deadline is not None and (isinstance(deadline, bool) or not isinstance(deadline, (int, float))):
            raise TypeError(f'дедлайн аренды — момент часов пула (число) или None, получено {deadline!r}')
        return _LeaseScope(self, key, deadline)

    async def _open_lease(self, key, deadline):
        gate = await self._enter_key(key)
        try:
            worker = await self._acquire()
        except BaseException:
            self._leave_key(key, gate)
            raise
        self._lease_counts[worker] = self._lease_counts.get(worker, 0) + 1
        worker.keep_body_holds()
        return WorkerLease(self, worker, key, gate, deadline)

    async def _close_lease(self, lease):
        """Выход из аренды: решить «вернуть или списать» по состоянию воркера; отдать место по ключу."""
        worker = lease.worker
        try:
            worker.release_body_holds()           # телом в воркере после аренды не пользуется никто
            lease.check_deadline()                # аренда пережила свой дедлайн — воркер списывается и без вызова
            if lease.expired:
                self._discard(worker, REASON_EXPIRED)
                return
            if lease.broken is not None:
                self._discard(worker, lease.broken)
                return
            leftovers = worker.unreleased_count()
            if leftovers:
                self._kernel.notifications.kernel_notify_atomic(
                    SEVERITY_WARNING, 'workers.lease_leftovers',
                    f'пул «{self._name}», воркер «{worker.name}»: аренда закрыта с {leftovers} неосвобождёнными '
                    f'объектами (политика «{self._leftover_policy}»)')
                try:
                    report = await worker.clear_objects_async(timeout=self._task_timeout)
                except RemoteWorkerError:
                    self._discard(worker, REASON_CLEAR_FAILED)
                    return
                except BaseException:                 # отмена посреди очистки: воркер с неизвестной таблицей — списать
                    self._discard(worker, REASON_CLEAR_FAILED)
                    raise
                if report.failed:
                    self._discard(worker, REASON_LEAKED)
                    return
                if self._leftover_policy == LEFTOVER_DISCARD:
                    self._discard(worker, REASON_LEFTOVERS)
                    return
            if self._max_leases and self._lease_counts.get(worker, 0) >= self._max_leases:
                self._discard(worker, REASON_MAX_LEASES)
                return
            self._give_back(worker)
        finally:
            self._leave_key(lease.key, lease.gate)

    async def _expire_lease(self, lease):
        self._kernel.notifications.kernel_notify_atomic(
            SEVERITY_WARNING, 'workers.lease_expired',
            f'пул «{self._name}», воркер «{lease.worker.name}»: аренда простаивала дольше '
            f'{self._lease_idle_timeout} с — воркер убит и списан')
        await lease.worker.stop_async(STOP_EMERGENCY)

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
        self._untrace()
        if emergency:
            await self._kill_issued()
        if timeout is None:
            await self._pool.close_async(self._kernel_alive, self._quantum)
            return
        try:
            await self._pool.close_async(deadline_sanity(timeout, system_acts.monotonic), self._quantum)
        except WaitExhaustedError:
            await self._kill_issued()
            await self._pool.close_async(self._kernel_alive, self._quantum)

    def debug_snapshot(self):
        snapshot = self._pool.debug_snapshot()
        snapshot.update(name=self._name, mode=self._mode, max_workers=self._max_workers, max_free=self._max_free,
                        max_per_key=self._max_per_key, keys=len(self._keys), closed=self._closed)
        return snapshot


class _LeaseScope:
    """`async with` аренды: вход — выдать воркер, выход — вернуть или списать."""

    __slots__ = ('_pool', '_key', '_deadline', '_lease')

    def __init__(self, pool, key, deadline):
        self._pool = pool
        self._key = key
        self._deadline = deadline
        self._lease = None

    async def __aenter__(self):
        self._lease = await self._pool._open_lease(self._key, self._deadline)
        return self._lease

    async def __aexit__(self, *exc):
        lease, self._lease = self._lease, None
        if lease is not None:                     # вход не состоялся (пул закрыт, отмена ожидания) — закрывать нечего
            await lease.close_async()
        return False


class WorkerLease:
    """Аренда одного воркера пула: удалённые объекты и задачи на нём. Вызовы — по одному (замок асинхронного этажа);
    таймаут на вызов — `task_timeout` пула, не дальше дедлайна аренды. Смерть или таймаут ломают аренду; простой
    дольше предела или дедлайн — истекает."""

    def __init__(self, pool, worker, key, gate, deadline=None):
        self._pool = pool
        self.worker = worker
        self.key = key
        self.gate = gate
        self.broken = None
        self.expired = False
        self._expired_why = 'истекла по простою'
        self._deadline = deadline
        self._closed = False
        self._in_call = False
        self._lock = AsyncLock(name=f'workers.{worker.name}.lease', quantum=pool._quantum)
        self._activity = AsyncAutoResetEvent(name=f'workers.{worker.name}.lease_activity', quantum=pool._quantum)
        self._watchdog = None
        if pool.lease_idle_timeout is not None:
            # Сторож аренды — фоновая задача без ожидающего: дверью ядра с докладом о падении (WP-03).
            self._watchdog = schedule_or_defer_kernel_task(
                pool._kernel, TaskHandle(f'workers.{worker.name}.lease_watchdog'), self._watch, (),
                context=pool._owner_context.copy(), reason=f'аренде воркера «{worker.name}»')

    def _alive(self):
        return not self._closed and self._pool._open()

    def _observe(self, outcome):
        if not outcome.worker_usable:
            self.broken = outcome.status

    async def _watch(self):
        """Сторож простоя: каждый вызов будит; не разбудили за предел и вызова нет — аренда истекла. Простой меряют
        часы пула (у мультимодальности — рабочие: на паузе мира аренда не стареет). Ждём остаток и перепроверяем:
        рабочие часы идут не быстрее монотонных, поэтому сон на остаток не проскакивает предел, а на паузе после
        него остаток ещё есть — ждём дальше."""
        clock, limit = self._pool.clock, self._pool.lease_idle_timeout
        since = clock()
        while not self._closed and not self.expired:
            left = since + limit - clock()
            if left <= 0:
                if self._in_call:                     # идущий вызов — не простой: окно с начала
                    since = clock()
                    continue
                self.expired = True
                await self._pool._expire_lease(self)
                return
            if await self._activity.try_wait_for(left):
                since = clock()

    def check_deadline(self):
        """Дедлайн аренды прошёл — аренда истекла (вызовы отвергаются, воркер при закрытии списывается); вернуть
        остаток секунд до дедлайна (`None` — дедлайна нет)."""
        if self._deadline is None:
            return None
        left = self._deadline - self._pool.clock()
        if left <= 0 and not self.expired:
            self.expired = True
            self._expired_why = 'истекла: дедлайн аренды прошёл'
        return left

    def _refuse_expired(self):
        if self.expired:
            raise RemoteLeaseExpiredError(f'аренда воркера «{self.worker.name}» {self._expired_why}')

    async def _call(self, method, *args, timeout=None, **kwargs):
        timeout = _check_seconds('timeout', timeout) if timeout is not None else self._pool._task_timeout
        self._refuse_expired()
        if self._closed:
            raise RemoteWorkerStoppedError(f'аренда воркера «{self.worker.name}» закрыта')
        await self._lock.acquire(self._alive, self._pool._quantum)
        try:
            left = self.check_deadline()
            self._refuse_expired()
            by_deadline = left is not None and (timeout is None or left < timeout)
            if by_deadline:
                timeout = left
            self._in_call = True
            try:
                return await method(*args, timeout=timeout, post=self._observe, **kwargs)
            except RemoteTaskTimeoutError as error:
                if not by_deadline:
                    raise
                # Остаток дедлайна оборвал вызов: воркер уже убит механизмом таймаута задачи (ТЗ 1.15ж, пакет 6.4).
                self.expired = True
                self._expired_why = 'истекла: дедлайн аренды прошёл'
                raise RemoteLeaseExpiredError(f'аренда воркера «{self.worker.name}»: вызов не уложился в дедлайн '
                                              f'аренды ({left:.3f} с остатка) — воркер убит',
                                              last_mark=error.last_mark) from error
            finally:
                self._in_call = False
                self._activity.set()
        finally:
            self._lock.release()

    async def run_async(self, fn, args=(), kwargs=None, *, timeout=None):
        """Вызвать функцию с таймаутом задачи; дедлайн аренды остаётся верхней границей."""
        return await self._call(self.worker.run_async, fn, args, kwargs, timeout=timeout)

    async def create_async(self, fn, args=(), kwargs=None, *, timeout=None):
        return await self._call(self.worker.create_async, fn, args, kwargs, timeout=timeout)

    async def call_async(self, ref, name, args=(), kwargs=None):
        return await self._call(self.worker.call_async, ref, name, args, kwargs)

    async def get_async(self, ref, name):
        return await self._call(self.worker.get_async, ref, name)

    async def set_async(self, ref, name, value):
        return await self._call(self.worker.set_async, ref, name, value)

    async def release_async(self, ref):
        return await self._call(self.worker.release_async, ref)

    async def next_async(self, ref):
        return await self._call(self.worker.next_async, ref)

    async def close_async(self):
        """Закрыть аренду (зовёт выход из `async with`): сторож снят, воркер возвращён или списан."""
        if self._closed:
            return
        self._closed = True
        self._activity.set()
        if self._watchdog is not None:
            self._watchdog.cancel()
        await self._pool._close_lease(self)
