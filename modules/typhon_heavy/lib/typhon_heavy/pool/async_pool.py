# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)

"""Асинхронный пул процессов-исполнителей (слой 8) — рубеж защиты, а не служебная мелочь.

## Почему асинхронный

Методы интерфейса запуска асинхронны, потому что процессы и трубы асинхронны по природе.
Если пул при этом остаётся синхронным, кто-то должен их соединять, и вариантов два:

    ПЛОХО   пул заводит свой цикл событий на каждый вызов — медленно, и конфликтует
            с циклом вызывающего
    ХОРОШО  пул сам становится асинхронным, синхронный вызов — тонкая обёртка сверху

Раньше было наоборот: настоящая работа синхронная, асинхронный вход уводил её в поток. Это
работало, но описывало происходящее неверно — и означало поток, который просто стоит.

## Инварианты сохранены дословно

Это не переписывание логики, а перевод на асинхронные примитивы логики прежнего синхронного
пула на потоках. Его больше нет: синхронный путь исполняет эту же работу через дверь хоста
(`run_blocking`). Все пять жёстких инвариантов действуют здесь без изменений:

  1. **Потолок по построению.** Число живых исполнителей не превысит `max_workers` ни при
     какой гонке: место берётся атомарно под блокировкой, а не «проверил, потом запустил».
  2. **Занятое место освобождается ВСЕГДА** — задача идёт в `try/finally`. Мёртвый
     исполнитель освобождает место так же, как живой, поэтому ожидающий не зависнет.
  3. **Блокировка держится только на короткий учёт.** Запуск процесса и прогон задачи —
     медленный ввод-вывод — идут ВНЕ блокировки.
  4. **Никакой лавины запусков:** запуск только заняв место, плюс предохранитель от петли
     падений и ограниченное число повторов на разовый сбой.
  5. **Самовосстановление:** фоновая уборка сверяет учёт с реальностью и проводит усушку.

## Чем асинхронная версия отличается механически

    threading.Condition   →  условие из двери хоста (`make_condition`)
    BoundedSemaphore      →  счётчик под тем же условием
    поток-сборщик         →  фоновая задача из двери (`start_background`)
    time / sleep          →  `monotonic` / `sleep` двери

Пул не обращается к стандартной библиотеке за временем, сном, примитивами и фоном: всё это
даёт дверь хоста, с которой пул создан (`host`, по умолчанию `host.get_host()`).

`BoundedSemaphore` заменён явным счётчиком не по прихоти: в asyncio нет ограниченного
семафора, ловящего лишнее освобождение, поэтому проверка «не выпустили больше, чем заняли»
делается руками и с внятным сообщением.
"""

import asyncio

from .async_process import AsyncWorkerProcess, DEFAULT_TIMEOUT_SECONDS, SPAWN_TIMEOUT_SECONDS
from ..core_channel import DEFAULT_TIMEOUT_SECONDS as CORE_REQUEST_TIMEOUT_SECONDS
from ..errors import TyphonError, worker_crashed
from ..evaluator import RunResult
from ..host import get_host


