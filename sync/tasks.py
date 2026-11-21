# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Обёртка asyncio-задач — дверь ядра к задачам цикла, который ему дали (арх 006 §6а; навык `kernel` §12).

Ядро не владеет циклом и не зовёт `asyncio.create_task` голым: задача ставится через `spawn_task`, которая
копирует `contextvars` (кадры `ActionContext` и флаги ядра едут в задачу), умеет ставить задачу в чужой
цикл из чужого потока (`call_soon_threadsafe` — как `Dispatcher.BeginInvoke`), хранит результат и
исключение и даёт ожиданию Правило 3 с обоих этажей (`result` из потока, `result_async` из корутины).

Ручка отделена от постановки: `TaskHandle` рождается сразу, а `schedule_task` ставит задачу в цикл тогда,
когда цикл есть, — так ядро копит задачи до сигнала «цикл запущен» и стравливает их по порядку.
Исключение тела не глотается: хранится, поднимается ожидающему и отдаётся `on_done` — точке перехвата
ядра (иначе ошибка фоновой задачи умерла бы молча). Сверх `on_done` у ручки есть обработчик падения
(`set_failure_handler`): его ставит дверь задач ядра по умолчанию всем ручкам, которые не объявили
`handles_failure=True`, — так задача без ожидающего и без своего доклада не умирает молча (ТЗ 1.15е-0 §1).
Отмена — штатный финал, не падение.
"""
import asyncio
import contextvars

from sync.async_floor import AsyncManualResetEvent
from sync.base import call_in_loop, deadline_sanity, running_loop_or_none, validate_sanity
from sync.signals import ManualResetEvent


class TaskHandle:
    """Ручка задачи: `result`/`join` из потока, `result_async` из корутины, `is_done()`."""

    __slots__ = ('_name', '_done', '_async_done', '_result', '_error', '_task', '_on_done', '_on_failed',
                 '_handles_failure')

    def __init__(self, name, on_done=None, *, handles_failure=False):
        if not isinstance(name, str) or not name:
            raise TypeError('имя задачи обязательно — по нему задача видна в диагностике и ошибках')
        if on_done is not None and not callable(on_done):
            raise TypeError('on_done — вызываемый обработчик завершения или None')
        if handles_failure and on_done is None:
            raise TypeError('handles_failure=True без on_done — некому разбирать падение')
        self._name = name
        self._on_failed = None
        self._handles_failure = bool(handles_failure)
        self._done = ManualResetEvent(name=f'task-done:{name}')
        self._async_done = AsyncManualResetEvent(name=f'task-done-async:{name}')
        self._result = None
        self._error = None
        self._task = None
        self._on_done = on_done

    @property
    def name(self):
        return self._name

    @property
    def task(self):
        """asyncio-задача после постановки в цикл; `None`, пока задача ждёт цикла."""
        return self._task

    @property
    def error(self):
        return self._error

    @property
    def handles_failure(self):
        """Свой `on_done` сам докладывает о падении — обработчик падения по умолчанию ставить не надо."""
        return self._handles_failure

    def set_failure_handler(self, on_failed):
        """Поставить обработчик падения `(handle)`, если его ещё нет и ручка не докладывает сама; зовётся из
        `_finish` после `on_done` при ошибке тела (отмена — не ошибка). Вернуть, поставлен ли."""
        if not callable(on_failed):
            raise TypeError('обработчик падения — вызываемый')
        if self._handles_failure or self._on_failed is not None:
            return False
        self._on_failed = on_failed
        return True

    def is_done(self):
        return self._done.is_set()

    def cancel(self):
        """Попросить отмену из любого потока (отмена доезжает в поток её цикла); задачи ещё нет или она завершена —
        ничего. Ничего не возвращает (ТЗ 1.15ж, пакет 2.13: старые-22): из чужого потока исход неизвестен в момент
        вызова, отменилась ли задача — по её исходу (`CancelledError` из `result`/`result_async`); отмена
        поставленной, но не стартовавшей задачи — штатная."""
        task = self._task
        if task is None or task.done():
            return
        call_in_loop(task.get_loop(), task.cancel)

    def join(self, sanity, quantum=None):
        validate_sanity(sanity)
        self._done.wait(sanity, quantum)

    def result(self, sanity, quantum=None):
        """Из потока: дождаться и вернуть результат; исключение тела поднимается здесь."""
        self.join(sanity, quantum)
        if self._error is not None:
            raise self._error
        return self._result

    async def result_async(self, sanity, quantum=None):
        """Из корутины: то же асинхронным этажом (поток цикла не блокируется)."""
        await self.join_async(sanity, quantum)
        if self._error is not None:
            raise self._error
        return self._result

    async def join_async(self, sanity, quantum=None):
        """Дождаться завершения задачи из корутины, оставив разбор её исхода вызывающему result_async."""
        validate_sanity(sanity)
        await self._async_done.wait(sanity, quantum)

    async def result_within_async(self, seconds, clock, quantum=None, *, alive=None):
        """Из корутины: дождаться не дольше `seconds` по часам `clock` (и пока `alive()`, если дан) —
        `deadline_sanity` слоя; не дождался — `WaitExhaustedError`, задача не отменяется: решает вызывающий."""
        return await self.result_async(deadline_sanity(seconds, clock, alive=alive), quantum)

    def _finish(self, task):
        # Порядок — семантика: результат и ошибка записаны ДО взведения событий; читатель, которого событие
        # разбудило, видит их по happens-before. `on_done` — до событий, чтобы ожидающий видел последствия.
        if task.cancelled():
            self._error = asyncio.CancelledError(f'задача «{self._name}» отменена')
        else:
            error = task.exception()
            if error is not None:
                self._error = error
            else:
                self._result = task.result()
        try:
            if self._on_done is not None:
                self._on_done(self)
            if self._on_failed is not None and self._error is not None and not task.cancelled():
                self._on_failed(self)
        finally:
            self._done.set()
            self._async_done.set()      # мы в потоке цикла (done-callback) — будить задачные ожидания можно

    def debug_snapshot(self):
        return {'name': self._name, 'done': self._done.is_set(), 'scheduled': self._task is not None,
                'failed': self._error is not None}


def _create(handle, fn, args, loop):
    coro = fn(*args)
    if not asyncio.iscoroutine(coro):
        raise TypeError(f'тело задачи «{handle.name}» — async def (корутина), получено {type(coro).__name__}')
    task = loop.create_task(coro, name=handle.name)
    handle._task = task
    task.add_done_callback(handle._finish)
    return task


def schedule_task(handle, fn, args, loop, context):
    """Поставить `fn(*args)` задачей в `loop` с контекстом `context` — из потока цикла или из чужого.

    Из потока цикла задача создаётся сразу (и `handle.task` уже есть на выходе); из чужого потока —
    через `call_soon_threadsafe`, задача появится на ближайшем такте цикла. Контекст копируется на
    задачу: у каждой — свой, чужие кадры между задачами не текут.
    """
    if not isinstance(handle, TaskHandle):
        raise TypeError('schedule_task ждёт TaskHandle')
    if not callable(fn):
        raise TypeError('schedule_task ждёт вызываемое тело задачи')
    if not isinstance(context, contextvars.Context):
        raise TypeError('context — contextvars.Context (снимок контекста постановки)')
    if loop.is_closed():
        raise RuntimeError(f'цикл закрыт: задачу «{handle.name}» ставить некуда')
    own = context.copy()
    if running_loop_or_none() is loop:
        return own.run(_create, handle, fn, args, loop)
    loop.call_soon_threadsafe(_create, handle, fn, args, loop, context=own)
    return None


def spawn_task(fn, *args, name, loop=None, on_done=None):
    """Создать ручку и сразу поставить задачу в `loop` (по умолчанию — текущий работающий цикл)."""
    if loop is None:
        loop = running_loop_or_none()
        if loop is None:
            raise RuntimeError(f'spawn_task «{name}»: работающего цикла нет — некуда ставить задачу')
    handle = TaskHandle(name, on_done)
    schedule_task(handle, fn, args, loop, contextvars.copy_context())
    return handle
