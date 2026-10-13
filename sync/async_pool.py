# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`AsyncObjectPool` — асинхронный пул объектов, примитив асинхронного этажа слоя (ТЗ 1.11в §2.2; записка
`design_worker_pool.md` §3). Что за объекты — не знает.

`await acquire_async(sanity, quantum) → объект`: свободный есть — отдать; нет, но потолок всех объектов не достигнут —
место резервируется, асинхронная фабрика зовётся вне участка решения (медленная фабрика не держит выдачу свободного
другим); потолок достигнут — ожидание по Правилу 3. `release(объект)` — в свободные или, сверх потолка свободных и после
закрытия, уничтожить; `discard(объект)` — уничтожить сломанный. Уничтожение — отдельной задачей слоя: возврат зовут
из хвоста работы самого объекта, ждать там его уничтожения — дедлок. `await close_async(sanity, quantum)` — новые
выдачи отвергаются, ожидавшие будятся `PoolClosedError`, свободные уничтожаются, выданные дожидаются возврата.

Многопоточность: пул привязан к циклу событий первого вызова; вызов из другого потока или цикла — `FloorViolationError`.
Состояние меняется только в потоке цикла участками без `await`; переключение задач — только на `await`, поэтому
«проверить и записать» атомарно по построению (как у всех примитивов асинхронного этажа). Ошибка деструктора не
глотается: копится и поднимается из `close_async`, видна в `debug_snapshot`.
"""
import asyncio
import collections

from sync.base import AsyncWaitablePrimitive, _AsyncWaiters, running_loop_or_none, validate_sanity
from sync.errors import FloorViolationError, PoolClosedError
from sync.tasks import spawn_task

_IDLE = 'idle'
_RESERVED = 'reserved'


class AsyncObjectPool(AsyncWaitablePrimitive):
    kind = 'AsyncObjectPool'

    def __init__(self, factory, *, destructor=None, max_total=None, max_idle=0, name=None, quantum=None):
        if not callable(factory):
            raise TypeError('factory пула — асинхронная функция без аргументов')
        if destructor is not None and not callable(destructor):
            raise TypeError('destructor пула — асинхронная функция от одного аргумента или None')
        if max_total is not None and (type(max_total) is not int or max_total < 1):
            raise ValueError(f'max_total — целое ≥ 1 или None (без потолка), получено {max_total!r}')
        if type(max_idle) is not int or max_idle < 0:
            raise ValueError(f'max_idle — неотрицательное целое, получено {max_idle!r}')
        super().__init__(name, quantum=quantum)
        self._factory = factory
        self._destructor = destructor
        self._max_total = max_total
        self._max_idle = max_idle
        self._loop = None
        self._idle = collections.deque()
        self._issued = {}                 # id(объект) → объект: ссылка держит id от переиспользования
        self._reserved = 0                # фабрик в полёте
        self._destroying = set()          # ручки задач уничтожения в полёте
        self._destroy_errors = []
        self._closed = False
        self._waiters = _AsyncWaiters()   # ждут места на выдачу
        self._drained = _AsyncWaiters()   # ждут опустошения при закрытии
        self._created = 0
        self._destroyed = 0
        self._peak_total = 0

    # --- поток цикла ---

    def _check_loop(self, what):
        loop = running_loop_or_none()
        if loop is None:
            raise FloorViolationError(f'{what} пула «{self._name}» не из потока цикла событий: пул — асинхронный этаж, '
                                      f'его зовут только из корутин его цикла (арх 006 §3)')
        if self._loop is None:
            self._loop = loop
        elif loop is not self._loop:
            raise FloorViolationError(f'{what} пула «{self._name}» из чужого цикла событий: пул привязан к циклу первого '
                                      f'вызова')

    def _check_open(self, what):
        if self._closed:
            raise PoolClosedError(f'{what} из пула «{self._name}»: пул закрыт')

    # --- учёт ---

    def _total(self):
        return len(self._idle) + len(self._issued) + self._reserved

    def _note_peak(self):
        total = self._total()
        if total > self._peak_total:
            self._peak_total = total

    def _claim(self):
        """Захватить место в одном участке: свободный объект или резерв под фабрику; `None` — мест нет."""
        if self._idle:
            obj = self._idle.popleft()
            self._issued[id(obj)] = obj
            return _IDLE, obj
        if self._max_total is None or self._total() < self._max_total:
            self._reserved += 1
            self._note_peak()
            return _RESERVED, None
        return None

    def _holder_info(self):
        return f'выдано {len(self._issued)}, свободно {len(self._idle)}, в работе фабрик {self._reserved}'

    # --- выдача ---

    async def acquire_async(self, sanity, quantum=None):
        """Свободный объект, новый от фабрики или ожидание места по Правилу 3; закрытый пул — `PoolClosedError`."""
        validate_sanity(sanity)
        self._check_loop('выдача')
        self._check_open('выдача')
        claim = self._claim()
        if claim is None:
            box = []

            async def try_once(timeout):
                found = self._claim()
                if found is None and timeout > 0:
                    await self._waiters.wait(timeout)
                    self._check_open('выдача')
                    found = self._claim()
                if found is None:
                    return False
                box.append(found)
                return True

            try:
                await self._wait_async(sanity, quantum, try_once, what='выдача', graph=False)
            except asyncio.CancelledError:
                self._trim()                         # отменённый ждущий объект не забрал — лишний не держать (WP-05)
                raise
            claim = box[0]
        place, obj = claim
        if place == _IDLE:
            return obj
        try:
            obj = await self._factory()
        except BaseException:
            self._reserved -= 1
            self._waiters.notify(1)
            self._drained.notify_all()
            raise
        self._reserved -= 1
        self._created += 1
        if self._closed:
            self._destroy(obj)
            raise PoolClosedError(f'выдача из пула «{self._name}»: пул закрыт, пока фабрика создавала объект')
        self._issued[id(obj)] = obj
        return obj

    # --- возврат и уничтожение ---

    def _take_back(self, obj, what):
        self._check_loop(what)
        if self._issued.pop(id(obj), None) is None:
            raise ValueError(f'{what} в пул «{self._name}» объекта, который пул не выдавал: {obj!r}')

    def release(self, obj):
        """Вернуть объект: в свободные, а сверх потолка свободных или после закрытия — уничтожить отдельной задачей.

        Объект, которого уже ждут (ждущих больше, чем свободных), в свободные кладётся и сверх потолка: уничтожить его
        значило бы заставить ждущего тут же звать фабрику. Ждущие и свободные считаются в потоке цикла без точек
        ожидания между подсчётом и решением; разбуженный, но ещё не забравший объект ждущий учтён как ждущий."""
        self._take_back(obj, 'возврат')
        awaited = len(self._waiters) > len(self._idle)
        if self._closed or (len(self._idle) >= self._max_idle and not awaited):
            self._destroy(obj)
        else:
            self._idle.append(obj)
            self._waiters.notify(1)
        self._drained.notify_all()

    def _trim(self):
        """Подрезка свободных сверх потолка, которых больше никто не ждёт (ТЗ 1.15ж, пакет 2.13: WP-05): одним участком
        в потоке цикла, без точек ожидания; свободных остаётся не больше `max(max_idle, ждущих)`."""
        while len(self._idle) > max(self._max_idle, len(self._waiters)):
            self._destroy(self._idle.pop())

    def discard(self, obj):
        """Списать сломанный объект: из учёта, уничтожить, в свободные не класть."""
        self._take_back(obj, 'списание')
        self._destroy(obj)
        self._waiters.notify(1)
        self._drained.notify_all()

    def _destroy(self, obj):
        self._destroyed += 1
        if self._destructor is None:
            return
        handle = spawn_task(self._destructor, obj, name=f'{self._name}.destroy', on_done=self._destroy_done)
        self._destroying.add(handle)

    def _destroy_done(self, handle):
        self._destroying.discard(handle)
        if handle.error is not None:
            self._destroy_errors.append(handle.error)
        self._drained.notify_all()

    # --- закрытие ---

    async def close_async(self, sanity, quantum=None):
        """Закрыть: отвергать выдачи, разбудить ожидавших, уничтожить свободных, дождаться возврата выданных и
        уничтожений; первая ошибка деструктора поднимается здесь. Повторный вызов — без эффекта (кроме ожидания)."""
        validate_sanity(sanity)
        self._check_loop('закрытие')
        self._closed = True
        self._waiters.notify_all()
        while self._idle:
            self._destroy(self._idle.popleft())

        def drained():
            return not self._issued and not self._reserved and not self._destroying

        async def try_once(timeout):
            if drained():
                return True
            if timeout > 0:
                await self._drained.wait(timeout)
            return drained()

        if not drained():
            await self._wait_async(sanity, quantum, try_once, what='закрытие', graph=False)
        if self._destroy_errors:
            errors, self._destroy_errors = self._destroy_errors, []
            raise errors[0]

    # --- наблюдение ---

    @property
    def is_closed(self):
        return self._closed

    def issued_snapshot(self):
        """Снимок выданных объектов — для аварийного добивания владельцем."""
        return tuple(self._issued.values())

    def idle_count(self):
        return len(self._idle)

    def issued_count(self):
        return len(self._issued)

    def debug_snapshot(self):
        return {'name': self._name, 'kind': self.kind, 'idle': len(self._idle), 'issued': len(self._issued),
                'reserved': self._reserved, 'destroying': len(self._destroying), 'created': self._created,
                'destroyed': self._destroyed, 'peak_total': self._peak_total, 'max_total': self._max_total,
                'max_idle': self._max_idle, 'closed': self._closed, 'destroy_errors': len(self._destroy_errors),
                'waiting': self._waiting}
