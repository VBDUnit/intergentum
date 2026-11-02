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
декодируются по локали с заменой битых байт и идут в ленту тула по мере поступления — stdout как есть, stderr с
пометкой, чтобы агент отличил результат от диагностики (II.3.2). Для ответа тула вывод копится в ограниченный
накопитель (голова и хвост с пометкой в середине — §II.7, В5); полный вывод остаётся в ленте тула.

Снятие (таймаут ядра, отмена, выгрузка) приходит `CancelledError` в точку `await` тела тула; тело зовёт `terminate()`
в `finally` — он убивает группу, дожидается насосов и прибирает процесс. Своих исключений не глушит: что сломалось в
коде — пусть летит, ядро поймает (воронка 080)."""
import codecs

from kernel.acts import names as act_names
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL
from modules.shell_commands import state, texts

MODULE = 'shell_commands'
IMPORT_KEY = 'import'
#: Байт за одно чтение насоса: размер трубы ОС по умолчанию (Linux — 64 КиБ).
PUMP_CHUNK = 65536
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
        self._readers = []
        self._terminated = False
        self.code = None
        self.natural_exit = False       # процесс завершился сам (а не снят нами) — для различения «упал» / «сняли»
        self.started = False
        self.launch_error = None
        self.out = Accumulator(output_limit)
        self.err = Accumulator(output_limit)

    def _act(self, name):
        return self._ctx.kernel_get_act_atomic(name)

    def _emit(self, is_err, text):
        """Сообщение в ленту тула с меткой `import` (продукт чужого кода); stderr — с пометкой, чтобы отличить от
        результата (II.3.2)."""
        body = (texts.text('stderr_prefix') + text) if is_err else text
        message = Message((TextChunk(body),))
        message.meta.set(AREA_GLOBAL, IMPORT_KEY, MODULE)
        self._ctx.kernel_add_message_atomic(self._activity_id, message)

    async def _pump(self, stream_talon, is_err):
        """Единственный читатель потока воркера: порции — в ленту и накопитель, конец — по `None`."""
        accumulator = self.err if is_err else self.out
        reader = (await self._act(act_names.STDIO_READ_BEGIN_ACT_NAME).run_async(stream_talon, PUMP_CHUNK)).value
        decoder = codecs.getincrementaldecoder(self._encoding)(errors='replace')
        try:
            while state.alive():
                data = (await self._act(act_names.STDIO_READ_NEXT_ACT_NAME).run_async(reader, PUMP_WAIT)).value
                if data is None:
                    break
                if data:
                    text = decoder.decode(data)
                    if text:
                        accumulator.add(text)
                        self._emit(is_err, text)
            tail = decoder.decode(b'', final=True)
            if tail:
                accumulator.add(tail)
                self._emit(is_err, tail)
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
        self._close_stdin()

    def _close_stdin(self):
        """Закрыть вход процесса (синхронный акт — миллисекунды). Повторное закрытие своего талона — тихий успех акта:
        вход закрывают и питатель (дописав), и `terminate` (на любом пути снятия)."""
        if state.alive():
            self._act(act_names.STDIO_CLOSE_ACT_NAME).run(self._talons.stdin)

    async def start(self):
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
            await self._act(act_names.async_twin(act_names.STDIO_CLOSE_ACT_NAME)).run_async(self._talons.stdin)
        self._readers = [
            self._ctx.kernel_spawn_task_non_atomic(self._pump, self._talons.stdout, False, name='оболочка: stdout',
                                                   awaited=True),
            self._ctx.kernel_spawn_task_non_atomic(self._pump, self._talons.stderr, True, name='оболочка: stderr',
                                                   awaited=True),
        ]
        if self._stdin_data:
            self._readers.append(self._ctx.kernel_spawn_task_non_atomic(self._feed, self._stdin_data,
                                                                        name='оболочка: stdin', awaited=True))
        return True

    async def wait(self):
        """Дождаться завершения; код в `self.code`. Отмена (таймаут, выгрузка) прилетит `CancelledError` из `await`."""
        while state.alive():
            code = (await self._act(act_names.PROC_WAIT_ACT_NAME).run_async(self._talons.process, WAIT_POLL)).value
            if code is not None:
                self.code = code
                self.natural_exit = True
                break
        for reader in self._readers:                    # дочитать концы потоков (трубы закрылись с выходом процесса);
            #                                             питатель к этому мигу дописал или получил «труба закрыта»
            await reader.result_async(state.alive)
        return self.code

    async def terminate(self):
        """Снять группу, дождаться насосов, прибрать процесс, закрыть вход. Идемпотентно: нормальному завершению не
        вредит (процесс уже вышел — сигнал не посылается, вход уже закрыт — повторное закрытие тихое)."""
        if not self.started or self._terminated:
            return
        self._terminated = True
        for reader in self._readers:                    # сперва отменить насосы: их `finally` освободит талоны чтения
            reader.cancel()
        if self.code is None:
            await self._kill_and_reap()
        # Вход — последним: после снятия и уборки процесса шаг записи питателя, оставшийся в потоке пула, уже получил
        # «труба закрыта», и поток закрывается не из-под живой записи.
        self._close_stdin()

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
