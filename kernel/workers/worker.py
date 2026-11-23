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
from kernel.launch_config import SYSTEM_ROOT
from kernel.notifications import SEVERITY_WARNING
from kernel.serialization.structural import (BODY_FILE_REF, DetachedUnpackContext, KernelUnpackContext, PackModes,
                                             RECIPIENT_PROCESS_WITHOUT_KERNEL, StructureError)
from kernel.tasks import awaited_task_handle, schedule_or_defer_kernel_task
from kernel.transport import (KIND_ERROR, ChildProcess, NativeTransportProtocol, Transceiver, TransportClosedError,
                              TransportError)
from kernel.workers.errors import (RemoteObjectError, RemoteProtocolError, RemoteTaskError, RemoteTaskTimeoutError,
                                   RemoteWorkerBusyError, RemoteWorkerDiedError, RemoteWorkerStoppedError)
from kernel.workers.events import (REASON_STOP, REASON_TIMEOUT, WORKER_DIED, WORKER_STARTED, WORKER_STOPPED,
                                   WORKER_TASK_FINISHED, WORKER_TASK_STARTED, emit_worker_event)
from kernel.workers.executor import (ProgressSink, WorkerSide, failure_of, parse_progress_line, progress_sink,
                                     result_pack_modes)
from kernel.workers.tasks import (CallMethodTask, CallTask, ClearObjectsTask, CreateObjectTask, ExitTask,
                                  GetAttributeTask, NextTask, ObjectsCleared, ReleaseObjectTask, RemoteObjectRef,
                                  SetAttributeTask, TaskFailure, TaskResult, check_references, path_of)
from sync.atomic import Atomic
from sync.async_floor import AsyncLock, AsyncManualResetEvent
from sync.errors import WaitExhaustedError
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
ROOT = SYSTEM_ROOT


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


def _settle_holds(holds, keep):
    """Скоупы тел, открытые укладкой задачи (ссылки на файлы тел): в аренде — копятся до её конца (`keep`), иначе
    закрываются по исходу задачи — дольше ответа телом в воркере никто не пользуется."""
    if keep is not None:
        keep(holds)
        return
    for hold in holds:
        hold.release()


def _interpret(reply, name):
    if isinstance(reply, TaskResult):
        return reply.value
    if isinstance(reply, TaskFailure):
        raise RemoteTaskError(reply.type_name, reply.text, reply.traceback_text, worker=name)
    raise RemoteProtocolError(f'воркер «{name}» ответил не результатом и не ошибкой: {type(reply).__name__}')


class WorkerBackend:
    """Абстрактный бэкенд: исполнить задачу, остановиться."""

    async def call_async(self, task, timeout, on_start, keep_holds=None):
        """Исполнить задачу; `on_start()` — ровно один раз, когда воркер готов и задача уходит на исполнение;
        `keep_holds(скоупы)` — кому отдать скоупы тел задачи (`None` — закрыть по исходу)."""
        raise NotImplementedError

    async def stop_async(self, mode, timeout):
        raise NotImplementedError