class AsyncWorkerPool(object):
    """Асинхронный ленивый пул исполнителей."""

    def __init__(self, worker_factory=None, max_workers=16, idle_keep=4, idle_period=240.0,
                 reaper_interval=15.0, task_timeout=DEFAULT_TIMEOUT_SECONDS,
                 spawn_timeout=SPAWN_TIMEOUT_SECONDS, breaker_window=30.0,
                 breaker_threshold=8, spawn_retries=2, spawn_backoff=0.1, io=None,
                 core_request_timeout=CORE_REQUEST_TIMEOUT_SECONDS, host=None):
        self._factory = worker_factory or self._make_real_worker
        self._max = max_workers
        self._idle_keep = idle_keep
        self._idle_period = idle_period
        self._reaper_interval = reaper_interval
        self._task_timeout = task_timeout
        self._spawn_timeout = spawn_timeout
        self._breaker_window = breaker_window
        self._breaker_threshold = breaker_threshold
        self._spawn_retries = spawn_retries
        self._spawn_backoff = spawn_backoff
        self._io = io
        # Сколько ждать ответа обработчика запросов ядра (`configure(core_request_timeout=)`).
        # Было: настройка принималась, а исполнитель ждал зашитые 30 секунд.
        self._core_request_timeout = core_request_timeout
        self._host = host or get_host()

        self._cond = self._host.make_condition()
        self._taken = 0                       # занятых мест (потолок по построению)
        self._total = 0                       # живых исполнителей
        self._free = []                       # простаивающие живые
        self._oversized_since = None
        self._spawn_failures = []
        self._closed = False
        self._reaper = None
        self._reaper_sleeping = False

    async def _make_real_worker(self):
        worker = await AsyncWorkerProcess.start(io=self._io, spawn_timeout=self._spawn_timeout,
                                                host=self._host)
        # Предел ожидания обработчика ставится исполнителю при выдаче из пула: у
        # `AsyncWorkerProcess` он — поле, а не параметр запуска.
        worker._core_timeout = self._core_request_timeout
        return worker

    # ───────── публичное ─────────

    async def submit(self, source, serotonin, inputs=None, timeout=None, mode="run",
                     creates=None, options=None, on_core_request=None, on_output=None):
        """Прогнать одну задачу. Всегда возвращает RunResult, наружу не бросает."""
        if timeout is None:
            timeout = self._task_timeout
        self._ensure_reaper()
        try:
            worker = await self._checkout()
        except TyphonError as e:
            return RunResult(False, None, 0, e)
        try:
            return await worker.run_task(source, serotonin, inputs, timeout, mode,
                                         creates, options, on_core_request, on_output)
        finally:
            await self._checkin(worker)        # место возвращается ВСЕГДА

    async def close(self):
        """Закрыть пул: остановить уборку, снять простаивающих. Занятые снимутся при возврате."""
        await self._close_idle()
        if self._reaper is not None:
            # Уборщик мог уже забрать процесс из _free. Не прерывать закрытие его труб.
            if self._reaper_sleeping:
                self._reaper.cancel()
            await self._reaper
            self._reaper = None

    async def _close_idle(self):
        async with self._cond:
            self._closed = True
            to_close = self._free
            self._free = []
            for _ in to_close:
                self._free_slot()
            self._cond.notify_all()
        for w in to_close:
            await self._safe_close(w)

    async def stats(self):
        async with self._cond:
            return {"total": self._total, "free": len(self._free), "closed": self._closed}

    # ───────── учёт мест (только под блокировкой) ─────────

    def _take_slot(self):
        if self._taken >= self._max:
            return False
        self._taken += 1
        self._total += 1
        return True

    def _free_slot(self):
        self._taken -= 1
        self._total -= 1
        if self._taken < 0:
            # Синхронный пул ловил это BoundedSemaphore'ом. В asyncio такого нет, поэтому
            # проверяем руками: освобождение незанятого места означает ошибку в самом пуле,
            # и молчать о ней нельзя — она проявилась бы превышением потолка.
            self._taken = 0
            raise worker_crashed("внутренняя ошибка пула: освобождено больше мест, чем занято")

    def _breaker_open_locked(self):
        now = self._host.monotonic()
        self._spawn_failures = [t for t in self._spawn_failures if now - t < self._breaker_window]
        return len(self._spawn_failures) >= self._breaker_threshold

    # ───────── выдача и возврат ─────────

    async def _checkout(self):
        while True:
            async with self._cond:
                if self._closed:
                    raise worker_crashed("пул закрыт")
                # 1) переиспользовать живого простаивающего
                while self._free:
                    w = self._free.pop()
                    if w.is_alive():
                        return w
                    self._free_slot()          # втихую умер — освободить место
                    await self._safe_kill(w)
                # 2) предохранитель от петли падений
                if self._breaker_open_locked():
                    raise worker_crashed(
                        "пул временно не запускает исполнителей (серия неудачных запусков)")
                # 3) есть место — занять и выйти на запуск ВНЕ блокировки
                if self._take_slot():
                    break
                # 4) мест нет — ждать освобождения
                await self._cond.wait()
        # От взятия места до передачи воркера в submit за оба отвечает выдача.
        worker = None
        try:
            worker = await self._spawn()
            async with self._cond:
                self._spawn_failures = []
            return worker
        except BaseException:
            async with self._cond:
                self._free_slot()
                self._cond.notify_all()
            if worker is not None:
                await self._safe_kill(worker)
            raise

    async def _spawn(self):
        # Запуск вне блокировки, с ограниченным числом повторов.
        for attempt in range(self._spawn_retries + 1):
            try:
                return await self._factory()
            except Exception:                                  # noqa: BLE001
                async with self._cond:
                    self._spawn_failures.append(self._host.monotonic())
                if attempt < self._spawn_retries:
                    await self._host.sleep(self._spawn_backoff)
        raise worker_crashed("не удалось запустить исполнителя")

    async def _checkin(self, worker):
        to_kill = None
        async with self._cond:
            if (not self._closed) and worker.is_alive():
                self._free.append(worker)
                if len(self._free) > self._idle_keep and self._oversized_since is None:
                    self._oversized_since = self._host.monotonic()
            else:
                self._free_slot()
                to_kill = worker
            self._cond.notify()
        if to_kill is not None:
            await self._safe_kill(to_kill)

    # ───────── фоновая уборка ─────────

    def _ensure_reaper(self):
        """Запустить уборку при первой задаче.

        Не в конструкторе: там ещё может не быть работающего цикла событий, и создание
        задачи упало бы. Пул при этом должен конструироваться где угодно."""
        if self._reaper is None and not self._closed:
            try:
                self._reaper = self._host.start_background(self._reaper_loop(),
                                                          "typhon-heavy: уборка пула")
            except RuntimeError:
                self._reaper = None            # цикла нет — уборка появится позже

    async def _reaper_loop(self):
        while not self._closed:
            try:
                self._reaper_sleeping = True
                try:
                    await self._host.sleep(self._reaper_interval)
                finally:
                    self._reaper_sleeping = False
                await self._reap_once()
            except asyncio.CancelledError:
                # asyncio.run отменяет фон перед закрытием цикла. Это последняя возможность
                # дочитать трубы, если владелец не вызвал aclose. Самого себя здесь не ждём.
                if not self._closed:
                    await self._close_idle()
                return
            except Exception:                                  # noqa: BLE001
                pass                    # уборка не должна умирать никогда

    async def _reap_once(self):
        to_close = []
        async with self._cond:
            if self._closed:
                return
            alive = []
            for w in self._free:
                if w.is_alive():
                    alive.append(w)
                else:
                    self._free_slot()
                    to_close.append(w)
            self._free = alive
            now = self._host.monotonic()
            if len(self._free) > self._idle_keep:
                if self._oversized_since is None:
                    self._oversized_since = now
                elif now - self._oversized_since >= self._idle_period:
                    victim = self._free.pop()
                    self._free_slot()
                    to_close.append(victim)
                    self._oversized_since = now
            else:
                self._oversized_since = None
            if to_close:
                self._cond.notify_all()
        for w in to_close:
            await self._safe_close(w)

    @staticmethod
    async def _safe_kill(worker):
        try:
            await worker.kill()
        except Exception:                                      # noqa: BLE001
            pass

    @staticmethod
    async def _safe_close(worker):
        try:
            await worker.close()
        except Exception:                                      # noqa: BLE001
            pass
