# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Дочерний процесс поверх актов `proc.*` и `stdio.*` (ТЗ 1.11б §2.7): запуск, канал байт над stdin/stdout,
хвост stderr кольцевым буфером, живость, ожидание, завершение, закрытие с уборкой талонов. Что за программа
запускается и что ходит по каналу — не знает; о приёмопередатчике не знает (связь односторонняя: функция
живости отдаётся ему снаружи). Уборка при остановке ядра без команды владельца не делается: владелец закрывает.
"""
import collections
import contextvars

from kernel import system_acts
from kernel.acts import TalonError
from kernel.acts import names as act_names
from kernel.acts.errors import ProcessTreeUnavailableError
from kernel.notifications import SEVERITY_WARNING
from kernel.transport.act_channel import ActStdioChannel
from sync.errors import WaitExhaustedError
from sync.tasks import TaskHandle
from kernel.tasks import schedule_or_defer_kernel_task


class ChildProcess:
    def __init__(self, kernel, handles, *, stderr_tail_bytes, name, quantum, on_stderr_line=None):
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
        self._on_stderr_line = on_stderr_line
        self._stderr_partial = b''
        get = kernel.acts.kernel_get_act_atomic
        self._alive_act = get(act_names.PROC_ALIVE_ACT_NAME)
        self._wait_act = get(act_names.PROC_WAIT_ACT_NAME)
        self._kill_act = get(act_names.PROC_KILL_ACT_NAME)
        # В корутине — только асинхронные двойники (TRN-07): синхронный акт остановил бы цикл на системном вызове.
        self._kill_async_act = get(act_names.async_twin(act_names.PROC_KILL_ACT_NAME))
        self._close_async_act = get(act_names.async_twin(act_names.STDIO_CLOSE_ACT_NAME))
        self._stderr_channel = ActStdioChannel(kernel, read_talon=handles.stderr, quantum=quantum,
                                               name=f'{name}.stderr')
        self._stderr_task = schedule_or_defer_kernel_task(
            kernel, TaskHandle(f'transport.{name}.stderr'), self._pump_stderr, (),
            context=contextvars.copy_context(), reason=f'запуске дочернего процесса «{name}»')

    @classmethod
    async def spawn_async(cls, kernel, argv, *, cwd=None, env=None, new_group=False, stderr_tail_bytes=None, name,
                          on_stderr_line=None):
        """Запустить процесс актом `proc.spawn` (блокировки запуска проверяет акт); `new_group` — в своей группе
        процессов: тогда `kill_async(tree=True)` убивает его вместе с потомками."""
        if kernel is None:
            raise TypeError('ChildProcess: нужно ядро — процесс запускается актом')
        if not isinstance(name, str) or not name:
            raise TypeError('имя дочернего процесса обязательно — по нему он виден в диагностике')
        settings = kernel.settings
        spawn = kernel.acts.kernel_get_act_atomic(act_names.async_twin(act_names.PROC_SPAWN_ACT_NAME))
        handles = (await spawn.run_async(tuple(argv), cwd, env, new_group)).value
        return cls(kernel, handles,
                   stderr_tail_bytes=stderr_tail_bytes if stderr_tail_bytes is not None else settings.transport_stderr_tail_bytes,
                   on_stderr_line=on_stderr_line,
                   name=name, quantum=settings.transport_wait_quantum)

    # --- свойства ---

    @property
    def pid(self):
        """pid дочернего процесса — из талонов запуска (перечень дочерних миров в кадрах снимков, 1.15б)."""
        return self._handles.pid

    @property
    def name(self):
        return self._name

    @property
    def stdio_talons(self):
        """`(stdin, stdout)` — талоны потоков ребёнка для конечной точки поверх синхронных актов (канал мира, ТЗ
        1.15ж, пакет 4.7: CH-06): талоны остаются у процесса (`owns_talons=False` у точки), гасит их `close_async`.
        Асинхронный канал над теми же потоками — `channel()`; одновременно одно из двух."""
        return self._handles.stdin, self._handles.stdout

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

    async def wait_stderr_async(self, timeout):
        """Дождаться, пока stderr дочитан до конца потока (процесс вышел и закрыл его), — чтобы последние строки
        (метки хода воркера, предсмертный вывод) попали в хвост и к слушателю до того, как об исходе отчитаются.
        `True` — дочитан; `False` — не дочитан за `timeout` секунд (поток держит кто-то ещё, например внук)."""
        if self._stderr_done:
            return True
        try:
            await self._stderr_task.result_within_async(timeout, system_acts.monotonic, self._quantum)
        except WaitExhaustedError:
            return False
        return True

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
            while self._stderr_channel.is_open and self._kernel.is_alive():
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
                    self._feed_lines(piece)
        except TalonError as error:
            if not self._closed:                  # талоны отозваны снаружи при живом ребёнке — не молчать
                self._notify_warning('transport.stderr_lost',
                                     f'дочерний процесс «{self._name}»: чтение stderr прервано — {error}')
            return
        finally:
            if self._stderr_partial:
                self._feed_lines(b'\n')           # конец потока: незаконченная строка — тоже строка
            self._stderr_done = True

    def _feed_lines(self, piece):
        """Слушателю строк — каждую законченную строку без перевода строки; незаконченный хвост ждёт продолжения.
        Задача чтения одна, поэтому хвост меняется только здесь."""
        if self._on_stderr_line is None:
            return
        *lines, self._stderr_partial = (self._stderr_partial + piece).split(b'\n')
        for line in lines:
            self._on_stderr_line(line.rstrip(b'\r'))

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

    def kill_non_atomic(self, *, tree=False):
        """`True` — сигнал послан; `False` — процесс уже завершён. `tree=True` — вместе с потомками (процесс запущен
        с `new_group`): группа добивается и после выхода лидера, пока его талон не погашен уборкой. Акт `proc.kill`
        синхронный — цикл событий не нужен (жнец без цикла, ТЗ 1.15ж, пакет 1.5)."""
        try:
            return bool(self._kill_act.run(self._handles.process, tree).value)
        except TalonError:
            return False

    async def kill_async(self, *, tree=False, fallback_to_process=False):
        """Асинхронный двойник. По явному разрешению при отсутствии группы завершить самого ребёнка."""
        try:
            return bool((await self._kill_async_act.run_async(self._handles.process, tree)).value)
        except ProcessTreeUnavailableError:
            if not (tree and fallback_to_process):
                raise
            return await self.kill_async()
        except TalonError:
            return False

    async def terminate_async(self, timeout, *, tree=True, fallback_to_process=False, force=False):
        """Единственная дверь завершения (арх 075 §5): дождаться выхода не дольше `timeout`; не вышел — убить
        (`tree` — вместе с группой) и дождаться ещё раз. `force` сразу посылает сигнал, пока талон ещё действует.
        Код выхода или `None`, если процесс пережил и убийство в пределах второго `timeout`."""
        code = None if force else await self.wait_async(timeout)
        if code is None:
            await self.kill_async(tree=tree, fallback_to_process=fallback_to_process)
            code = await self.wait_async(timeout)
        return code

    # --- закрытие ---

    def _notify_warning(self, code, text):
        kernel = self._kernel
        if kernel.is_alive():
            kernel.notifications.kernel_notify_atomic(SEVERITY_WARNING, code, text, source='transport')

    async def _close_talon_async(self, talon):
        """Погасить талон потока при закрытии без канала; талон уже отозван снаружи — WARNING, не тишина
        (повторное закрытие своё отсекает `_closed`)."""
        try:
            await self._close_async_act.run_async(talon)
        except TalonError as error:
            self._notify_warning('transport.talon_lost', f'дочерний процесс «{self._name}»: талон потока при '
                                                         f'закрытии уже отозван — {error}')

    async def close_async(self, *, kill_timeout=None, kill_tree=False, fallback_to_process=False, force=False,
                          exit_timeout=None):
        """Идемпотентно, порядок арх 075 §5 (вердикт 3.5): закрыть сторону записи (ребёнок видит конец stdin и
        выходит сам) → `terminate_async` → сторону чтения, дочитав её: идущее чтение канала доходит до конца потока
        ребёнка (последние единицы — ответ на `Finish`, предсмертный результат — не теряются), хвост stderr
        дочитывается; каждое дочитывание — не дольше `kill_timeout`; затем погасить талоны. При `force` сигнал
        посылается до закрытия записи, чтобы аварийный исход не зависел от реакции ребёнка на EOF."""
        if self._closed:
            return
        self._closed = True
        timeout = kill_timeout if kill_timeout is not None else self._kernel.settings.transport_kill_timeout
        exit_timeout = timeout if exit_timeout is None else exit_timeout
        try:
            if force:
                try:
                    await self.terminate_async(exit_timeout, tree=kill_tree, fallback_to_process=fallback_to_process,
                                               force=True)
                finally:
                    await self._close_write_async()
            else:
                try:
                    await self._close_write_async()
                finally:
                    await self.terminate_async(exit_timeout, tree=kill_tree, fallback_to_process=fallback_to_process)
        finally:
            await self._close_readers_async(timeout)

    async def _close_write_async(self):
        if self._channel is not None:
            await self._channel.close_write_async()
        else:
            await self._close_talon_async(self._handles.stdin)

    async def _close_readers_async(self, timeout):
        try:
            await self.wait_stderr_async(timeout)
        finally:
            try:
                channel = self._channel
                if channel is not None:
                    try:
                        await channel.wait_read_end_async(timeout)
                    finally:
                        await channel.close_async()
                else:
                    await self._close_talon_async(self._handles.stdout)
            finally:
                await self._stderr_channel.close_async()

    def debug_snapshot(self):
        return {'name': self._name, 'exit_code': self._exit_code, 'closed': self._closed,
                'stderr_tail_bytes': self._stderr_size}