class ProcessWorkerBackend(WorkerBackend):
    """Задача исполняется в дочернем процессе (`ChildProcess` + `Transceiver` 11б); процесс поднимается лениво."""

    def __init__(self, kernel, *, owner_context, name, pack_modes, emit):
        self._kernel = kernel
        self._owner_context = owner_context
        self._name = name
        self._pack_modes = pack_modes
        self._emit = emit
        self._quantum = kernel.settings.transport_wait_quantum
        self._cleanup_lock = AsyncLock(f'workers.{name}.cleanup', quantum=self._quantum)
        self._child = None
        self._link = None
        self._dead = None
        self._finished = False
        self._exit_code = None
        self._serial = 0                       # номер текущей задачи — тот же, что считает исполнитель воркера
        self._last_mark = None                 # последняя метка хода текущей задачи (`mark_progress` в воркере)

    # --- работа в контексте создателя ---

    def _kernel_alive(self):
        return self._kernel.is_alive()

    async def _in_owner(self, fn, *args):
        handle = schedule_or_defer_kernel_task(self._kernel, awaited_task_handle(f'workers.{self._name}.{fn.__name__}'),
                                               fn, args, context=self._owner_context,
                                               reason=f'работе воркера «{self._name}»')
        try:
            return await handle.result_async(self._kernel_alive, self._quantum)
        except asyncio.CancelledError:
            handle.cancel()
            raise

    async def call_async(self, task, timeout, on_start, keep_holds=None):
        return await self._in_owner(self._call, task, timeout, on_start, keep_holds)

    async def stop_async(self, mode, timeout):
        return await self._in_owner(self._stop, mode, timeout)

    # --- процесс ---

    async def _ensure_started(self):
        if self._link is not None:
            return
        # Группа позволяет завершить и потомков. Доступность группы определяет акт запуска.
        self._child = await ChildProcess.spawn_async(self._kernel, (self._kernel.executable, '-m', EXECUTOR_MODULE), cwd=ROOT,
                                                     new_group=True, name=f'worker.{self._name}',
                                                     on_stderr_line=self._on_stderr_line)
        protocol = NativeTransportProtocol(pack_modes=self._pack_modes, unpack_context=KernelUnpackContext(self._kernel),
                                           kernel=self._kernel, max_unit_bytes=self._kernel.settings.transport_max_unit_bytes)
        self._link = Transceiver(self._child.channel(), protocol, alive=self._child.alive_non_atomic,
                                 kernel=self._kernel, quantum=self._quantum, name=f'worker.{self._name}')
        self._emit(WORKER_STARTED)

    def _on_stderr_line(self, line):
        """Строка stderr воркера (задача чтения транспорта, тот же цикл): метка хода с номером текущей задачи —
        запомнить; чужого номера (опоздавшая от прошлой задачи) или не метка — мимо."""
        parsed = parse_progress_line(line)
        if parsed is not None and parsed[0] == self._serial:
            self._last_mark = parsed[1]

    def _cleanup_warning(self, detail):
        self._kernel.notifications.kernel_notify_atomic(
            SEVERITY_WARNING, 'workers.cleanup_failed', f'воркер «{self._name}»: {detail}')

    async def _finish_process_async(self, *, timeout=None, force=False):
        """Общая уборка под контекстом владельца. Ошибка уборки — отдельное оповещение, исход задачи остаётся своим."""
        await self._cleanup_lock.acquire(self._kernel_alive, self._quantum)
        try:
            if self._finished:
                return False
            child = self._child
            try:
                if child.is_closed:
                    # Предыдущая уборка уже закрыла каналы, но могла не подтвердить выход процесса.
                    wait = self._kernel.settings.transport_kill_timeout if timeout is None else timeout
                    await child.terminate_async(wait, fallback_to_process=True, force=force)
                else:
                    await child.close_async(kill_tree=True, fallback_to_process=True, force=force, exit_timeout=timeout)
            except Exception as error:
                self._cleanup_warning(f'уборка процесса: {type(error).__name__}: {error}')
            else:
                if child.exit_code is None:
                    self._cleanup_warning('выход процесса не подтверждён')
            try:
                await self._link.close_async()
            except Exception as error:
                self._cleanup_warning(f'закрытие приёмопередатчика: {type(error).__name__}: {error}')
            self._exit_code = child.exit_code
            self._finished = self._exit_code is not None
            return True
        finally:
            self._cleanup_lock.release()

    async def _died(self, cause):
        """Собеседник пропал или нарушил протокол: дождаться выхода (при нужде убить), бэкенд мёртв навсегда."""
        child = self._child
        await self._finish_process_async()
        code = self._exit_code
        self._dead = RemoteWorkerDiedError(f'воркер «{self._name}» умер ({type(cause).__name__}: {cause})',
                                           exit_code=code, stderr_tail=child.stderr_tail, last_mark=self._last_mark)
        self._emit(WORKER_DIED, status=f'exit {code}')
        raise self._dead from cause

    async def _receive(self, link, timeout):
        if timeout is None:
            return await link.pop_object_async()
        handle = schedule_or_defer_kernel_task(self._kernel, awaited_task_handle(f'workers.{self._name}.reply'),
                                               link.pop_object_async, (), context=contextvars.copy_context(),
                                               reason=f'ответе воркера «{self._name}»')
        try:
            return await handle.result_within_async(timeout, system_acts.monotonic, self._quantum)
        except WaitExhaustedError:
            handle.cancel()
            await self._finish_process_async(force=True)
            stopped = 'воркер завершился' if self._exit_code is not None else 'выход воркера не подтверждён'
            self._dead = RemoteWorkerStoppedError(f'воркер «{self._name}» списан по таймауту задачи')
            self._emit(WORKER_STOPPED, reason=REASON_TIMEOUT)
            raise RemoteTaskTimeoutError(f'задача воркера «{self._name}» не уложилась в {timeout} с: {stopped}, '
                                         f'повтора не будет', last_mark=self._last_mark) from None

    async def _call(self, task, timeout, on_start, keep_holds):
        if self._dead is not None:
            raise self._dead
        if self._finished:
            raise RemoteWorkerStoppedError(f'воркер «{self._name}» остановлен')
        await self._ensure_started()
        self._serial += 1                      # до отправки: метки этой задачи придут уже с её номером
        self._last_mark = None
        on_start()
        link = self._link
        holds = ()
        try:
            try:
                holds = await link.send_object_async(task)
                reply = await self._receive(link, timeout)
            except TransportError as error:
                await self._died(error)
        finally:
            _settle_holds(holds, keep_holds)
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
        if mode != STOP_EMERGENCY:
            if timeout is None:
                timeout = GRACEFUL_STOP_TIMEOUT if mode == STOP_GRACEFUL else HYBRID_STOP_TIMEOUT
            try:
                self._serial += 1
                await self._link.send_object_async(ExitTask())
            except TransportError:
                pass                               # канал уже закрыт — процесс уходит сам или уже ушёл
            if mode == STOP_GRACEFUL:
                if await child.wait_async(timeout) is None:
                    return None                    # штатная остановка не убивает: процесс жив, решать владельцу
        finished = await self._finish_process_async(timeout=timeout, force=mode == STOP_EMERGENCY)
        if finished:
            if self._dead is None:
                self._dead = RemoteWorkerStoppedError(f'воркер «{self._name}» списан')
            self._emit(WORKER_STOPPED, reason=REASON_STOP)
        return self._exit_code


