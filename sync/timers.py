# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`AsyncPeriodicTimer` — периодический вызов корутины с досрочной побудкой (арх 006 §3; навык §5.3).

Единственная форма периодического фона в системе: «ждать сигнал не дольше периода, проснуться в любом
случае, позвать обратный вызов, повторить». Вечного ожидания нет: период разбит на кванты, после каждого
кванта спрашивается `sanity` («ждать ещё осмысленно?»), «нет» — таймер останавливается сам. Вызовы обратного
вызова никогда не накладываются: следующий период отсчитывается после завершения предыдущего вызова.
Периодического ожидания через `asyncio.sleep` в ядре нет — вместо него этот класс (вердикт архитектора 1.6).

Многопоточность: `poke()` и `stop()` зовутся из любого потока — сигнал доставляется в поток цикла переходом слоя
(`AsyncAutoResetEvent.set_from_thread`); из самого цикла — напрямую. Состояние таймера («остановлен», «побудка до старта»)
меняется одним присваиванием булева флага; читается в потоке цикла.
"""
import asyncio

from sync.async_floor import AsyncAutoResetEvent
from sync.base import resolve_quantum, validate_sanity
from sync.tasks import spawn_task


class AsyncPeriodicTimer:
    """Периодический таймер асинхронного этажа: `start(loop)`, `poke()`, `stop()`."""

    def __init__(self, period, callback, *, name, sanity, quantum=None, on_error=None):
        if not isinstance(period, (int, float)) or period <= 0:
            raise ValueError(f'период таймера — положительные секунды, получено {period!r}')
        if not callable(callback):
            raise TypeError('обратный вызов таймера — async def (корутина) от одного аргумента woken: bool')
        if not (asyncio.iscoroutinefunction(callback)
                or asyncio.iscoroutinefunction(getattr(type(callback), '__call__', None))):
            raise TypeError(f'обратный вызов таймера «{name}» — async def, получено {type(callback).__name__}')
        if not isinstance(name, str) or not name:
            raise TypeError('имя таймера обязательно — по нему задача видна в диагностике и ошибках')
        validate_sanity(sanity)
        if on_error is not None and not callable(on_error):
            raise TypeError('on_error — вызываемый обработчик исключения обратного вызова или None')
        if quantum is not None:
            resolve_quantum(quantum)
        self._period = float(period)
        self._callback = callback
        self._name = name
        self._sanity = sanity
        self._quantum = quantum
        self._on_error = on_error
        self._event = AsyncAutoResetEvent(name=f'timer-poke:{name}')
        self._loop = None
        self._handle = None
        self._stopped = False
        self._poked_early = False       # побудка до старта: первый период не ждётся
        self._ticks = 0
        self._pokes = 0
        self._running = False

    # --- свойства ---

    @property
    def name(self):
        return self._name

    @property
    def period(self):
        return self._period

    @property
    def ticks(self):
        """Сколько раз обратный вызов завершился (успехом или ошибкой, отданной в `on_error`)."""
        return self._ticks

    def is_running(self):
        return self._running

    def is_stopped(self):
        return self._stopped

    @property
    def handle(self):
        """Ручка задачи таймера после `start()` или `None`."""
        return self._handle

    # --- управление ---

    def start(self, loop, *, spawn=None):
        """Поставить задачу таймера в `loop`; `spawn` — фабрика задач (ядро даёт свою, с кадром «задача»)."""
        if self._handle is not None:
            raise RuntimeError(f'таймер «{self._name}» уже запущен')
        if self._stopped:
            raise RuntimeError(f'таймер «{self._name}» остановлен: повторный запуск не предусмотрен')
        self._loop = loop
        self._running = True
        spawner = spawn if spawn is not None else spawn_task
        self._handle = spawner(self._run, name=f'timer:{self._name}', loop=loop)
        return self._handle

    def poke(self):
        """Досрочная побудка: ближайшее ожидание завершается, обратный вызов получает `woken=True`."""
        self._pokes += 1
        loop = self._loop
        if loop is None:
            self._poked_early = True
            return
        # Цикл уже закрыт (False): будить некого, таймер мёртв вместе с циклом.
        self._event.set_from_thread(loop)

    def stop(self):
        """Остановить: флаг плюс побудка; задача завершается на ближайшей точке проверки. Идущий вызов не ждётся —
        там, где после остановки снимается то, чем вызов пользуется, нужен `stop_async`."""
        self._stopped = True
        self.poke()

    async def stop_async(self, *, within, clock, alive=None, quantum=None):
        """Остановить, отменить идущий вызов и дождаться конца задачи квантами не дольше `within` секунд по часам
        `clock` (и пока `alive()`, если дан): владелец снимает свои ресурсы после — вызов их уже не застанет.
        Часы и предикат даёт вызывающий: слой сам в мир не ходит. Отменённый вызов сворачивается на ближайшем
        ожидании; не свернулся к сроку — `WaitExhaustedError` (решает вызывающий). Отменяют саму остановку — отмена
        летит наверх. Не запущен или уже завершён — только флаг остановки."""
        self.stop()
        handle = self._handle
        if handle is None or handle.is_done():
            return
        handle.cancel()
        try:
            await handle.result_within_async(within, clock, quantum, alive=alive)
        except asyncio.CancelledError:
            if not handle.is_done():
                raise                                   # отменяют саму остановку, а не вызов таймера

    # --- задача ---

    async def _wait_period(self):
        """Ждать побудку не дольше периода квантами; `True` — разбудили, `False` — период истёк.

        Между квантами — `sanity`: «нет» означает «мир кончился», таймер останавливается сам (это штатный
        конец фона, не ошибка ожидания)."""
        if self._poked_early:
            self._poked_early = False
            return True
        quantum = resolve_quantum(self._quantum)
        remaining = self._period
        while True:
            if self._stopped:
                return False
            slice_ = quantum if quantum < remaining else remaining
            if await self._event.try_wait_for(slice_):
                return True
            remaining -= slice_
            if remaining <= 0:
                return False
            if not self._sanity():
                self._stopped = True
                return False

    async def _run(self):
        try:
            while not self._stopped:
                woken = await self._wait_period()
                if self._stopped:
                    return
                try:
                    await self._callback(woken)
                except asyncio.CancelledError:
                    raise
                except Exception as error:      # исключение фона не глотается: отдаётся владельцу или летит наверх
                    if self._on_error is None:
                        raise
                    self._on_error(error)
                finally:
                    self._ticks += 1
        finally:
            self._running = False

    def debug_snapshot(self):
        return {'name': self._name, 'period': self._period, 'running': self._running, 'stopped': self._stopped,
                'ticks': self._ticks, 'pokes': self._pokes, 'event': self._event.debug_snapshot()}
