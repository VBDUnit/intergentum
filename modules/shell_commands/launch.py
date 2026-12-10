# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Запуск процесса и возка текста (арх §10, II.7): всё, что пересекает границу процесса, — актами. Общий для обоих
тулов модуля: `run_shell_command_full` приносит argv оболочки, `run_process` — argv программы (письмо сессии графов
02.11).

Процесс поднимается `proc.spawn` в своей группе (`new_group=True`): тогда снятие по таймауту убивает и потомков
(`proc.kill(tree=True)`). Вход: без аргумента `stdin` закрывается сразу (`stdio.close`), иначе команда, ждущая ввода,
висела бы до таймаута (В6); с аргументом — текст уходит процессу задачей-питателем (`stdio.write` порциями, в
кодировке локали, как и вывод), затем вход закрывается. Питатель — отдельная задача, а не шаг перед ожиданием: процесс
читает вход и одновременно пишет вывод, и запись большого входа, пока никто не читает вывод, встала бы взаимно. Два
потока вывода читаются параллельно задачами-насосами (`stdio.read.*`),
декодируются по локали с заменой битых байт. Каждая строка — отдельное сообщение ленты; незаконченная строка видна
сразу, CR завершает очередную отметку прогресса. stderr помечается отдельно (II.3.2). Для ответа вывод копится в ограниченный
накопитель (голова и хвост с пометкой в середине — §II.7, В5); полный вывод остаётся в ленте тула.

