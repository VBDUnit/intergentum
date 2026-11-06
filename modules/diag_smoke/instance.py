# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Процесс копии системы (арх §7, §II.1; ТЗ `TZ_module_smoke` §6, §8): запуск, строки stdout, реплики в stdin,
хвост stderr, снос — всё, что пересекает границу процесса, — актами ядра.

Копия поднимается `proc.spawn` в своей группе: снос убивает и всё, что она успела запустить (`proc.kill(tree=True)`).
Запуск — синхронным актом: между рождением процесса и талонами нет точки `await` (отмена ожидания двойника `_async`
прерывала бы лишь ожидание, процесс родился бы без талонов — образец `python_scripts/link.py`).

Строки stdout разбирает декодер текстового протокола ядра (`kernel/transport/text_protocol.py`: перевод строки
внутри сообщения приходит как `\\v`, декодер возвращает `\\n`); реплика в stdin кодируется тем же протоколом. Своего
разбора строк нет.

Снос (арх §7): закрыть stdin (EOF — модуль старта копии по `[eof]` завершает корень сам) → ждать выхода → мягкий
`proc.terminate` → ждать → `proc.kill` всей группы. Ожидания — секундомером ядра квантами с проверкой «модуль жив»."""
from kernel.acts import names as act_names
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.serialization.structural import DetachedUnpackContext
from kernel.transport.text_protocol import TextTransportProtocol
from modules.diag_smoke import state

#: Байт за одно чтение: размер трубы ОС по умолчанию (Linux — 64 КиБ).
READ_CHUNK = 65536
#: Предел одного ожидания строки, секунды: данные отдаются сразу по приходу; предел задаёт, как часто тело тула
#: смотрит на срок прогона и на отмену, — секунда точности срока прогона хватает.
READ_QUANTUM = 1.0
#: Квант опроса «вышел ли процесс» при сносе: процессу на конец ввода и мягкий сигнал нужны доли секунды.
POLL_QUANTUM = 0.2
#: Ожидание исчезновения после жёсткого сигнала: ОС снимает процесс сразу, запас — на уборку его ресурсов.
HARD_SETTLE = 2.0
_SPAWN = act_names.PROC_SPAWN_ACT_NAME
_WAIT = act_names.PROC_WAIT_ACT_NAME
_KILL = act_names.async_twin(act_names.PROC_KILL_ACT_NAME)
_TERMINATE = act_names.async_twin(act_names.PROC_TERMINATE_ACT_NAME)
_START_TOKEN = act_names.PROCESS_START_TOKEN_ACT_NAME
_READ_BEGIN = act_names.STDIO_READ_BEGIN_ACT_NAME
_READ_NEXT = act_names.STDIO_READ_NEXT_ACT_NAME
_READ_FINISH = act_names.STDIO_READ_FINISH_ACT_NAME
_WRITE = act_names.STDIO_WRITE_ACT_NAME
_CLOSE = act_names.async_twin(act_names.STDIO_CLOSE_ACT_NAME)


def _text(message):
    return ''.join(chunk.text for chunk in message.chunks_non_atomic() if isinstance(chunk, TextChunk))


class Instance:
    """Одна копия системы: запуск, разговор по строкам, хвост stderr, снос."""

    def __init__(self, ctx, stderr_tail_chars):
        self._ctx = ctx
        self._tail_limit = stderr_tail_chars
        self._protocol = TextTransportProtocol(unpack_context=DetachedUnpackContext())
        self._decoder = self._protocol.decoder()
        self._talons = None
        self._reader = None
        self._stderr_task = None
        self._stderr = ''
        self._input_open = False
        self.pid = None
        self.code = None
        self.output_ended = False

    def _act(self, name):
        return self._ctx.kernel_get_act_atomic(name)

    @property
    def stderr_tail(self):
        return self._stderr

    async def start_async(self, argv, cwd):
        """Поднять копию в своей группе; читатели stdout и stderr. Сбой запуска — `OSError` вызывающему."""
        self._talons = self._act(_SPAWN).run(list(argv), cwd, None, True).value
        self.pid = self._talons.pid
        self._input_open = True
        self._reader = (await self._act(_READ_BEGIN).run_async(self._talons.stdout, READ_CHUNK)).value
        self._stderr_task = self._ctx.kernel_spawn_task_non_atomic(self._pump_stderr, name='diag_smoke: stderr копии',
                                                                    awaited=True)

    async def _pump_stderr(self):
        reader = (await self._act(_READ_BEGIN).run_async(self._talons.stderr, READ_CHUNK)).value
        try:
            while state.alive():
                data = (await self._act(_READ_NEXT).run_async(reader, READ_QUANTUM * 10)).value
                if data is None:
                    break
                if data and self._tail_limit:
                    self._stderr = (self._stderr + data.decode('utf-8', 'replace'))[-self._tail_limit:]
        finally:
            if state.alive():
                await self._act(_READ_FINISH).run_async(reader)

    async def lines_async(self):
        """Строки stdout, пришедшие за один квант ожидания: кортеж (может быть пуст). Конец потока — `output_ended`."""
        if self.output_ended or self._reader is None:
            return ()
        data = (await self._act(_READ_NEXT).run_async(self._reader, READ_QUANTUM)).value
        if data is None:
            self.output_ended = True
            units = self._decoder.finish()
        elif not data:
            return ()
        else:
            units = self._decoder.feed(data)
        return tuple(_text(unit.value) for unit in units)

    async def say_async(self, line):
        """Реплика человека — строкой в stdin копии (кодером текстового протокола)."""
        data, _holds = self._protocol.encode_message(Message((TextChunk(line),)))
        await self._act(_WRITE).run_async(self._talons.stdin, data)

    async def close_input_async(self):
        """Закрыть stdin копии (EOF): разговор окончен. Повторно — тихо."""
        if self._input_open and self._talons is not None and state.alive():
            self._input_open = False
            await self._act(_CLOSE).run_async(self._talons.stdin)

    async def wait_exit_async(self, seconds):
        """Ждать выхода копии не дольше `seconds` рабочих секунд → код выхода или `None`."""
        if self.code is not None:
            return self.code
        deadline = self._ctx.kernel_create_stopwatch_atomic(seconds)
        while state.alive():
            code = (await self._act(_WAIT).run_async(self._talons.process, 0)).value
            if code is not None:
                self.code = code
                return code
            if deadline.expired:
                return None
            await self._ctx.kernel_create_stopwatch_atomic(POLL_QUANTUM).wait_async(sanity=state.alive)
        return None

    async def demolish_async(self, eof_grace, terminate_grace):
        """Снос копии: EOF → ждать → мягкий сигнал → ждать → жёсткий всей группе. → `True`, если процесс снят."""
        if self._talons is None or not state.alive():
            return True
        await self.close_input_async()
        if await self.wait_exit_async(eof_grace) is None:
            token = self._act(_START_TOKEN).run(self.pid).value
            if token is not None:
                try:
                    await self._act(_TERMINATE).run_async(self.pid, token, False)
                except OSError:
                    pass                                # уже вышел между опросом и сигналом
            if await self.wait_exit_async(terminate_grace) is None:
                try:
                    await self._act(_KILL).run_async(self._talons.process, True)
                except OSError:
                    pass                                # группы уже нет — все вышли
                await self.wait_exit_async(HARD_SETTLE)
        await self.release_async()
        return self.code is not None

    async def release_async(self):
        """Погасить читателей и потоки вышедшего процесса (талоны карантина живут до закрытия)."""
        if self._talons is None or not state.alive():
            return
        if self._stderr_task is not None:
            task, self._stderr_task = self._stderr_task, None
            if self.code is None:
                task.cancel()                           # процесс не снялся: конца его stderr не дождаться
            else:
                await task.result_async(state.alive)
        if self._reader is not None:
            reader, self._reader = self._reader, None
            await self._act(_READ_FINISH).run_async(reader)
        talons, self._talons = self._talons, None
        for stream in (talons.stdin, talons.stdout, talons.stderr):
            await self._act(_CLOSE).run_async(stream)
