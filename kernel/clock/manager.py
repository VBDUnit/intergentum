# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Грубые часы ядра и секундомер (заход К-2 ТЗ 2.6; вердикты архитектора В1 и В6).

Зачем. Время — внешний мир, его ядро узнаёт только актами `sys.time.*`, а тело тула без флага внешнего взаимодействия
актов не зовёт вовсе (В1: «атомарный акт» не значит «безобидный»). При этом сроки нужны всем: таймаут ожидания,
прогресс «прошло N из M секунд», интервал правки сообщения, календарное «сейчас» для проверок по дате. Решение — ядро само раз в период зовёт акты времени и кладёт
результат в одно поле; читатели берут поле без актов. Объявленная точность — ± период (настройка
`kernel_clock_period_ms`, по умолчанию 1000 мс).

Снимок `CoarseTime` неизменяем и подменяется целиком одной записью ссылки: читатель из любого потока видит либо прежний
снимок, либо новый — порванного «монотонные от одного такта, рабочие от другого» нет. Замков на пути чтения нет.

Секундомер `KernelStopwatch` (В6) считает по грубым **рабочим** часам (`sys.time.work`: монотонные без времени на
паузе мира), поэтому пауза его замораживает: 1 с работы + пауза + 1 с работы = 2 с. Гарантия срока — «не раньше»:
точкой отсчёта берётся не снимок на момент создания (он мог быть снят почти период назад), а первый такт ПОСЛЕ
создания — он заведомо позже создания, и прошедшее по секундомеру никогда не превышает настоящего. Поэтому
вырожденного случая «срок в один период прождал ноль» нет: срок наступает не раньше заказанного и не позже
заказанного плюс три периода (один — до точки отсчёта, один — грубость такта, один — квант ожидания).

