# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сессия сборщика. Владелец вызывает close_async до погашения своего ModuleContext."""
import math
from asyncio import CancelledError

from kernel.acts import TalonError, names
from kernel.transport.errors import TransportProtocolError
from kernel.transport.protocol import KIND_OBJECT
from sync.async_floor import AsyncLock
from sync.errors import WaitExhaustedError

from .lib.system_info.fields import valid_names, valid_result
from .protocol import READ_CHUNK, READY, native_protocol

_WORKER = 'modules.hardware.external_environment.collector'
_READ_QUANTUM = 0.25
_CLOSE_TIMEOUT = 5.0


class CollectorError(RuntimeError):
    """Сбой запуска или обмена со сборщиком."""


class CollectorStartError(CollectorError):
    """Коллектор не достиг готовности."""


class CollectorCleanupError(CollectorError):
    """Ресурс ОС не удалось закрыть."""


class CollectorSession:
    """Один процесс на сессию; после сбоя следующий запрос запускает новый экземпляр."""

    def __init__(self, ctx, repository_root):
        self._ctx = ctx
        self._root = repository_root
        self._lock = AsyncLock('hardware.session')
        self._closed = False
        self._handles = None
        self._reaped = False
        self._stdout = None
        self._protocol = None
        self._decoder = None
        self._sequence = 0
        self._running = False

    @property
    def pid(self):
        return self._handles.pid if self._running and self._handles is not None else None

    def _act(self, name):
        return self._ctx.kernel_get_act_atomic(name)

    def _deadline(self, timeout):
        if not isinstance(timeout, (int, float)) or isinstance(timeout, bool) or not math.isfinite(timeout) or timeout <= 0:
            raise ValueError('timeout must be a finite positive number')
        return self._ctx.kernel_create_stopwatch_atomic(timeout)

    def _check(self, deadline):
        if self._closed or not self._ctx.is_alive:
            raise CollectorError('system information session is closed')
        if deadline.expired:
            raise TimeoutError('system information request timed out')

    async def _receive(self, deadline):
        while True:
            self._check(deadline)
            outcome = await self._act(names.STDIO_READ_NEXT_ACT_NAME).run_async(
                self._stdout, min(_READ_QUANTUM, deadline.remaining))
            if outcome.value is None:
                self._decoder.finish()
                raise CollectorError('system information collector closed stdout')
            if not outcome.value:
                continue
            frames = self._decoder.feed(outcome.value)
            if not frames:
                continue
            self._check(deadline)
            if len(frames) != 1 or frames[0].kind != KIND_OBJECT:
                raise CollectorError('invalid frame from system information collector')
            return frames[0].value

    async def _open(self, deadline):
        if self._running:
            return
        if self._handles is not None:
            await self._shutdown(force=True)
        self._check(deadline)
        self._sequence = 0
        self._protocol = native_protocol()
        self._decoder = self._protocol.decoder()
        executable = self._act(names.EXECUTABLE_ACT_NAME).run().value
        argv = (executable, '-B', '-E', '-S', '-m', _WORKER)
        env = {}
        system_root = self._act(names.ENV_GET_ACT_NAME).run('SystemRoot').value
        if system_root:
            env['SystemRoot'] = system_root
        # Синхронный запуск сразу передаёт талоны владельцу даже при отмене запроса.
        self._handles = self._act(names.PROC_SPAWN_ACT_NAME).run(argv, self._root, env).value
        self._reaped = False
        begin = self._act(names.STDIO_READ_BEGIN_SYNC_ACT_NAME)
        self._stdout = begin.run(self._handles.stdout, READ_CHUNK).value
        if await self._receive(deadline) != READY:
            raise CollectorError('incompatible system information collector')
        self._running = True

    async def _write(self, stdin, data):
        await self._act(names.STDIO_WRITE_ACT_NAME).run_async(stdin, data)

    async def _send(self, data, deadline):
        task = self._ctx.kernel_spawn_task_non_atomic(self._write, self._handles.stdin, data, name='hardware: send', awaited=True)
        try:
            await task.result_async(lambda: not self._closed and self._ctx.is_alive and not deadline.expired)
        except WaitExhaustedError:
            task.cancel()
            self._check(deadline)
            raise
        except CancelledError:
            task.cancel()
            raise

    async def _operate(self, deadline, operation=None, select=None):
        def can_wait():
            return not self._closed and self._ctx.is_alive and not deadline.expired

        try:
            while True:
                await self._ctx.kernel_wait_world_resumed_async()
                async with self._lock.held(can_wait):
                    self._check(deadline)
                    if self._ctx.kernel_is_world_paused_atomic():
                        continue
                    if select is not None and not select():
                        return None
                    try:
                        try:
                            await self._open(deadline)
                        except CollectorCleanupError:
                            raise
                        except (OSError, CollectorError, TransportProtocolError, TalonError) as error:
                            raise CollectorStartError('collector did not become ready') from error
                        if self._ctx.kernel_is_world_paused_atomic():
                            continue
                        if select is not None:
                            operation = select()
                            if not operation:
                                return None
                            if not valid_names(operation):
                                raise ValueError('invalid hardware fields')
                        if operation is None:
                            return None
                        return await self._exchange(operation, deadline)
                    except (CancelledError, OSError, CollectorError, TransportProtocolError, TalonError) as error:
                        if self._handles is not None and not isinstance(error, CollectorCleanupError):
                            await self._shutdown(force=True)
                        if isinstance(error, (CancelledError, TimeoutError, CollectorError)):
                            raise
                        raise CollectorError('system information collector exchange failed') from error
        except WaitExhaustedError:
            self._check(deadline)
            raise

    async def _exchange(self, operation, deadline):
        self._sequence += 1
        frame, _holds = self._protocol.encode_object(('request', self._sequence, operation))
        await self._send(frame, deadline)
        reply = await self._receive(deadline)
        if (not isinstance(reply, tuple) or len(reply) != 3 or reply[:2] != ('result', self._sequence)
                or not isinstance(reply[2], dict)):
            raise CollectorError('invalid reply from system information collector')
        if isinstance(operation, tuple) and not valid_result(reply[2], operation):
            raise CollectorError('invalid selected field reply')
        return reply[2]

    async def collect_async(self, select, *, timeout):
        return await self._operate(self._deadline(timeout), select=select)

    async def open_async(self, *, timeout=10.0):
        await self._operate(self._deadline(timeout))

    async def request_async(self, operation, *, timeout=10.0):
        if not isinstance(operation, str) or not 0 < len(operation) <= 64:
            raise ValueError('operation must be a nonempty name of at most 64 characters')
        return await self._operate(self._deadline(timeout), operation)

    async def _shutdown(self, *, force):
        handles = self._handles
        self._running = False
        if handles is None:
            return
        close = self._act(names.async_twin(names.STDIO_CLOSE_ACT_NAME))
        wait = self._act(names.PROC_WAIT_ACT_NAME)
        kill = self._act(names.async_twin(names.PROC_KILL_ACT_NAME))
        failures = []
        try:
            if not self._reaped and not force:
                try:
                    await close.run_async(handles.stdin)
                    self._reaped = (await wait.run_async(handles.process, _CLOSE_TIMEOUT)).value is not None
                except (OSError, TalonError) as error:
                    failures.append(error)
            if not self._reaped:
                try:
                    await kill.run_async(handles.process)
                except ProcessLookupError:
                    pass
                self._reaped = (await wait.run_async(handles.process, _CLOSE_TIMEOUT)).value is not None
        except (OSError, TalonError) as error:
            failures.append(error)
        finally:
            if self._stdout is not None:
                try:
                    self._act(names.STDIO_READ_FINISH_SYNC_ACT_NAME).run(self._stdout)
                except TalonError as error:
                    failures.append(error)
                else:
                    self._stdout = None
            for stream in (handles.stdin, handles.stdout, handles.stderr):
                try:
                    await close.run_async(stream)
                except (OSError, TalonError) as error:
                    failures.append(error)
            self._decoder = self._protocol = None
            if self._reaped and not failures:
                self._handles = None
        if failures or not self._reaped:
            raise CollectorCleanupError('could not close system information collector') from (failures[0] if failures else None)

    async def close_async(self):
        self._closed = True
        clock = self._act(names.CLOCK_ACT_NAME)
        deadline = clock.run().value + 3 * _CLOSE_TIMEOUT
        try:
            async with self._lock.held(lambda: self._ctx.is_alive and clock.run().value < deadline):
                await self._shutdown(force=False)
        except WaitExhaustedError as error:
            raise TimeoutError('could not obtain the system information session for closing') from error