class InProcessWorkerBackend(WorkerBackend):
    """Задача исполняется в текущем процессе; аргументы и результат проходят ту же укладку, что у процесса
    (нативный протокол без канала: кодировать → декодировать) — копии, и несериализуемое ловится сразу."""

    def __init__(self, kernel, *, name, pack_modes, emit):
        self._kernel = kernel
        self._name = name
        self._emit = emit
        self._started = False
        self._side = WorkerSide(call=self._call_body)
        self._quantum = kernel.settings.transport_wait_quantum
        self._to_worker = NativeTransportProtocol(pack_modes=pack_modes, unpack_context=DetachedUnpackContext(),
                                                  kernel=kernel)
        self._to_host = NativeTransportProtocol(pack_modes=result_pack_modes(), unpack_context=KernelUnpackContext(kernel),
                                                kernel=kernel)
        self._stopped = False
        self._broken = None

    def _kernel_alive(self):
        return self._kernel.is_alive()

    async def _through(self, protocol, value, keep_holds=None):
        data, holds = await protocol.encode_object_async(value)
        try:
            unit = protocol.decoder().feed(data)[0]
            if unit.kind == KIND_ERROR:
                raise RemoteProtocolError(f'воркер «{self._name}»: единица не восстановилась — {unit.value}')
            return await unit.resolve_async()
        finally:
            _settle_holds(holds, keep_holds)

    async def _call_body(self, fn, args, kwargs):
        """Синхронное тело — в пуле потоков слоя (поток цикла не душится), корутина — `await`."""
        if inspect.iscoroutinefunction(fn):
            return await fn(*args, **kwargs)
        result = await run_blocking(functools.partial(fn, *args, **kwargs), sanity=self._kernel_alive,
                                    quantum=self._quantum)
        if inspect.isawaitable(result):
            result = await result
        return result

    async def _execute(self, task):
        try:
            value = await task.do_work(self._side)
        except Exception as error:             # граница задачи — как у исполнителя воркера
            return failure_of(error)
        return TaskResult(value)

    async def call_async(self, task, timeout, on_start, keep_holds=None):
        if self._broken is not None:
            raise self._broken
        if self._stopped:
            raise RemoteWorkerStoppedError(f'воркер «{self._name}» остановлен')
        if not self._started:
            self._started = True
            self._emit(WORKER_STARTED)
        on_start()
        copy = await self._through(self._to_worker, task, keep_holds)
        sink = ProgressSink()                  # метки хода этой задачи; приёмник едет в задачу и в поток контекстом
        token = progress_sink.set(sink)
        try:
            if timeout is None:
                reply = await self._execute(copy)
            else:
                handle = schedule_or_defer_kernel_task(
                    self._kernel, awaited_task_handle(f'workers.{self._name}.in_process'), self._execute, (copy,),
                    context=contextvars.copy_context(), reason=f'задаче воркера «{self._name}» в процессе')
                try:
                    reply = await handle.result_within_async(timeout, system_acts.monotonic, self._quantum)
                except WaitExhaustedError:
                    self._broken = RemoteWorkerStoppedError(f'воркер «{self._name}»: задача в текущем процессе '
                                                            f'превысила таймаут и не может быть остановлена — воркер '
                                                            f'списан')
                    raise RemoteTaskTimeoutError(f'задача воркера «{self._name}» не уложилась в {timeout} с (в текущем '
                                                 f'процессе код не остановить)', last_mark=sink.mark) from None
        finally:
            progress_sink.reset(token)
        return _interpret(await self._through(self._to_host, reply), self._name)

    async def stop_async(self, mode, timeout):
        if not self._stopped and self._started:
            self._emit(WORKER_STOPPED, reason=REASON_STOP)
        self._stopped = True
        return None