Снятие (таймаут ядра, отмена, выгрузка) приходит `CancelledError` в точку `await` тела тула; тело зовёт `terminate()`
в `finally` — он убивает группу, дожидается задач ввода-вывода и закрывает трубы. Своих исключений не глушит: что сломалось в
коде — пусть летит, ядро поймает (воронка 080)."""
import asyncio
import codecs
from contextlib import ExitStack

from kernel.acts import names as act_names
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL
from modules.shell_commands import state, texts

MODULE = 'shell_commands'
IMPORT_KEY = 'import'
#: Байт за одно чтение насоса: размер трубы ОС по умолчанию (Linux — 64 КиБ).
PUMP_CHUNK = 65536
#: Запись пачкой сокращает число входов в ядро. Размер ограничен, чтобы уступать цикл на потоке коротких строк.
FEED_BATCH = 64
#: Предел одного ожидания данных насосом, секунды: данные отдаются сразу по приходу, предел лишь задаёт, как часто
#: простаивающий поток стоит одного вызова акта; конец потока приходит сразу.
PUMP_WAIT = 10.0
#: Квант ожидания завершения процесса: команда может идти долго, но проверять «ещё жив?» чаще секунды незачем.
WAIT_POLL = 1.0
#: Срок прибрать процесс после снятия, секунды: убитый сигналом процесс ОС прибирает за миллисекунды.
REAP_WAIT = 5.0


def locale_encoding(ctx):
    """Кодировка вывода по локали ОС (атомарный акт `sys.locale`); не распознали — UTF-8 (арх В5)."""
    raw = ctx.kernel_get_act_atomic(act_names.LOCALE_ACT_NAME).run().value or ''
    name = raw.rpartition('.')[2] or 'utf-8'
    try:
        codecs.lookup(name)
        return name
    except LookupError:
        return 'utf-8'


class Accumulator:
    """Ограниченный накопитель вывода для ОТВЕТА тула: голова и хвост, в середине — пометка обрезки. Полный вывод в
    памяти не держится — он уже уходит в ленту тула по мере поступления (II.7)."""

    def __init__(self, limit):
        self.limit = max(limit, 0)
        self.head_cap = self.limit // 2
        self.tail_cap = self.limit - self.head_cap
        self.buf = ''
        self.head = ''
        self.tail = ''
        self.overflow = False
        self.total = 0

    def add(self, text):
        if not text:
            return
        self.total += len(text)
        if self.limit == 0:
            return
        if not self.overflow:
            self.buf += text
            if len(self.buf) > self.limit:
                self.overflow = True
                self.head = self.buf[:self.head_cap]
                self.tail = self.buf[-self.tail_cap:] if self.tail_cap else ''
                self.buf = ''
        elif self.tail_cap:
            self.tail = (self.tail + text)[-self.tail_cap:]

    def pieces(self):
        """`(куски вывода, обрезан ли)` для меченых чанков ответа: без обрезки — один кусок, с обрезкой — голова и хвост
        порознь (пометка обрезки — чужой текст, ей место в своём чанке между ними); пустые куски выброшены."""
        if self.limit == 0:
            return (), self.total > 0
        if not self.overflow:
            return tuple(piece for piece in (self.buf,) if piece), False
        return tuple(piece for piece in (self.head, self.tail) if piece), True


class _ConsoleFeed:
    """По одному сообщению на строку одного декодированного потока."""

    def __init__(self, ctx, activity_id, prefix):
        self._ctx = ctx
        self._activity_id = activity_id
        self._prefix = prefix
        self._message_id = None
        self._chunk_length = 0
        self._previous_cr = False

    async def write(self, text):
        # CR публикуется без ожидания следующей порции. Если это начало CRLF, LF уже учтён.
        if self._previous_cr and text.startswith('\n'):
            text = text[1:]
        self._previous_cr = text.endswith('\r')
        lines = text.replace('\r\n', '\n').replace('\r', '\n').split('\n')
        end = len(lines) - 1
        start = 0
        if end and self._message_id is not None:
            if lines[0]:
                self._extend(lines[0])
            self._message_id = None
            start = 1
        for offset in range(start, end, FEED_BATCH):
            batch_end = min(offset + FEED_BATCH, end)
            self._ctx.kernel_add_multi_messages_atomic(
                tuple((self._activity_id, self._message(line)) for line in lines[offset:batch_end]))
            if batch_end < end:
                await asyncio.sleep(0)      # уступить цикл, не ждать таймера между пачками
        if lines[-1]:
            if self._message_id is None:
                message = self._message(lines[-1])
                self._message_id = self._ctx.kernel_add_message_atomic(self._activity_id, message)
                self._chunk_length = len(self._prefix) + len(lines[-1])
            else:
                self._extend(lines[-1])

    def _message(self, text):
        body = self._prefix + text or '\n'
        message = Message((TextChunk(body),))
        message.meta.set(AREA_GLOBAL, IMPORT_KEY, MODULE)
        return message

    def _extend(self, text):
        # Склейка копирует последний чанк под замком ядра. Не склеивать бесконечно длинную строку в один чанк.
        length = self._chunk_length + len(text)
        concatenate = length <= PUMP_CHUNK
        self._ctx.kernel_append_chunk_atomic(self._activity_id, self._message_id, TextChunk(text),
                                             concatenate=concatenate)
        self._chunk_length = length if concatenate else len(text)


class Execution:
    """Один запуск команды: процесс, два насоса вывода, накопители ответа, снятие."""

    def __init__(self, ctx, activity_id, argv, cwd, encoding, output_limit, stdin_data=None):
        self._ctx = ctx
        self._activity_id = activity_id
        self._argv = argv
        self._cwd = cwd
        self._encoding = encoding
        self._stdin_data = stdin_data               # байты на вход процессу или None — вход закрыть сразу
        self._talons = None
        self._io_tasks = []
        self._terminated = False
        self.code = None
        self.natural_exit = False       # процесс завершился сам (а не снят нами) — для различения «упал» / «сняли»
        self.started = False
        self.launch_error = None
        self.out = Accumulator(output_limit)
        self.err = Accumulator(output_limit)

    def _act(self, name):
        return self._ctx.kernel_get_act_atomic(name)

    async def _pump(self, stream_talon, is_err):
        """Единственный читатель потока воркера: порции — в ленту и накопитель, конец — по `None`."""
        accumulator = self.err if is_err else self.out
        feed = _ConsoleFeed(self._ctx, self._activity_id, texts.text('stderr_prefix') if is_err else '')
        decoder = codecs.getincrementaldecoder(self._encoding)(errors='replace')
        reader = (await self._act(act_names.STDIO_READ_BEGIN_ACT_NAME).run_async(stream_talon, PUMP_CHUNK)).value
        try:
            while state.alive():
                data = (await self._act(act_names.STDIO_READ_NEXT_ACT_NAME).run_async(reader, PUMP_WAIT)).value
                if data is None:
                    break
                if data:
                    text = decoder.decode(data)
                    if text:
                        accumulator.add(text)
                        await feed.write(text)
            tail = decoder.decode(b'', final=True)
            if tail:
                accumulator.add(tail)
                await feed.write(tail)
        finally:
            if state.alive():
                await self._act(act_names.STDIO_READ_FINISH_ACT_NAME).run_async(reader)

    async def _feed(self, data):
        """Единственный писатель входа процесса: байты порциями (каждая — один акт со своим дедлайном), затем вход
        закрывается. Процесс закрыл вход, не дочитав (`head`, программа, которой вход не нужен), — это обычная
        семантика трубы, а не сбой: остаток не нужен никому, вход закрывается так же."""
        try:
            for start in range(0, len(data), PUMP_CHUNK):
                if not state.alive():
                    return
                await self._act(act_names.STDIO_WRITE_ACT_NAME).run_async(self._talons.stdin,
                                                                         data[start:start + PUMP_CHUNK])
        except BrokenPipeError:
            pass
        self._close_stream(self._talons.stdin)

    def _close_stream(self, talon):
        """Закрыть трубу и погасить её талон. Повторное закрытие своего талона — тихий успех акта."""
        if state.alive():
            self._act(act_names.STDIO_CLOSE_ACT_NAME).run(talon)

    def start(self):
        """Поднять процесс в своей группе, пустить насосы, закрыть вход сразу или пустить питателя входа. Сбой запуска
        — `started=False` и причина."""
        try:
            # Синхронный акт, а не двойник `_async`: отмена ожидания двойника прерывает лишь ожидание, а процесс в
            # потоке пула рождается всё равно — талоны пропали бы, и процесс некому было бы снять (найдено стендом
            # python_scripts 21.10). Запуск — миллисекунды; точки `await` между рождением процесса и талонами нет.
            self._talons = self._act(act_names.PROC_SPAWN_ACT_NAME).run(self._argv, self._cwd, None, True).value
        except OSError as error:
            self.launch_error = str(error)
            return False
        self.started = True
        if not self._stdin_data:
            self._close_stream(self._talons.stdin)
        for talon, is_err, name in ((self._talons.stdout, False, 'оболочка: stdout'),
                                    (self._talons.stderr, True, 'оболочка: stderr')):
            task = self._ctx.kernel_spawn_task_non_atomic(self._pump, talon, is_err, name=name, awaited=True)
            self._io_tasks.append(task)
        if self._stdin_data:
            self._io_tasks.append(self._ctx.kernel_spawn_task_non_atomic(self._feed, self._stdin_data,
                                                                         name='оболочка: stdin', awaited=True))
        return True

    async def wait(self):
        """Дождаться завершения; код в `self.code`. Отмена (таймаут, выгрузка) прилетит `CancelledError` из `await`."""
        # proc.wait гасит талон процесса. Пока потомок держит трубу, талон нужен для снятия группы по отмене.
        for task in self._io_tasks:
            await task.result_async(state.alive)
        while state.alive():
            code = (await self._act(act_names.PROC_WAIT_ACT_NAME).run_async(self._talons.process, WAIT_POLL)).value
            if code is not None:
                self.code = code
                self.natural_exit = True
                break
        return self.code

    async def terminate(self):
        """По отмене снять группу и дождаться задач, освободить талоны всех труб."""
        if not self.started or self._terminated:
            return
        self._terminated = True
        with ExitStack() as cleanup:
            # read.finish гасит талон читателя. Закрытие каждой трубы относится к самому запуску.
            for talon in (self._talons.stdin, self._talons.stdout, self._talons.stderr):
                cleanup.callback(self._close_stream, talon)
            if self.code is None:
                for task in self._io_tasks:
                    task.cancel()
                await self._kill_and_reap()
                for task in self._io_tasks:
                    await task.join_async(state.alive)

    async def _kill_and_reap(self):
        try:
            await self._act(act_names.async_twin(act_names.PROC_KILL_ACT_NAME)).run_async(self._talons.process, True)
        except OSError:
            pass                                        # группы уже нет — все вышли
        try:
            code = (await self._act(act_names.PROC_WAIT_ACT_NAME).run_async(self._talons.process, REAP_WAIT)).value
            if code is not None and self.code is None:
                self.code = code
        except OSError:
            pass
