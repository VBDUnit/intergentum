# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Воркер (ТЗ 1.11в §2.5; записка `design_worker_pool.md` §4): одна задача за раз, исполнение в отдельном процессе
или в текущем — бэкенд одного из двух видов с общим предком; вызовы воркера переадресуются бэкенду.

Хост-постметод (`post`) — функция текущего процесса, которую воркер зовёт после задачи всегда, при любом исходе, ровно
один раз, передавая `TaskOutcome`. В задачу он не кладётся: что едет, решает вид задачи (`kernel.workers.tasks`).

Идентичность: талоны процесса принадлежат тому, кто их получил (арх 041 §5), а задачи дают разные модули. Воркер
снимает контекст создателя при рождении; всё, что трогает процесс, исполняется задачей ядра, поставленной в этом
контексте, — вызывающий лишь ждёт её ручку. Идентичность не подменяется: работа исполняется там, где родилась.
"""
import asyncio
import contextvars
import dataclasses
import functools
import inspect
import os

from kernel import system_acts
from kernel.acts import names as act_names
from kernel.serialization.structural import (BODY_FILE_REF, DetachedUnpackContext, KernelUnpackContext, PackModes,
                                             RECIPIENT_PROCESS_WITHOUT_KERNEL, StructureError)
from kernel.tasks import schedule_or_defer_kernel_task
from kernel.transport import (KIND_ERROR, ChildProcess, NativeTransportProtocol, Transceiver, TransportClosedError,
                              TransportError)
from kernel.workers.errors import (RemoteProtocolError, RemoteTaskError, RemoteTaskTimeoutError, RemoteWorkerBusyError,
                                   RemoteWorkerDiedError, RemoteWorkerStoppedError)
from kernel.workers.executor import failure_of, resolve_callable, result_pack_modes
from kernel.workers.tasks import CallTask, ExitTask, TaskFailure, TaskResult
from sync.async_floor import AsyncManualResetEvent
from sync.errors import WaitExhaustedError
from sync.tasks import TaskHandle, spawn_task
from sync.threads import run_blocking

MODE_PROCESS = 'process'
MODE_IN_PROCESS = 'in_process'
MODES = (MODE_PROCESS, MODE_IN_PROCESS)

STOP_GRACEFUL = 'graceful'
STOP_EMERGENCY = 'emergency'
STOP_HYBRID = 'hybrid'
STOP_MODES = (STOP_GRACEFUL, STOP_EMERGENCY, STOP_HYBRID)
#: Умолчания ожидания выхода (решение архитектора): штатная остановка — 5 с, гибридная — 10 с до убийства.
GRACEFUL_STOP_TIMEOUT = 5.0
HYBRID_STOP_TIMEOUT = 10.0

OUTCOME_OK = 'ok'
OUTCOME_FAILED = 'failed'
OUTCOME_DIED = 'died'
OUTCOME_TIMEOUT = 'timeout'
OUTCOME_BROKEN = 'broken'
#: Исходы, после которых воркер пригоден к следующей задаче.
USABLE_OUTCOMES = (OUTCOME_OK, OUTCOME_FAILED)

#: Точка входа процесса-воркера (до-ядерный код вне `kernel/`): `python -m` с ней запускает сторону воркера.
EXECUTOR_MODULE = 'launch.worker'
#: Корень репозитория — рабочий каталог воркера: от него импортируются `kernel` и модули задач.
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))


@dataclasses.dataclass(frozen=True, slots=True)
class TaskOutcome:
    """Исход задачи для хост-постметода: статус и исключение (у `ok` — `None`)."""

    status: str
    error: BaseException | None = None

    @property
    def worker_usable(self):
        return self.status in USABLE_OUTCOMES


def default_pack_modes():
    """Укладка задачи воркеру: адресат без ядра; тела из файлов — ссылкой (порог — настройка ядра)."""
    return PackModes(recipient=RECIPIENT_PROCESS_WITHOUT_KERNEL, own_file_body=BODY_FILE_REF,
                     foreign_file_body=BODY_FILE_REF)


def _release_hold(kernel, hold_id):
    if hold_id is not None:
        kernel.blocks.kernel_release_swap_files_atomic(hold_id)


def _interpret(reply, name):
    if isinstance(reply, TaskResult):
        return reply.value
    if isinstance(reply, TaskFailure):
        raise RemoteTaskError(reply.type_name, reply.text, reply.traceback_text, worker=name)
    raise RemoteProtocolError(f'воркер «{name}» ответил не результатом и не ошибкой: {type(reply).__name__}')


class WorkerBackend:
    """Абстрактный бэкенд: исполнить задачу, остановиться."""

    async def call_async(self, task, timeout):
        raise NotImplementedError

    async def stop_async(self, mode, timeout):
        raise NotImplementedError


class ProcessWorkerBackend(WorkerBackend):
    """Задача исполняется в дочернем процессе (`ChildProcess` + `Transceiver` 11б); процесс поднимается лениво."""

    def __init__(self, kernel, *, owner_context, name, pack_modes):
        self._kernel = kernel
        self._owner_context = owner_context
        self._name = name
        self._pack_modes = pack_modes
        self._quantum = kernel.settings.transport_wait_quantum
        self._child = None
        self._link = None
        self._dead = None
        self._finished = False
        self._exit_code = None

    # --- работа в контексте создателя ---

    def _kernel_alive(self):
        return self._kernel.is_alive()

    async def _in_owner(self, fn, *args):
        handle = schedule_or_defer_kernel_task(self._kernel, TaskHandle(f'workers.{self._name}.{fn.__name__}'), fn, args,
                                               context=self._owner_context, reason=f'работе воркера «{self._name}»')
        try:
            return await handle.result_async(self._kernel_alive, self._quantum)
        except asyncio.CancelledError:
            handle.cancel()
            raise

    async def call_async(self, task, timeout):
        return await self._in_owner(self._call, task, timeout)

    async def stop_async(self, mode, timeout):
        return await self._in_owner(self._stop, mode, timeout)

    # --- процесс ---

    async def _ensure_started(self):
        if self._link is not None:
            return
        executable = self._kernel.acts.kernel_get_act_atomic(act_names.EXECUTABLE_ACT_NAME).run().value
        self._child = await ChildProcess.spawn_async(self._kernel, (executable, '-m', EXECUTOR_MODULE), cwd=ROOT,
                                                     name=f'worker.{self._name}')
        protocol = NativeTransportProtocol(pack_modes=self._pack_modes, unpack_context=KernelUnpackContext(self._kernel),
                                           kernel=self._kernel, max_unit_bytes=self._kernel.settings.transport_max_unit_bytes)
        self._link = Transceiver(self._child.channel(), protocol, alive=self._child.alive_non_atomic,
                                 kernel=self._kernel, quantum=self._quantum, name=f'worker.{self._name}')

    async def _finish_process(self):
        """Закрыть приёмопередатчик и процесс (идемпотентно); код выхода — запомнить."""
        if self._link is not None:
            await self._link.close_async()
        if self._child is not None:
            await self._child.close_async()
            self._exit_code = self._child.exit_code
        self._finished = True

    async def _died(self, cause):
        """Собеседник пропал или нарушил протокол: дождаться выхода (при нужде убить), бэкенд мёртв навсегда."""
        child = self._child
        timeout = self._kernel.settings.transport_kill_timeout
        code = await child.wait_async(timeout)
        if code is None:
            await child.kill_async()
            code = await child.wait_async(timeout)
        self._dead = RemoteWorkerDiedError(f'воркер «{self._name}» умер ({type(cause).__name__}: {cause})',
                                           exit_code=code, stderr_tail=child.stderr_tail)
        await self._finish_process()
        raise self._dead from cause

    async def _receive(self, link, timeout):
        if timeout is None:
            return await link.pop_object_async()
        deadline = system_acts.monotonic() + timeout
        handle = spawn_task(link.pop_object_async, name=f'workers.{self._name}.reply')
        try:
            return await handle.result_async(lambda: system_acts.monotonic() < deadline, self._quantum)
        except WaitExhaustedError:
            handle.cancel()
            await self._child.kill_async()
            await self._finish_process()
            self._dead = RemoteWorkerStoppedError(f'воркер «{self._name}» убит по таймауту задачи')
            raise RemoteTaskTimeoutError(f'задача воркера «{self._name}» не уложилась в {timeout} с: воркер убит, '
                                         f'повтора не будет') from None

    async def _call(self, task, timeout):
        if self._dead is not None:
            raise self._dead
        if self._finished:
            raise RemoteWorkerStoppedError(f'воркер «{self._name}» остановлен')
        await self._ensure_started()
        link = self._link
        hold_id = None
        try:
            try:
                hold_id = await link.send_object_async(task)
                reply = await self._receive(link, timeout)
            except TransportError as error:
                await self._died(error)
        finally:
            _release_hold(self._kernel, hold_id)
        try:
            return _interpret(reply, self._name)
        except RemoteProtocolError as error:
            await self._died(error)

    async def _stop(self, mode, timeout):
        if self._finished:
            return self._exit_code
        child = self._child
        if child is None:
            self._finished = True
            return None
        if mode == STOP_EMERGENCY:
            await child.kill_async()
        else:
            if timeout is None:
                timeout = GRACEFUL_STOP_TIMEOUT if mode == STOP_GRACEFUL else HYBRID_STOP_TIMEOUT
            try:
                await self._link.send_object_async(ExitTask())
            except TransportError:
                pass                               # канал уже закрыт — процесс уходит сам или уже ушёл
            if await child.wait_async(timeout) is None:
                if mode == STOP_GRACEFUL:
                    return None                    # штатная остановка не убивает: процесс жив, решать владельцу
                await child.kill_async()
        await child.wait_async(self._kernel.settings.transport_kill_timeout)
        await self._finish_process()
        if self._dead is None:
            self._dead = RemoteWorkerStoppedError(f'воркер «{self._name}» остановлен')
        return self._exit_code


class InProcessWorkerBackend(WorkerBackend):
    """Задача исполняется в текущем процессе; аргументы и результат проходят ту же укладку, что у процесса
    (нативный протокол без канала: кодировать → декодировать) — копии, и несериализуемое ловится сразу."""

    def __init__(self, kernel, *, name, pack_modes):
        self._kernel = kernel
        self._name = name
        self._quantum = kernel.settings.transport_wait_quantum
        self._to_worker = NativeTransportProtocol(pack_modes=pack_modes, unpack_context=DetachedUnpackContext(),
                                                  kernel=kernel)
        self._to_host = NativeTransportProtocol(pack_modes=result_pack_modes(), unpack_context=KernelUnpackContext(kernel),
                                                kernel=kernel)
        self._stopped = False
        self._broken = None

    def _kernel_alive(self):
        return self._kernel.is_alive()

    async def _through(self, protocol, value):
        data, hold_id = await protocol.encode_object_async(value)
        try:
            unit = protocol.decoder().feed(data)[0]
            if unit.kind == KIND_ERROR:
                raise RemoteProtocolError(f'воркер «{self._name}»: единица не восстановилась — {unit.value}')
            return await unit.resolve_async()
        finally:
            _release_hold(self._kernel, hold_id)

    async def _invoke(self, module, qualname, args, kwargs):
        fn = resolve_callable(module, qualname)
        if inspect.iscoroutinefunction(fn):
            return await fn(*args, **kwargs)
        result = await run_blocking(functools.partial(fn, *args, **kwargs), sanity=self._kernel_alive,
                                    quantum=self._quantum)
        if inspect.isawaitable(result):
            result = await result
        return result

    async def _execute(self, task):
        try:
            value = await task.do_work(self._invoke)
        except Exception as error:             # граница задачи — как у исполнителя воркера
            return failure_of(error)
        return TaskResult(value)

    async def call_async(self, task, timeout):
        if self._broken is not None:
            raise self._broken
        if self._stopped:
            raise RemoteWorkerStoppedError(f'воркер «{self._name}» остановлен')
        copy = await self._through(self._to_worker, task)
        if timeout is None:
            reply = await self._execute(copy)
        else:
            deadline = system_acts.monotonic() + timeout
            handle = spawn_task(self._execute, copy, name=f'workers.{self._name}.in_process')
            try:
                reply = await handle.result_async(lambda: system_acts.monotonic() < deadline, self._quantum)
            except WaitExhaustedError:
                self._broken = RemoteWorkerStoppedError(f'воркер «{self._name}»: задача в текущем процессе превысила '
                                                        f'таймаут и не может быть остановлена — воркер списан')
                raise RemoteTaskTimeoutError(f'задача воркера «{self._name}» не уложилась в {timeout} с (в текущем '
                                             f'процессе код не остановить)') from None
        return _interpret(await self._through(self._to_host, reply), self._name)

    async def stop_async(self, mode, timeout):
        self._stopped = True
        return None


class RemoteWorker:
    """Воркер: `run_async` — одна задача за раз; `wait_idle_async` — дождаться текущей; `stop_async` — остановить."""

    def __init__(self, kernel, *, mode=MODE_PROCESS, name, pack_modes=None):
        if kernel is None:
            raise TypeError('RemoteWorker: нужно ядро — процесс запускается актом, чанки восстанавливает ядро')
        if mode not in MODES:
            raise ValueError(f'режим воркера — один из {MODES}, получено {mode!r}')
        if not isinstance(name, str) or not name:
            raise TypeError('имя воркера обязательно — по нему он виден в диагностике')
        modes = pack_modes if pack_modes is not None else default_pack_modes()
        self._name = name
        self._mode = mode
        if mode == MODE_PROCESS:
            self._backend = ProcessWorkerBackend(kernel, owner_context=contextvars.copy_context(), name=name,
                                                 pack_modes=modes)
        else:
            self._backend = InProcessWorkerBackend(kernel, name=name, pack_modes=modes)
        quantum = kernel.settings.transport_wait_quantum
        self._idle = AsyncManualResetEvent(name=f'workers.{name}.idle', quantum=quantum)
        self._idle.set()
        self._busy = False
        self._stopped = False

    @property
    def name(self):
        return self._name

    @property
    def mode(self):
        return self._mode

    @property
    def is_busy(self):
        return self._busy

    async def run_async(self, fn, args=(), kwargs=None, *, timeout=None, post=None):
        """Исполнить `fn(*args, **kwargs)` и вернуть результат; `post(TaskOutcome)` — всегда, ровно один раз."""
        if post is not None and not callable(post):
            raise TypeError('хост-постметод — вызываемый объект от исхода или None')
        if timeout is not None and (isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0):
            raise ValueError(f'таймаут задачи — положительное число секунд или None, получено {timeout!r}')
        if self._stopped:
            raise RemoteWorkerStoppedError(f'воркер «{self._name}» остановлен')
        if self._busy:
            raise RemoteWorkerBusyError(f'воркер «{self._name}» занят задачей: очередь задач — забота пула')
        self._busy = True
        self._idle.clear()
        status, error = OUTCOME_BROKEN, None
        try:
            task = CallTask.from_callable(fn, args, kwargs)
            value = await self._backend.call_async(task, timeout)
            status = OUTCOME_OK
            return value
        except (RemoteTaskError, StructureError, TypeError) as caught:
            status, error = OUTCOME_FAILED, caught      # исключение задачи или укладки: воркер цел
            raise
        except RemoteWorkerDiedError as caught:
            status, error = OUTCOME_DIED, caught
            raise
        except RemoteTaskTimeoutError as caught:
            status, error = OUTCOME_TIMEOUT, caught
            raise
        except BaseException as caught:
            error = caught                              # прочее (отмена, сбой запуска, протокол) — воркер сломан
            raise
        finally:
            self._busy = False
            self._idle.set()
            if post is not None:
                post(TaskOutcome(status, error))

    async def wait_idle_async(self, sanity, quantum=None):
        """Дождаться окончания текущей задачи; задачи нет — вернуться сразу."""
        await self._idle.wait(sanity, quantum)

    async def stop_async(self, mode=STOP_HYBRID, timeout=None):
        """Остановить (штатно / аварийно / гибридно); код выхода процесса или `None` (процесса не было или штатная
        остановка не дождалась выхода). Повторный вызов — без эффекта; после штатной без выхода можно аварийную."""
        if mode not in STOP_MODES:
            raise ValueError(f'режим остановки — один из {STOP_MODES}, получено {mode!r}')
        self._stopped = True
        return await self._backend.stop_async(mode, timeout)

    def debug_snapshot(self):
        return {'name': self._name, 'mode': self._mode, 'busy': self._busy, 'stopped': self._stopped}