#: Отпечатки воркеров в процессе родителя: ссылка на удалённый объект привязана к своему воркеру.
_TOKENS = Atomic(0)


class RemoteWorker:
    """Воркер: одна задача за раз — вызов функции (`run_async`) или работа с удалённым объектом (`create_async`,
    `call_async`, `get_async`, `set_async`, `release_async`, `next_async`, `clear_objects_async`);
    `wait_idle_async` — дождаться текущей задачи; `stop_async` — остановить."""

    def __init__(self, kernel, *, mode=MODE_PROCESS, name, pack_modes=None, pool_name=None):
        if kernel is None:
            raise TypeError('RemoteWorker: нужно ядро — процесс запускается актом, чанки восстанавливает ядро')
        if mode not in MODES:
            raise ValueError(f'режим воркера — один из {MODES}, получено {mode!r}')
        if not isinstance(name, str) or not name:
            raise TypeError('имя воркера обязательно — по нему он виден в диагностике')
        if pool_name is not None and (not isinstance(pool_name, str) or not pool_name):
            raise TypeError('имя пула воркера — непустая строка или None')
        modes = pack_modes if pack_modes is not None else default_pack_modes()
        self._kernel = kernel
        self._name = name
        self._mode = mode
        self._pool_name = pool_name
        self._token = _TOKENS.increment()
        if mode == MODE_PROCESS:
            self._backend = ProcessWorkerBackend(kernel, owner_context=contextvars.copy_context(), name=name,
                                                 pack_modes=modes, emit=self._emit)
        else:
            self._backend = InProcessWorkerBackend(kernel, name=name, pack_modes=modes, emit=self._emit)
        quantum = kernel.settings.transport_wait_quantum
        self._idle = AsyncManualResetEvent(name=f'workers.{name}.idle', quantum=quantum)
        self._idle.set()
        self._busy = False
        self._stopped = False
        self._unreleased = set()
        self._lease_holds = None

    @property
    def name(self):
        return self._name

    @property
    def mode(self):
        return self._mode

    @property
    def pool_name(self):
        return self._pool_name

    @property
    def is_busy(self):
        return self._busy

    def unreleased_count(self):
        """Сколько удалённых объектов создано и не освобождено через `release_async` (учёт у хоста)."""
        return len(self._unreleased)

    def keep_body_holds(self):
        """Аренда началась: скоупы тел, открытые укладкой задач (ссылки на файлы тел), копятся до её конца —
        объект в воркере читает тело и после ответа на задачу, которая его привезла."""
        self._lease_holds = []

    def release_body_holds(self):
        """Аренда кончилась: закрыть накопленные скоупы тел."""
        holds, self._lease_holds = self._lease_holds, None
        for hold in holds or ():
            hold.release()

    def _emit(self, event, *, status=None, reason=None):
        emit_worker_event(self._kernel, event, pool=self._pool_name, worker=self._name, status=status, reason=reason)

    # --- задачи ---

    def _check_task(self, timeout):
        """Отказы до задачи: плохой таймаут и занятость — отказ вызывающему (воркер цел), остановленный — сломан."""
        if timeout is not None and (isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0):
            raise ValueError(f'таймаут задачи — положительное число секунд или None, получено {timeout!r}')
        if self._stopped:
            raise RemoteWorkerStoppedError(f'воркер «{self._name}» остановлен')
        if self._busy:
            raise RemoteWorkerBusyError(f'воркер «{self._name}» занят задачей: очередь задач — забота пула')

    async def _run(self, make_task, timeout, post):
        """Общий ход любой задачи: проверки, одна за раз, исход и хост-постметод — всегда, ровно один раз (арх 045 §3):
        отказ до задачи — тоже исход (ТЗ 1.15ж, пакет 1.10: WP-01), иначе пул не получил бы воркер обратно."""
        if post is not None and not callable(post):
            raise TypeError('хост-постметод — вызываемый объект от исхода или None')
        try:
            self._check_task(timeout)
        except RemoteWorkerStoppedError as caught:
            if post is not None:
                post(TaskOutcome(OUTCOME_BROKEN, caught))
            raise
        except (ValueError, RemoteWorkerBusyError) as caught:
            if post is not None:
                post(TaskOutcome(OUTCOME_FAILED, caught))
            raise
        self._busy = True
        self._idle.clear()
        status, error = OUTCOME_BROKEN, None
        started = []

        def on_start():
            started.append(True)
            self._emit(WORKER_TASK_STARTED)

        keep = self._lease_holds.extend if self._lease_holds is not None else None
        try:
            task = make_task()
            value = await self._backend.call_async(task, timeout, on_start, keep)
            status = OUTCOME_OK
            return value
        except (RemoteTaskError, RemoteObjectError, StructureError, TypeError) as caught:
            status, error = OUTCOME_FAILED, caught      # исключение задачи, ссылки или укладки: воркер цел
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
            if started:
                self._emit(WORKER_TASK_FINISHED, status=status)
            if post is not None:
                post(TaskOutcome(status, error))

    def _own(self, ref):
        if not isinstance(ref, RemoteObjectRef):
            raise TypeError(f'ссылка на удалённый объект — RemoteObjectRef, получено {type(ref).__name__}')
        if ref.worker_token != self._token:
            raise RemoteObjectError(f'ссылка {ref!r} — объект другого воркера, а не «{self._name}»: объекты живут '
                                    f'только там, где созданы')
        return ref.object_id

    def _call_task(self, fn, args, kwargs):
        kwargs = {} if kwargs is None else kwargs
        task = CallTask.from_callable(fn, args, kwargs)
        check_references(task.args, task.kwargs, self._token)
        return task

    async def run_async(self, fn, args=(), kwargs=None, *, timeout=None, post=None):
        """Исполнить `fn(*args, **kwargs)` и вернуть результат; ссылки на объекты этого воркера на верхнем уровне
        аргументов становятся в воркере живыми объектами; `post(TaskOutcome)` — всегда, ровно один раз."""
        return await self._run(lambda: self._call_task(fn, args, kwargs), timeout, post)

    async def create_async(self, fn, args=(), kwargs=None, *, timeout=None, post=None):
        """Создать удалённый объект: вызвать класс или функцию по пути в воркере; вернуть ссылку на результат."""
        def make():
            module, qualname = path_of(fn)
            task = CreateObjectTask(module, qualname, args, kwargs)
            check_references(task.args, task.kwargs, self._token)
            return task

        object_id = await self._run(make, timeout, post)
        self._unreleased.add(object_id)
        return RemoteObjectRef(object_id, self._token, self._name)

    async def call_async(self, ref, name, args=(), kwargs=None, *, timeout=None, post=None):
        """Вызвать метод удалённого объекта (асинхронный метод воркер дожидается)."""
        def make():
            task = CallMethodTask(self._own(ref), name, args, kwargs)
            check_references(task.args, task.kwargs, self._token)
            return task

        return await self._run(make, timeout, post)

    async def get_async(self, ref, name, *, timeout=None, post=None):
        return await self._run(lambda: GetAttributeTask(self._own(ref), name), timeout, post)

    async def set_async(self, ref, name, value, *, timeout=None, post=None):
        def make():
            task = SetAttributeTask(self._own(ref), name, value)
            check_references((), {'value': value}, self._token)
            return task

        await self._run(make, timeout, post)

    async def release_async(self, ref, *, timeout=None, post=None):
        object_id = self._own(ref)
        await self._run(lambda: ReleaseObjectTask(object_id), timeout, post)
        self._unreleased.discard(object_id)

    async def next_async(self, ref, *, timeout=None, post=None):
        """Шаг итерации удалённого объекта: `(True, значение)` или `(False, None)` в конце."""
        has, value = await self._run(lambda: NextTask(self._own(ref)), timeout, post)
        return bool(has), value

    async def clear_objects_async(self, *, timeout=None, post=None):
        """Очистить таблицу объектов воркера: `ObjectsCleared(удалено, не_удалось)`; учёт неосвобождённых сброшен."""
        deleted, failed = await self._run(ClearObjectsTask, timeout, post)
        self._unreleased.clear()
        return ObjectsCleared(deleted, failed)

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
        return {'name': self._name, 'mode': self._mode, 'pool': self._pool_name, 'busy': self._busy,
                'stopped': self._stopped, 'unreleased': len(self._unreleased)}
