# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Транспорт stdio (спека MCP «Transports → stdio»): сервер — дочерний процесс, сообщения — строки JSON в его stdin и
stdout, stderr — его диагностика.

Акты ядра: запуск — `proc.spawn` в своей группе (сервер через `npx`/`uvx` рождает потомков — снимаются деревом);
запись — `stdio.write`; чтение — `stdio.read.begin/next/finish`; закрытие потоков — `stdio.close`; уборка —
`proc.wait`, снятие — `proc.kill` деревом. Запуск — синхронным актом, не двойником `_async`: отмена ожидания двойника
прервала бы лишь ожидание, а процесс в потоке пула родился бы всё равно и остался без талонов (урок стенда
`python_scripts` 21.10); запуск — миллисекунды, точки `await` между рождением и талонами нет.

Каждый поток читает одна задача-насос модуля: stdout — в кадрирование и дальше соединению, stderr — в хвост
(последние килобайты: что сказал сервер перед смертью). Конец stdout — конец канала (`on_closed`). Окружение
процесса — только перечень наследуемых переменных хозяина (`[stdio].inherit_env`) плюс свои из конфига: ключи и
токены системы чужому процессу не отдаются.
"""
from kernel.acts import names as act_names
from kernel.clock import ClockWaitAbandonedError
from modules.mcp_tools.transports import command
from modules.mcp_tools.transports.base import HINTS, Transport, TransportClosedError
from sync.async_floor import AsyncManualResetEvent

#: Байт за одно чтение насоса: размер трубы ОС по умолчанию (Linux — 64 КиБ); больше за раз всё равно не придёт.
PUMP_CHUNK = 65536
#: Предел одного ожидания данных насосом, секунды. Данные отдаются сразу по приходу (акт ждёт `select`); предел лишь
#: определяет, как часто молчащий сервер стоит одного вызова акта; конец трубы приходит сразу, не по пределу.
PUMP_WAIT = 10.0
#: Срок дождаться уборки процесса и конца насосов после снятия деревом, секунды: убитый сигналом процесс ОС прибирает
#: за миллисекунды; не прибрался — талон остаётся карантину ядра (сирота прибирается при выгрузке).
KILL_REAP_WAIT = 5.0
WINDOWS = 'Windows'


class StdioTransport(Transport):
    name = 'stdio'
    liftable = True

    def __init__(self, *args):
        super().__init__(*args)
        self._talons = None
        self._closing = False
        self._closed = False
        self._tail = bytearray()
        self._pumped = (AsyncManualResetEvent('mcp_tools.stdout_pumped'),
                        AsyncManualResetEvent('mcp_tools.stderr_pumped'))

    @property
    def pid(self):
        return self._talons.pid if self._talons is not None else None

    def _environment(self):
        env = {}
        reader = self.act(act_names.ENV_GET_ACT_NAME)
        for name in self.settings.stdio.inherit_env:
            value = reader.run(name, hints=HINTS).value
            if value is not None:
                env[name] = value
        env.update(self.server.env_dict())
        return env

    def _command(self, env):
        """Команда сервера; на Windows без пути и расширения — найденная по `PATH` и `PATHEXT` (`command.py`)."""
        if self.act(act_names.PLATFORM_ACT_NAME).run(hints=HINTS).value.system != WINDOWS:
            return self.server.command
        exists = self.act(act_names.FS_FILE_EXISTS_ACT_NAME)
        pathext = self.act(act_names.ENV_GET_ACT_NAME).run('PATHEXT', hints=HINTS).value     # хозяина: серверу не нужен
        return command.resolve(self.server.command, env.get('PATH'), pathext,
                               lambda candidate: bool(exists.run(candidate, hints=HINTS).value))

    async def open_async(self):
        env = self._environment()
        argv = [self._command(env)] + list(self.server.args)
        self._talons = self.act(act_names.PROC_SPAWN_ACT_NAME).run(argv, self.server.cwd or None, env,
                                                                    True, hints=HINTS).value
        self.ctx.kernel_spawn_task_non_atomic(self._pump_stdout, name=f'mcp: stdout сервера {self.server.name}')
        self.ctx.kernel_spawn_task_non_atomic(self._pump_stderr, name=f'mcp: stderr сервера {self.server.name}')

    async def _read_loop(self, stream_talon, sink):
        """Единственный читатель потока: порции — в `sink`, конец — выход. Поток закрывается здесь же (его талон —
        у насоса), модуль выгружен — уходит, не трогая актов погашенным контекстом."""
        ctx = self.ctx
        reader = (await self.act(act_names.STDIO_READ_BEGIN_ACT_NAME).run_async(stream_talon, PUMP_CHUNK,
                                                                                 hints=HINTS)).value
        try:
            while ctx.is_alive:
                try:
                    data = (await self.act(act_names.STDIO_READ_NEXT_ACT_NAME).run_async(reader, PUMP_WAIT,
                                                                                          hints=HINTS)).value
                except OSError:
                    return
                if data is None:
                    return
                if data:
                    await sink(data)
        finally:
            if ctx.is_alive:
                await self.act(act_names.STDIO_READ_FINISH_ACT_NAME).run_async(reader, hints=HINTS)
                await self.act(act_names.async_twin(act_names.STDIO_CLOSE_ACT_NAME)).run_async(stream_talon,
                                                                                               hints=HINTS)

    async def _pump_stdout(self):
        try:
            await self._read_loop(self._talons.stdout, self._feed)
        finally:
            self._pumped[0].set()
            if not self._closed and self.ctx.is_alive:      # модуль выгружен — сообщать некому
                self._closed = True
                rest = self.framer.pending
                self.on_closed('сервер закрыл свой вывод' if not rest
                               else f'сервер закрыл вывод посреди сообщения ({rest} байт не дошли)')

    async def _feed(self, data):
        items = self.framer.feed(data)
        if items:
            await self.on_items(items)

    async def _pump_stderr(self):
        try:
            await self._read_loop(self._talons.stderr, self._keep_tail)
        finally:
            self._pumped[1].set()

    async def _keep_tail(self, data):
        limit = self.settings.stdio.stderr_tail_kb * 1024
        if limit <= 0:
            return
        self._tail += data
        if len(self._tail) > limit:
            del self._tail[:len(self._tail) - limit]

    def failure_details(self):
        if not self._tail:
            return ''
        return bytes(self._tail).decode('utf-8', errors='replace').strip()

    async def send_async(self, data):
        if self._closed or self._closing or self._talons is None:
            raise TransportClosedError(f'канал до сервера {self.server.name!r} закрыт')
        try:
            await self.act(act_names.STDIO_WRITE_ACT_NAME).run_async(self._talons.stdin, data, hints=HINTS)
        except OSError as error:
            raise TransportClosedError(f'сервер {self.server.name!r} не принял сообщение: {error}') from None

    def alive(self):
        if self._closed or self._closing or self._talons is None or not self.ctx.is_alive:
            return False
        return self.act(act_names.PROC_ALIVE_ACT_NAME).run(self._talons.process, hints=HINTS).value

    async def close_async(self):
        """Вежливо: закрыть вход (сервер stdio по спеке выходит по концу входа) и подождать `kill_grace_sec`; не
        вышел — снять деревом; дождаться насосов и прибрать процесс. Повторный вызов — ничего. Модуль выгружен —
        снимать нечем: акты погашенным контекстом не зовутся (процесс снимет ядро с талонами карантина)."""
        if self._talons is None or self._closing:
            return
        self._closing = True
        self._closed = True
        ctx = self.ctx
        if not ctx.is_alive:
            return
        talons = self._talons
        await self.act(act_names.async_twin(act_names.STDIO_CLOSE_ACT_NAME)).run_async(talons.stdin, hints=HINTS)
        code = (await self.act(act_names.PROC_WAIT_ACT_NAME).run_async(talons.process,
                                                                        float(self.settings.stdio.kill_grace_sec),
                                                                        hints=HINTS)).value
        if code is None:
            await self.act(act_names.async_twin(act_names.PROC_KILL_ACT_NAME)).run_async(talons.process, True,
                                                                                         hints=HINTS)
        try:
            for pumped in self._pumped:
                await ctx.kernel_create_stopwatch_atomic(KILL_REAP_WAIT).wait_async(pumped, sanity=lambda: ctx.is_alive)
        except ClockWaitAbandonedError:
            return
        if code is None:
            await self.act(act_names.PROC_WAIT_ACT_NAME).run_async(talons.process, KILL_REAP_WAIT, hints=HINTS)
