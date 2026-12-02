# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Обёртки потоков — единственная дверь в многопоточность (арх 006 §6а; навык §5.7).

`spawn_thread(fn, *, sanity, name)` — поток; `run_in_pool(fn) → PoolTask` — задача единственного пула
потоков слоя; `run_blocking(fn, *, sanity, quantum)` — из корутины исполнить блокирующую функцию в
потоке (то, ради чего тянутся к `asyncio.to_thread`). Все три копируют `contextvars`
(`copy_context`: кадры `ActionContext` и флаги ядра едут в поток), регистрируют поток в диагностике
слоя, дают ожиданию результата Правило 3.

Многопоточность: результат/исключение задачи пишутся ДО взведения события «готово» — читатель, которого
событие разбудило, видит их по happens-before `Event.set`/`wait`. Исключение тела не глотается: оно
хранится и поднимается тому, кто ждёт результат; ядро на своих границах ловит его само.
`sanity` при запуске — предикат актуальности потока: «эта работа ещё нужна?»; тело спрашивает его
через `current_thread_wanted()`, диагностика показывает «поток жив, но не нужен».
"""
import asyncio
import contextvars
import threading

from sync import debug, settings
from sync.base import LEVEL_DEFAULT, WaitablePrimitive, running_loop_or_none, validate_sanity
from sync.locks import Lock
from sync.queues import BlockingQueue
from sync.signals import ManualResetEvent

_local = threading.local()


class _ThreadExit(WaitablePrimitive):
    """Ожидание выхода потока ОС как примитив слоя: один шаг — `join` на квант; держателя нет (ждём не замок)."""

    kind = 'ThreadExit'

    def __init__(self, thread, name):
        super().__init__(f'thread-exit:{name}', floor_check=False)
        self._thread = thread

    def _try_once(self, timeout):
        if timeout > 0:
            self._thread.join(timeout)
        return not self._thread.is_alive()


class ThreadHandle:
    """Ручка потока, запущенного `spawn_thread`: `join`/`result` по Правилу 3, `wanted()`."""

    def __init__(self, name, sanity):
        self._name = name
        self._sanity = sanity
        self._done = ManualResetEvent(name=f'thread-done:{name}')
        self._result = None
        self._error = None
        self._ident = 0
        self._thread = None
        self._loop = None
        self._async_done = None

    @property
    def name(self):
        return self._name

    @property
    def ident(self):
        return self._ident

    def wanted(self):
        """Актуальность работы по `sanity`, заданному при запуске."""
        return bool(self._sanity())

    def is_done(self):
        """Поток завершён целиком: тело вернулось И поток ОС вышел (то же обещание, что у `join`)."""
        thread = self._thread
        return self._done.is_set() and (thread is None or not thread.is_alive())

    def join(self, sanity, quantum=None):
        """Дождаться завершения по Правилу 3 (исключение тела здесь не поднимается — см. `result`).

        Завершение — это выход потока ОС, а не только возврат тела: событие «готово» взводится в `finally`
        обёртки, пока поток ещё жив, и между взводом и выходом `threading.Thread.is_alive()` остаётся истиной.
        Кто после `join` смотрит на живость потока (проверка живых держателей замков), иначе увидел бы
        покойника живым — на свободно-поточной сборке это окно видно постоянно (CI 3.13t). Поэтому после
        события дожидаемся выхода потока тем же Правилом 3: окно — микросекунды, квант — потолок шага.
        """
        validate_sanity(sanity)
        self._done.wait(sanity, quantum)
        thread = self._thread
        if thread is None or not thread.is_alive():
            return
        # Ожидание выхода — тем же циклом Правила 3 базы слоя, не своим (ТЗ 1.15ж, пакет 2.13: старые-14).
        exit_wait = _ThreadExit(thread, self._name)
        exit_wait._wait(sanity, quantum, exit_wait._try_once, what='выход потока', graph=False)

    def result(self, sanity, quantum=None):
        """Дождаться и вернуть результат; исключение тела поднимается здесь."""
        self.join(sanity, quantum)
        if self._error is not None:
            raise self._error
        return self._result

    async def result_async(self, sanity, quantum=None):
        """То же из корутины: ожидание — асинхронным этажом, поток лупа не блокируется.

        Обещание — «результат готов», не «поток ОС вышел»: дождаться выхода потока из лупа нечем, не
        блокируя его. Кому нужен именно выход потока — `join` из потока (например, через `run_blocking`).
        """
        validate_sanity(sanity)
        if self._async_done is None:
            raise RuntimeError(f'result_async «{self._name}»: задача создана не из потока event loop — '
                               f'ждать её из корутины нечем; используй result() из потока')
        await self._async_done.wait(sanity, quantum)
        if self._error is not None:
            raise self._error
        return self._result

    def _bind_loop(self):
        loop = running_loop_or_none()
        if loop is not None:
            from sync.async_floor import AsyncManualResetEvent
            self._loop = loop
            self._async_done = AsyncManualResetEvent(name=f'thread-done-async:{self._name}')

    def _finish(self, result, error):
        self._result = result
        self._error = error
        self._done.set()
        loop = self._loop
        if loop is not None:
            # Луп уже закрыт (False) — ждать результата из корутины некому; поточный `result()` работает.
            self._async_done.set_from_thread(loop)

    def debug_snapshot(self):
        return {'name': self._name, 'ident': self._ident, 'done': self._done.is_set(),
                'wanted': self.wanted(), 'failed': self._error is not None}


def _runner(handle, fn, args, context):
    _local.handle = handle
    result = error = None
    try:
        result = context.run(fn, *args)
    except BaseException as caught:          # не глотаем: храним и поднимаем ожидающему (§4.4)
        error = caught
    finally:
        debug.unregister_thread(handle._ident)
        handle._finish(result, error)


def spawn_thread(fn, *, sanity, name, args=(), daemon=True):
    """Запустить поток с копией контекста; вернуть `ThreadHandle`."""
    validate_sanity(sanity)
    if not callable(fn):
        raise TypeError('spawn_thread ждёт вызываемое тело потока')
    if not isinstance(name, str) or not name:
        raise TypeError('имя потока обязательно — по нему поток виден в диагностике и ошибках')
    handle = ThreadHandle(name, sanity)
    handle._spawned_by = debug.thread_label()
    handle._bind_loop()
    context = contextvars.copy_context()
    thread = threading.Thread(target=_runner, args=(handle, fn, tuple(args), context), name=name, daemon=daemon)
    thread.start()
    # Регистрация — в РОДИТЕЛЬСКОМ потоке, до возврата ручки: обёртка обещает «поток зарегистрирован», а
    # регистрация изнутри нового потока опаздывает на настоящем параллелизме (CI 3.13t). `ident` известен
    # сразу после `start()`.
    handle._ident = thread.ident
    handle._thread = thread
    debug.register_thread(handle._ident, handle.name, handle._spawned_by)
    return handle


def current_thread_wanted():
    """Из тела потока: актуальна ли ещё его работа (по `sanity` запуска); вне наших потоков — `True`."""
    handle = getattr(_local, 'handle', None)
    return True if handle is None else handle.wanted()


class PoolTask(ThreadHandle):
    """Задача пула потоков: та же ручка, исполняется воркером пула."""

    def __init__(self, name, fn, args, context):
        super().__init__(name, current_thread_wanted)
        self._fn = fn
        self._args = args
        self._context = context

    def _run(self):
        result = error = None
        try:
            result = self._context.run(self._fn, *self._args)
        except BaseException as caught:      # см. _runner
            error = caught
        finally:
            # Тело и аргументы после исполнения не нужны: ручку держит ждущий результата, и они жили бы с ней.
            self._fn = self._args = self._context = None
            self._finish(result, error)


class _ThreadPool:
    """Единственный пул потоков слоя: воркеры заводятся по спросу до потолка из настроек."""

    def __init__(self):
        # Внутренний замок пула: секция — постановка в очередь и пара счётчиков, наносекунды. Проверка этажей
        # выключена, как у замков коллекций слоя (вердикты 1.1 и 1.3): `run_blocking` зовётся из корутины, и
        # столкнуться на этом замке с воркером, отпускающим его через микросекунду, — законно; это не блокирующее
        # ожидание, ради которого правило этажей существует (найдено soak-тестом менеджера блоков, заход 1.6).
        self._lock = Lock('sync-thread-pool', level=LEVEL_DEFAULT, floor_check=False)
        self._queue = BlockingQueue('sync-thread-pool-queue')
        self._workers = 0
        self._idle = 0
        self._sequence = 0

    def submit(self, task):
        with self._lock.held(_pool_lock_sanity):
            self._queue.enqueue(task)
            if self._idle == 0 and self._workers < settings.current().thread_pool_max:
                self._workers += 1
                self._sequence += 1
                index = self._sequence
                spawn_thread(self._worker, sanity=_pool_lock_sanity, name=f'sync-pool-{index}')

    def _worker(self):
        while True:
            with self._lock.held(_pool_lock_sanity):
                self._idle += 1
            try:
                task = self._queue.dequeue(_pool_lock_sanity, settings.current().heavy_quantum)
            finally:
                with self._lock.held(_pool_lock_sanity):
                    self._idle -= 1
            task._run()
            # Отпустить исполненную задачу до ожидания следующей: иначе простаивающий воркер держит её результат
            # (найдено очисткой таблицы объектов пула воркеров, заход 1.11г).
            task = None

    def debug_snapshot(self):
        return {'workers': self._workers, 'idle': self._idle, 'queued': self._queue.size(),
                'max': settings.current().thread_pool_max}


def _pool_lock_sanity():
    # Воркер пула ждёт задач, пока жив процесс: ждать больше нечего только при остановке интерпретатора.
    return threading.main_thread().is_alive()


#: Пул — один на процесс (арх 006 §6а «пул потоков слоя — один»); заводится при первом обращении.
_pool = None
_pool_guard = threading.Lock()


def _the_pool():
    global _pool
    if _pool is None:
        with _pool_guard:
            if _pool is None:
                _pool = _ThreadPool()
    return _pool


def run_in_pool(fn, *args, name=None):
    """Отправить `fn(*args)` в пул с копией контекста; вернуть `PoolTask` (результат — по Правилу 3)."""
    if not callable(fn):
        raise TypeError('run_in_pool ждёт вызываемое тело задачи')
    task = PoolTask(name or getattr(fn, '__name__', 'pool-task'), fn, tuple(args), contextvars.copy_context())
    task._spawned_by = debug.thread_label()
    task._bind_loop()
    _the_pool().submit(task)
    return task


async def run_blocking(fn, *args, sanity, quantum=None):
    """Из корутины: исполнить блокирующую функцию в пуле и дождаться результата, не блокируя луп."""
    validate_sanity(sanity)
    task = run_in_pool(fn, *args)
    return await task.result_async(sanity, quantum)


async def run_blocking_joined(fn, *args, sanity):
    """Шаг с заимствованным изменяемым объектом. При прерывании вернуть владение после выхода рабочего тела."""
    validate_sanity(sanity)
    task = run_in_pool(fn, *args)
    try:
        return await task.result_async(sanity)
    finally:
        while not task.is_done():
            try:
                await task._async_done.wait(_pool_lock_sanity)
            except asyncio.CancelledError:
                # Повторная отмена при очистке не передаёт объект двум владельцам.
                continue


async def run_blocking_acquire(fn, *args, release, sanity, release_sanity, quantum=None):
    """Из корутины: получить ресурс блокирующей функцией в пуле (открыть файл, дескриптор) так, чтобы прерванное
    ожидание его не потеряло. Поток пула доделывает шаг и тогда, когда ожидающего отменили или его `sanity` сказал
    «нет»; у `run_blocking` полученный ресурс в этом случае уходит в никуда (незакрытый файл до сборщика). Здесь
    прерванный ожидающий дожидается конца шага по `release_sanity` — своему, не исходному: исходный уже сказал «нет»
    или задачу отменили, — отдаёт ресурс `release` в пуле и поднимает своё прерывание. Шаг упал сам — его ошибка, и
    отдавать нечего (ТЗ 1.15ж: утечка временного файла свопа при отмене достройки тела по дедлайну)."""
    validate_sanity(sanity)
    validate_sanity(release_sanity)
    if not callable(release):
        raise TypeError('run_blocking_acquire ждёт вызываемое release — кому отдать ресурс прерванного ожидания')
    task = run_in_pool(fn, *args)
    try:
        return await task.result_async(sanity, quantum)
    except BaseException:
        # Конец шага — успехом или его собственной ошибкой; ошибку шага здесь не поднимать: прерывание первично,
        # а упавшему шагу отдавать нечего.
        await task._async_done.wait(release_sanity, quantum)
        if task._error is None:
            await run_blocking(release, task._result, sanity=release_sanity, quantum=quantum)
        raise


def pool_snapshot():
    return _the_pool().debug_snapshot()
