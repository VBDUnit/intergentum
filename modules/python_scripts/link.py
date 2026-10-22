# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Связь с процессом скрипта по трём проводам (арх §10, II.8; решение архитектора 21.10): всё, что пересекает
границу процесса, — актами.

Процесс поднимается `proc.spawn` в своей группе (`new_group=True`): снятие по таймауту, отмене или выгрузке убивает
и всё, что скрипт успел запустить (`proc.kill(tree=True)`). Рамки — единицы нативного протокола ядра (один блок 078
на единицу, `NativeTransportProtocol`; им же пользуются универсальный воркер и комнаты-процессы): задание и ответы
`sfs` уходят в stdin процесса актом `stdio.write`, вывод скрипта, запросы `sfs` и итог приходят из stdout актами
`stdio.read.*`. **Читает stdout само тело тула** (`receive`): обработчик запросов `sfs` зовёт файловые акты, и
затенённый акт модуля работы с файлами узнаёт ленту по контексту тела — задача модуля этот контекст потеряла бы.

Настоящий stderr процесса — только диагностика поломки самого воркера (вывод скрипта воркер упаковывает в рамки):
его читает задача-насос в ограниченный хвост для оповещения `worker_crashed`.

**Кривая рамка — не наша поломка, а поломка чужого процесса** (арх II.6.3): единица больше потолка или
нечитаемая — `WorkerProtocolError`, тело снимет процесс и ответит агенту, наш процесс не падает и не съедает память."""
import collections

from kernel.acts import names as act_names
from kernel.serialization.structural import (RECIPIENT_PROCESS_WITHOUT_KERNEL, DetachedUnpackContext, PackModes)
from kernel.transport.errors import TransportProtocolError
from kernel.transport.native_protocol import NativeTransportProtocol
from kernel.transport.protocol import KIND_OBJECT
from modules.python_scripts import state

#: Байт за одно чтение: размер трубы ОС по умолчанию (Linux — 64 КиБ).
PUMP_CHUNK = 65536
#: Предел одного ожидания данных, секунды: данные отдаются сразу по приходу, предел лишь задаёт, как часто
#: простаивающий поток стоит одного вызова акта; конец потока приходит сразу.
PUMP_WAIT = 10.0
#: Потолок одной рамки из процесса скрипта, байт: крупнее неё приходит только значение скрипта, а гигабайт результата
#: место в папке результатов, не в рамке; без потолка кривая длина в заголовке заставила бы нас ждать и копить.
FRAME_CEILING = 1 << 30
#: Хвост диагностики воркера в оповещении, символов: трассировки Python хватает с запасом.
DIAG_TAIL = 16384
#: Срок прибрать процесс после снятия или после итога, секунды: вышедший процесс ОС прибирает за миллисекунды.
REAP_WAIT = 5.0


class WorkerProtocolError(Exception):
    """Процесс скрипта нарушил протокол рамок: чужие байты, рамка больше потолка, нечитаемая единица."""


class WorkerLink:
    """Один процесс скрипта: запуск, рамки туда и обратно, хвост диагностики, снятие."""

    def __init__(self, ctx):
        self._ctx = ctx
        self._talons = None
        self._reader = None
        self._diag_task = None
        self._diag = ''
        self._to_worker = NativeTransportProtocol(pack_modes=PackModes(recipient=RECIPIENT_PROCESS_WITHOUT_KERNEL),
                                                  unpack_context=DetachedUnpackContext())
        self._decoder = NativeTransportProtocol(pack_modes=PackModes(recipient=RECIPIENT_PROCESS_WITHOUT_KERNEL),
                                                unpack_context=DetachedUnpackContext(),
                                                max_unit_bytes=FRAME_CEILING).decoder()
        self._pending = collections.deque()
        self._ended = False
        self.code = None
        self.started = False
        self.launch_error = None

    def _act(self, name):
        return self._ctx.kernel_get_act_atomic(name)

    @property
    def diagnostics(self):
        return self._diag

    async def start(self, argv, cwd):
        """Поднять процесс в своей группе и пустить насос диагностики. Сбой запуска — `False` и причина."""
        try:
            # Синхронный акт, а не двойник `_async`: отмена ожидания двойника прерывает лишь ожидание, а процесс в
            # потоке пула рождается всё равно — талоны пропали бы, и процесс некому было бы снять (найдено стендом:
            # выгрузка посреди сборки каталога). Запуск — миллисекунды; точки `await` между рождением процесса и
            # талонами здесь нет.
            self._talons = self._act(act_names.PROC_SPAWN_ACT_NAME).run(argv, cwd, None, True).value
        except OSError as error:
            self.launch_error = str(error)
            return False
        self.started = True
        self._reader = (await self._act(act_names.STDIO_READ_BEGIN_ACT_NAME).run_async(self._talons.stdout,
                                                                                         PUMP_CHUNK)).value
        self._diag_task = self._ctx.kernel_spawn_task_non_atomic(self._pump_diagnostics, name='python: диагностика',
                                                                  awaited=True)
        return True

    async def _pump_diagnostics(self):
        reader = (await self._act(act_names.STDIO_READ_BEGIN_ACT_NAME).run_async(self._talons.stderr, PUMP_CHUNK)).value
        try:
            while state.alive():
                data = (await self._act(act_names.STDIO_READ_NEXT_ACT_NAME).run_async(reader, PUMP_WAIT)).value
                if data is None:
                    break
                if data:
                    self._diag = (self._diag + data.decode('utf-8', 'replace'))[-DIAG_TAIL:]
        finally:
            if state.alive():
                await self._act(act_names.STDIO_READ_FINISH_ACT_NAME).run_async(reader)

    async def send(self, value):
        data, _holds = self._to_worker.encode_object(value)
        await self._act(act_names.STDIO_WRITE_ACT_NAME).run_async(self._talons.stdin, data)

    async def receive(self):
        """Следующая рамка процесса или `None` — конец потока (процесс закрыл stdout или вышел)."""
        while not self._pending:
            if self._ended or not state.alive():
                return None
            data = (await self._act(act_names.STDIO_READ_NEXT_ACT_NAME).run_async(self._reader, PUMP_WAIT)).value
            if data is None:
                self._ended = True
                return None
            if not data:
                continue
            try:
                units = self._decoder.feed(data)
            except TransportProtocolError as error:
                raise WorkerProtocolError(str(error)) from None
            for unit in units:
                if unit.kind != KIND_OBJECT:
                    raise WorkerProtocolError(f'a frame from the script process could not be restored: {unit.value}')
                self._pending.append(unit.value)
        return self._pending.popleft()

    async def _close_reader(self):
        if self._reader is not None and state.alive():
            reader, self._reader = self._reader, None
            await self._act(act_names.STDIO_READ_FINISH_ACT_NAME).run_async(reader)

    async def reap(self):
        """Дождаться выхода процесса после итога; код — в `self.code`. Не вышел за срок — снять."""
        code = (await self._act(act_names.PROC_WAIT_ACT_NAME).run_async(self._talons.process, REAP_WAIT)).value
        if code is None:
            await self.terminate()
        else:
            self.code = code
            await self._close_reader()
        await self._finish_diagnostics()

    async def _finish_diagnostics(self):
        if self._diag_task is not None:
            task, self._diag_task = self._diag_task, None
            await task.result_async(state.alive)
        await self._close_streams()

    async def _close_streams(self):
        """Закрыть три потока процесса и погасить их талоны: вышедший процесс их уже не держит, а талоны карантина
        живут до закрытия."""
        if self._talons is None or not state.alive():
            return
        talons, self._talons = self._talons, None
        for stream in (talons.stdin, talons.stdout, talons.stderr):
            await self._act(act_names.async_twin(act_names.STDIO_CLOSE_ACT_NAME)).run_async(stream)

    async def terminate(self):
        """Снять группу и прибрать процесс. Идемпотентно: вышедший процесс не трогается."""
        if not self.started or self._talons is None or not state.alive():
            return                                      # выгруженному модулю акты не служат
        if self.code is not None:
            await self._close_reader()
            await self._close_streams()
            return
        await self._close_reader()
        try:
            await self._act(act_names.async_twin(act_names.PROC_KILL_ACT_NAME)).run_async(self._talons.process, True)
        except OSError:
            pass                                        # группы уже нет — все вышли
        try:
            code = (await self._act(act_names.PROC_WAIT_ACT_NAME).run_async(self._talons.process, REAP_WAIT)).value
        except OSError:
            code = None                                 # процесс уже прибран
        self.code = code if code is not None else self.code
        if self._diag_task is not None:
            task, self._diag_task = self._diag_task, None
            task.cancel()
        await self._close_streams()
