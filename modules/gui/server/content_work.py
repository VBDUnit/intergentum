# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ограниченная работа по спросу окна. Готовые результаты хранит владелец, здесь только незавершённые.

Одна работа на ключ, несколько получателей; отмена последнего ожидания не освобождает занятый слот
до фактического завершения операции. Все составные изменения защищены асинхронным замком слоя 006.
"""
import asyncio
import dataclasses

from sync.async_floor import AsyncLock, AsyncManualResetEvent
from sync.collections_concurrent import ConcurrentDict
from sync.atomic import Atomic


class WorkBusy(Exception):
    """Конечная очередь заполнена."""


class WorkGone(Exception):
    """Спрос получателя снят."""


@dataclasses.dataclass
class Demand:
    session: str
    ticket: str
    ready: object = dataclasses.field(default_factory=lambda: AsyncManualResetEvent(name='gui-content-demand'))
    gone: bool = False


@dataclasses.dataclass
class Job:
    key: object
    operation: object
    owner: str
    demands: object = dataclasses.field(default_factory=lambda: ConcurrentDict(name='gui-content-consumers'))
    started: bool = False
    result: object = None
    error: object = None
    expired: bool = False
    finished: object = dataclasses.field(default_factory=lambda: AsyncManualResetEvent(name='gui-content-finished'))
    active_sessions: object = dataclasses.field(default_factory=lambda: ConcurrentDict(name='gui-content-active-consumers'))


class ContentWork:
    """Серверный лимит и лимит окна; запуск только по текущему спросу, без задач на каждый элемент очереди."""

    def __init__(self, server, limits, name):
        self.server, self.limits, self.name = server, limits, name
        self.lock = AsyncLock(name=f'gui-{name}')
        self.jobs = ConcurrentDict(name=f'gui-{name}-jobs')
        self.demands = ConcurrentDict(name=f'gui-{name}-demands')
        self.active = 0
        self.active_windows = ConcurrentDict(name=f'gui-{name}-active')
        self._sweeping = Atomic(False)

    async def run(self, key, operation, session, ticket):
        demand = Demand(session, ticket)
        token = session, ticket
        async with self.lock.held(self.server.is_alive):
            if self.demands.contains(token):
                raise WorkBusy('duplicate ticket')
            found, job = self.jobs.try_get(key)
            if found and job.expired:
                raise WorkBusy('operation still running after timeout')
            own = sum(1 for item in self.jobs.values_snapshot()
                      if any(d.session == session for d in item.demands.values_snapshot()))
            already = found and any(d.session == session for d in job.demands.values_snapshot())
            consumers = sum(1 for (owner, _), _value in self.demands.snapshot() if owner == session)
            if (not already and own >= self.limits.window_queue + self.limits.window_active) or \
                    consumers >= 8 * (self.limits.window_queue + self.limits.window_active):
                raise WorkBusy('window queue')
            if not found:
                if self.jobs.size() >= self.limits.server_queue + self.limits.server_active:
                    raise WorkBusy('server queue')
                job = Job(key, operation, session)
                self.jobs.set(key, job)
            if job.started and not job.active_sessions.contains(session):
                _found, active = self.active_windows.try_get(session)
                active = active if _found else 0
                if active >= self.limits.window_active:
                    raise WorkBusy('window active')
                self.active_windows.set(session, active + 1)
                job.active_sessions.set(session, True)
            job.demands.set(token, demand)
            self.demands.set(token, job)
            self._pump()
        try:
            await demand.ready.wait(self.server.is_alive)
            if demand.gone:
                raise WorkGone()
            if job.error is not None:
                raise job.error
            return job.result
        finally:
            await self.cancel(session, ticket)

    def _pump(self):
        """Под self.lock; справедливый проход очереди, занятое окно не задерживает остальные."""
        for job in self.jobs.values_snapshot():
            if self.active >= self.limits.server_active:
                break
            if job.started or not job.demands.size():
                continue
            sessions = {d.session for d in job.demands.values_snapshot()}
            active = {session: self.active_windows.try_get(session)[1] or 0 for session in sessions}
            if any(value >= self.limits.window_active for value in active.values()):
                continue
            job.started = True
            self.active += 1
            for session in sessions:
                self.active_windows.set(session, active[session] + 1)
                job.active_sessions.set(session, True)
            self.server.spawn(self._execute(job), f'gui-{self.name}')
            self.server.spawn(self._expire(job, self.limits.timeout_s), f'gui-{self.name}-deadline')

    async def _expire(self, job, timeout):
        # Срок ответа окну не отменяет чужой код и не объявляет освобождённым его реальный слот.
        if await job.finished.try_wait_for(timeout):
            return
        async with self.lock.held(self.server.is_alive):
            if job.finished.is_set():
                return
            job.expired = True
            job.error = TimeoutError()
            for demand in job.demands.values_snapshot():
                demand.ready.set()

    async def _execute(self, job):
        try:
            job.result = await job.operation()
        except (Exception, asyncio.CancelledError) as error:
            if not job.expired:
                job.error = error
        finally:
            async with self.lock.held(self.server.is_alive):
                job.finished.set()
                self.active -= 1
                for session in job.active_sessions.keys_snapshot():
                    self._leave(session)
                job.active_sessions.clear()
                self.jobs.try_remove(job.key)
                for demand in job.demands.values_snapshot():
                    demand.ready.set()
                self._pump()
            self.server.broadcaster.queue_notice('content_capacity', None)

    async def cancel(self, session, ticket):
        async with self.lock.held(self.server.is_alive):
            found, job = self.demands.try_remove((session, ticket))
            if not found:
                return
            found, demand = job.demands.try_remove((session, ticket))
            if found:
                demand.gone = True
                demand.ready.set()
            if not job.started and not job.demands.size():
                self.jobs.try_remove(job.key)
                self.server.broadcaster.queue_notice('content_capacity', None)
            self._pump()

    def _leave(self, session):
        _found, active = self.active_windows.try_get(session)
        if active > 1:
            self.active_windows.set(session, active - 1)
        else:
            self.active_windows.try_remove(session)

    async def sweep(self):
        for (session, ticket), _job in self.demands.snapshot():
            if not self.server.broadcaster.sessions.contains(session):
                await self.cancel(session, ticket)

    def request_sweep(self):
        if self.demands.size() and not self._sweeping.compare_exchange(False, True):
            self.server.spawn(self._sweep(), f'gui-{self.name}-sweep')

    async def _sweep(self):
        try:
            await self.sweep()
        finally:
            self._sweeping.set(False)