Ожидание `wait_async(event)` — цикл Правила 3: квант равен периоду часов, между квантами — срок, событие и предикат
актуальности (ядро живо, вызывающий не передумал). Вечного ожидания нет: без срока и без события — отказ.
"""
#: MECHANISM: Грубые часы ядра и секундомер
import dataclasses
import datetime

from kernel import system_acts
from kernel.atomic import atomic_operation
from kernel.clock.errors import ClockWaitAbandonedError
from kernel.notifications import SEVERITY_ERROR
from kernel.subsystem import KernelSubsystem
from kernel.tasks import spawn_detached_kernel_task, stop_kernel_timer_async
from sync.async_floor import AsyncManualResetEvent
from sync.collections_concurrent import ConcurrentQueue
from sync.timers import AsyncPeriodicTimer

#: Миллисекунд в секунде — перевод настройки периода в секунды таймера.
MS_PER_SECOND = 1000


@dataclasses.dataclass(frozen=True, slots=True)
class CoarseTime:
    """Снимок грубых часов: монотонные секунды, рабочие секунды (без паузы мира), номер такта, период в секундах и
    календарное местное время с поясом (`local`, тот же такт). Точность — ± период; номер такта растёт на единицу за
    такт и годится как «часы» там, где важен порядок. Сроки и длительности — по `monotonic` / `work` (секундомер):
    календарное время прыгает (синхронизация, ручной перевод часов), сроки по нему ломаются; `local` — для «какое
    сейчас число и время» без акта (деревья `dt.*` у тех, кому акт времени не положен). Штамп момента в ленту —
    по-прежнему актом: грубость ± период там не нужна."""
    monotonic: float
    work: float
    tick: int
    period: float
    local: datetime.datetime | None             # `None` — только до старта подсистемы (актов ещё нет)


class KernelStopwatch:
    """Секундомер по грубым рабочим часам: `elapsed` — нижняя оценка прошедшего (никогда не завышает), `remaining`,
    `expired`, `restart()`, `wait_async(event)`. Создаётся дверью `kernel_create_stopwatch_atomic`, не напрямую."""

    __slots__ = ('_clock', '_timeout', '_created_tick', '_origin')

    def __init__(self, clock, timeout):
        self._clock = clock
        self._timeout = timeout
        self._created_tick = None
        self._origin = None
        self._reset()

    def _reset(self):
        """Точка отсчёта будет взята на первом такте после этого момента (см. шапку файла)."""
        self._origin = None
        self._created_tick = self._clock.now.tick
        self._clock._pending.enqueue(self)

    def _arm(self, now):
        """Такт часов: первый снимок, снятый позже создания, становится точкой отсчёта."""
        if self._origin is None and now.tick > self._created_tick:
            self._origin = now.work

    @property
    def timeout(self):
        """Срок в секундах либо `None` — секундомер без срока (только меряет)."""
        return self._timeout

    @property
    def period(self):
        """Период часов — он же квант ожидания и грубость показаний."""
        return self._clock.now.period

    @property
    def elapsed(self):
        """Прошедшие рабочие секунды — нижняя оценка: до первого такта после создания — 0."""
        origin = self._origin
        if origin is None:
            return 0.0
        passed = self._clock.now.work - origin
        return passed if passed > 0.0 else 0.0

    @property
    def remaining(self):
        """Остаток срока (не меньше нуля); без срока — `None`."""
        if self._timeout is None:
            return None
        left = self._timeout - self.elapsed
        return left if left > 0.0 else 0.0

    @property
    def expired(self):
        """Срок вышел (по грубым рабочим часам). Без срока — никогда."""
        return self._timeout is not None and self.elapsed >= self._timeout

    def restart(self):
        """Начать отсчёт заново с тем же сроком."""
        self._reset()

    async def wait_async(self, event=None, *, sanity=None):
        """Ждать события либо срока: `True` — событие взведено (`event.is_set()`), `False` — срок вышел. Без срока и без
        события — `ValueError` (вечного ожидания нет). Между квантами (квант — период часов) проверяется актуальность:
        ядро мертво либо `sanity()` вернул ложь — `ClockWaitAbandonedError`. Пауза мира срок не двигает: ожидание
        продолжается, пока мир стоит, и доходит остаток после снятия. Отмена задачи проходит сквозь ожидание штатно."""
        if event is None and self._timeout is None:
            raise ValueError('секундомер без срока ждать нечего: дайте событие либо создайте секундомер со сроком')
        if sanity is not None and not callable(sanity):
            raise TypeError('sanity — вызываемый без аргументов, отвечающий «ждать ли дальше»')
        waited = event if event is not None else AsyncManualResetEvent(name='clock.stopwatch.sleep')
        kernel = self._clock._kernel
        while True:
            if event is not None and event.is_set():
                return True
            if self.expired:
                return False
            if not kernel.is_alive():
                raise ClockWaitAbandonedError('ожидание секундомера брошено: ядро завершено')
            if sanity is not None and not sanity():
                raise ClockWaitAbandonedError('ожидание секундомера брошено: предикат актуальности ответил «нет»')
            if await waited.try_wait_for(self.period) and event is not None:
                return True

    def debug_snapshot(self):
        return {'timeout': self._timeout, 'elapsed': self.elapsed, 'expired': self.expired, 'armed': self._origin is not None}


class KernelClock(KernelSubsystem):
    """Подсистема грубых часов: один снимок `CoarseTime`, такт — `AsyncPeriodicTimer` с периодом из настройки;
    стартует сразу после менеджера актов (время ядро узнаёт только актами), такты идут с сигнала «цикл запущен»."""

    def __init__(self, kernel):
        super().__init__(kernel, 'clock')
        self._period = kernel.settings.kernel_clock_period_ms / MS_PER_SECOND
        self._now = CoarseTime(0.0, 0.0, 0, self._period, None)     # до `_start` актов нет: календарного времени тоже
        #: Секундомеры, ждущие точки отсчёта: очередь «писатель → такт», такт выгребает целиком.
        self._pending = ConcurrentQueue('clock.pending')
        self._timer = None

    # --- сборка ---

    def _start(self):
        self._now = self._sample(0)
        self._timer = AsyncPeriodicTimer(self._period, self._tick_async, name='clock.tick',
                                         sanity=self._kernel.is_alive, on_error=self._tick_failed)

    def _on_event_loop_attached(self, loop):
        self._timer.start(loop, spawn=spawn_detached_kernel_task)
        return 0

    async def _shutdown_async(self):
        await stop_kernel_timer_async(self._kernel, self._timer)

    def _shutdown(self):
        timer = self._timer
        if timer is not None and timer.is_running():
            timer.stop()

    # --- такт ---

    def _sample(self, tick):
        # Рабочие — первыми: они считаются из монотонных вычитанием простоя, и снятые раньше монотонных никогда их не
        # обгоняют — читатель не увидит «рабочих больше монотонных».
        work = system_acts.work()
        monotonic = system_acts.monotonic()
        return CoarseTime(monotonic, work, tick, self._period, system_acts.local_datetime())

    async def _tick_async(self, woken):
        now = self._sample(self._now.tick + 1)
        self._now = now
        for watch in self._pending.drain():
            watch._arm(now)

    def _tick_failed(self, error):
        self._notify(SEVERITY_ERROR, 'clock.tick_failed', f'такт грубых часов упал: {error!r}')

    # --- чтение ---

    @property
    def now(self):
        """Текущий снимок (одно чтение ссылки, без замка и без актов)."""
        return self._now

    @atomic_operation('clock.get_coarse_time')
    def kernel_get_coarse_time_atomic(self):
        """Снимок грубых часов `CoarseTime(monotonic, work, tick, period, local)` — без обращения к внешнему миру,
        точность ± период. Для записи момента в ленту время берётся актами, не отсюда."""
        return self._now

    @atomic_operation('clock.create_stopwatch')
    def kernel_create_stopwatch_atomic(self, timeout=None):
        """Секундомер по грубым рабочим часам (пауза мира его замораживает): `timeout` — срок в секундах (конечное
        число > 0) либо `None` — без срока. Все сроки и длительности мира в модулях — только им."""
        if timeout is not None:
            if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not 0 < timeout < float('inf'):
                raise ValueError(f'срок секундомера — конечные секунды > 0 либо None, получено {timeout!r}')
            timeout = float(timeout)
        return KernelStopwatch(self, timeout)

    def debug_snapshot(self):
        snapshot = super().debug_snapshot()
        timer = self._timer
        snapshot.update(now=dataclasses.asdict(self._now), running=timer is not None and timer.is_running(),
                        stopped=timer is None or timer.is_stopped(), pending=len(self._pending))
        return snapshot
