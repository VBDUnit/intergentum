# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Дочерний процесс поверх актов `proc.*` и `stdio.*` (ТЗ 1.11б §2.7): запуск, канал байт над stdin/stdout,
хвост stderr кольцевым буфером, живость, ожидание, завершение, закрытие с уборкой талонов. Что за программа
запускается и что ходит по каналу — не знает; о приёмопередатчике не знает (связь односторонняя: функция
живости отдаётся ему снаружи). Уборка при остановке ядра без команды владельца не делается: владелец закрывает.
"""
import collections
import contextvars

from kernel.acts import TalonError
from kernel.acts import names as act_names
from kernel.transport.act_channel import ActStdioChannel
from sync.tasks import TaskHandle


class ChildProcess:
    def __init__(self, kernel, handles, *, stderr_tail_bytes, name, quantum):
        self._kernel = kernel
        self._handles = handles
        self._name = name
        self._quantum = quantum
        self._exit_code = None
        self._channel = None
        self._closed = False
        self._stderr_limit = stderr_tail_bytes
        self._stderr = collections.deque()
        self._stderr_size = 0
        self._stderr_done = False
        get = kernel.acts.kernel_get_act_atomic
        self._alive_act = get(act_names.PROC_ALIVE_ACT_NAME)
        self._wait_act = get(act_names.PROC_WAIT_ACT_NAME)
        self._kill_act = get(act_names.PROC_KILL_ACT_NAME)
        self._close_act = get(act_names.STDIO_CLOSE_ACT_NAME)
        self._stderr_channel = ActStdioChannel(kernel, read_talon=handles.stderr, quantum=quantum,
                                               name=f'{name}.stderr')
        from kernel.tasks import schedule_or_defer_kernel_task
        self._stderr_task = schedule_or_defer_kernel_task(
            kernel, TaskHandle(f'transport.{name}.stderr'), self._pump_stderr, (),
            context=contextvars.copy_context(), reason=f'запуске дочернего процесса «{name}»')

    @classmethod
    async def spawn_async(cls, kernel, argv, *, cwd=None, env=None, new_group=False, stderr_tail_bytes=None, name):
        """Запустить процесс актом `proc.spawn` (блокировки запуска проверяет акт); `new_group` — в своей группе
        процессов: тогда `kill_async(tree=True)` убивает его вместе с потомками."""
        if kernel is None:
            raise TypeError('ChildProcess: нужно ядро — процесс запускается актом')
        if not isinstance(name, str) or not name:
            raise TypeError('имя дочернего процесса обязательно — по нему он виден в диагностике')
        settings = kernel.settings
        spawn = kernel.acts.kernel_get_act_atomic(act_names.PROC_SPAWN_ACT_NAME)
        handles = spawn.run(tuple(argv), cwd, env, new_group).value
        return cls(kernel, handles,
                   stderr_tail_bytes=stderr_tail_bytes if stderr_tail_bytes is not None else settings.transport_stderr_tail_bytes,
                   name=name, quantum=settings.transport_wait_quantum)

    # --- свойства ---

    @property
    def name(self):
        return self._name

    @property
    def exit_code(self):
        return self._exit_code

    @property
    def is_closed(self):
        return self._closed

    @property
    def stderr_tail(self):
        """Снимок хвоста stderr (не больше `stderr_tail_bytes` последних байт)."""
        return b''.join(self._stderr)

    # --- канал ---

    def channel(self, *, chunk_size=None):
        """Канал байт над stdin/stdout ребёнка; один на процесс."""
        if self._channel is None:
            self._channel = ActStdioChannel(self._kernel, read_talon=self._handles.stdout,
                                            write_talon=self._handles.stdin, chunk_size=chunk_size,
                                            quantum=self._quantum, name=f'{self._name}.stdio')
        return self._channel

    async def _pump_stderr(self):
        try:
            while not self._closed and self._kernel.is_alive():
                piece = await self._stderr_channel.pop_bytes_async()
                if piece is None:
                    return
                if piece:
                    self._stderr.append(piece)
                    self._stderr_size += len(piece)
                    while self._stderr_size > self._stderr_limit and len(self._stderr) > 1:
                        self._stderr_size -= len(self._stderr.popleft())
                    if self._stderr_size > self._stderr_limit:
                        last = self._stderr.pop()
                        self._stderr.append(last[-self._stderr_limit:])
                        self._stderr_size = len(self._stderr[0])
        except TalonError:
            return
        finally:
            self._stderr_done = True

    # --- жизнь процесса ---

    def alive_non_atomic(self):
        """Жив ли процесс актом `proc.alive`; после известного кода выхода — `False` без акта."""
        if self._exit_code is not None:
            return False
        try:
            return bool(self._alive_act.run(self._handles.process).value)
        except TalonError:
            return False

    async def alive_async(self):
        if self._exit_code is not None:
            return False
        try:
            return bool((await self._kernel.acts.kernel_get_act_atomic(act_names.PROC_ALIVE_ASYNC_ACT_NAME)
                         .run_async(self._handles.process)).value)
        except TalonError:
            return False

    async def wait_async(self, timeout):
        """Код выхода или `None`, если процесс не завершился за `timeout` секунд."""
        if self._exit_code is not None:
            return self._exit_code
        try:
            code = (await self._wait_act.run_async(self._handles.process, timeout)).value
        except TalonError:
            return self._exit_code
        if code is not None:
            self._exit_code = code
        return code

    async def kill_async(self, *, tree=False):
        """`True` — сигнал послан; `False` — процесс уже завершён. `tree=True` — вместе с потомками (процесс запущен
        с `new_group`): группа добивается и после выхода лидера, пока его талон не погашен уборкой."""
        try:
            return bool(self._kill_act.run(self._handles.process, tree).value)
        except TalonError:
            return False

    # --- закрытие ---

    def _close_talon(self, talon):
        try:
            self._close_act.run(talon)
        except TalonError:
            pass

    async def close_async(self, *, kill_timeout=None, kill_tree=False):
        """Идемпотентно: закрыть канал (stdin — конец потока ребёнку), дождаться, при нужде убить и дождаться ещё
        раз, остановить чтение stderr, погасить талоны."""
        if self._closed:
            return
        self._closed = True
        timeout = kill_timeout if kill_timeout is not None else self._kernel.settings.transport_kill_timeout
        if self._channel is not None:
            await self._channel.close_async()
        else:
            self._close_talon(self._handles.stdin)
            self._close_talon(self._handles.stdout)
        if await self.wait_async(timeout) is None:
            await self.kill_async(tree=kill_tree)
            await self.wait_async(timeout)
        await self._stderr_channel.close_async()

    def debug_snapshot(self):
        return {'name': self._name, 'exit_code': self._exit_code, 'closed': self._closed,
                'stderr_tail_bytes': self._stderr_size}
