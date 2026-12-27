# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# external-environment
"""Рабочий процесс (ТЗ §1.1, §1.2, §3.4, §3.12).

Пометка `external-environment`: файл исполняется только в рабочем процессе,
вне процесса системы. Здесь свои трубы, свой цикл событий и свои задачи -
двери хоста здесь нет и быть не должно: чужого механизма в рабочем процессе
нет по построению.

Здесь живут ОБА слоя - и разбор, и исполнение (§1.1). Причина не в опасности
разбора, а в том, что библиотека должна жить в одном месте: будь разбор
доступен у вызывающего, она оказалась бы загружена дважды, и появился бы
вопрос, та ли версия разбирает, что исполняет.

Запускается как `python -m <пакет>.worker <путь> <путь> ... [--role роль=имя ...]`,
где `<пакет>` - имя КАТАЛОГА пакета (`host_door.describe_worker()`): в рабочем
процессе пакет всегда пакет верхнего уровня, как бы он ни назывался у хозяина.
"""

from __future__ import annotations

import asyncio
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from . import serial
from .channel import (
    ByteSource,
    ChannelError,
    Exchange,
    Kind,
    encode,
    read_unit,
)
from .serial import SerialError
from .declaration import TeardownReason
from .executor import (
    CancelFlag,
    Cancelled,
    Context,
    Executor,
    RunParameters,
    Services,
    _call,
)
from .lexer import Limits
from .messages import Counters
from .registry import Registry
from .streams import Stream


#: Порция чтения канала.
_ПОРЦИЯ = 65536

#: Переменная окружения: `poll` - канал опросом на ЛЮБОЙ ОС. Нужна, чтобы ветку
#: Windows прогонять тестами на Linux; в работе её не ставят.
CHANNEL_ENV = "SAFESHELL_WORKER_CHANNEL"


class _КаналЦикла:
    """POSIX: канал средствами цикла событий (`connect_read_pipe`).

    Проверенный путь до 0.5.0. На POSIX трубы stdio годятся циклу как есть.
    """

    def __init__(self, вход: int, выход: int) -> None:
        self._вход = вход
        self._выход = выход
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None

    async def start(self) -> None:
        loop = asyncio.get_running_loop()
        self._reader = asyncio.StreamReader()
        await loop.connect_read_pipe(
            lambda: asyncio.StreamReaderProtocol(self._reader),
            os.fdopen(self._вход, "rb", buffering=0),
        )
        transport, protocol = await loop.connect_write_pipe(
            asyncio.streams.FlowControlMixin, os.fdopen(self._выход, "wb", buffering=0)
        )
        self._writer = asyncio.StreamWriter(transport, protocol, None, loop)

    async def read(self, сколько: int) -> bytes:
        return await self._reader.read(сколько)

    async def write(self, данные: bytes) -> None:
        self._writer.write(данные)
        await self._writer.drain()


class _КаналОпроса:
    """Windows: чтение ОПРОСОМ из самого цикла, запись - в своём потоке.

    ⚠ Почему не `connect_read_pipe`. На Windows цикл asyncio - Proactor на портах
    завершения: он работает только с «перекрытыми» (overlapped) дескрипторами, а
    анонимные трубы stdio дочернего процесса такими не бывают, кто бы его ни
    запускал. До 0.5.0 рабочий процесс падал при подъёме на ЛЮБОЙ строке:
    `OSError: [WinError 6]`. На Linux тот же код работал, и тесты этого не видели.

    ⚠ Почему не поток-читатель с блокирующим `os.read`. Проверено: пока цикл
    занят командой, которая считает и отдаёт управление `await asyncio.sleep(0)`,
    другой поток Python НЕ ПОЛУЧАЕТ GIL до конца команды - цикл на каждом шаге
    отпускает GIL на `select(0)` и сразу берёт обратно, и ожидающий поток так и
    не дожидается своей очереди. Поток-читатель не вернулся бы из `os.read`, и
    отмена до считающей команды не дошла бы - ровно там, где она нужнее всего.

    Опрос: `PeekNamedPipe` говорит, сколько байт уже лежит в трубе, и читается
    ровно столько - чтение никогда не блокирует цикл. Пока ждём ответа хозяина
    или идёт прогон, опрос частый; в простое - реже, чтобы не жечь процессор.

    Запись блокирует только на заполненной трубе, и в своём потоке: хозяин
    читает всегда, а поток записи ждёт лишь тогда, когда цикл и так ждёт.
    """

    #: Шаг опроса: пока есть работа - от и до; в простое - до `_ПРОСТОЙ`.
    _ЧАСТО = (0.0005, 0.002)
    _ПРОСТОЙ = 0.05

    def __init__(self, вход: int, выход: int, peek, занят=lambda: True) -> None:
        self._вход = вход
        self._выход = выход
        #: `peek()` -> сколько байт ждёт в трубе; None - труба закрыта.
        self._peek = peek
        #: Есть ли работа (прогон, ждущий обмен) - тогда опрос частый.
        self._занят = занят
        self._loop: asyncio.AbstractEventLoop | None = None
        self._писарь = ThreadPoolExecutor(1, thread_name_prefix="safeshell-channel-writer")

    async def start(self) -> None:
        self._loop = asyncio.get_running_loop()

    async def read(self, сколько: int) -> bytes:
        """От одного до `сколько` байт; `b""` - только у закрытого канала."""
        шаг = self._ЧАСТО[0]
        while True:
            есть = self._peek()
            if есть is None:
                return b""
            if есть > 0:
                return os.read(self._вход, min(есть, max(сколько, _ПОРЦИЯ)))
            await asyncio.sleep(шаг)
            предел = self._ЧАСТО[1] if self._занят() else self._ПРОСТОЙ
            шаг = min(шаг * 2, предел)

    async def write(self, данные: bytes) -> None:
        await self._loop.run_in_executor(self._писарь, self._записать, данные)

    def _записать(self, данные: bytes) -> None:
        вид = memoryview(данные)
        while вид:
            записано = os.write(self._выход, вид)
            вид = вид[записано:]


def _peek_windows(fd: int):
    """`PeekNamedPipe` для дескриптора: сколько байт ждёт; None - труба закрыта."""
    import _winapi
    import msvcrt

    handle = msvcrt.get_osfhandle(fd)

    def peek():
        try:
            return _winapi.PeekNamedPipe(handle, 0)[0]
        except (BrokenPipeError, OSError):
            return None

    return peek


def _peek_posix(fd: int):
    """То же на POSIX (`FIONREAD`) - только чтобы прогонять ветку Windows тестами."""
    import fcntl
    import select
    import struct
    import termios

    def peek():
        готово, _, _ = select.select([fd], [], [], 0)
        if not готово:
            return 0
        сколько = struct.unpack("i", fcntl.ioctl(fd, termios.FIONREAD, b"\0\0\0\0"))[0]
        return сколько if сколько > 0 else None     # готово и пусто - конец потока

    return peek


def _канал(вход: int, выход: int, занят=lambda: True):
    """Канал под эту ОС: POSIX - средствами цикла, Windows - опросом."""
    if os.name == "nt":
        return _КаналОпроса(вход, выход, _peek_windows(вход), занят)
    if os.environ.get(CHANNEL_ENV) == "poll":
        return _КаналОпроса(вход, выход, _peek_posix(вход), занят)
    return _КаналЦикла(вход, выход)


def _забрать_стандартные_потоки() -> tuple[int, int]:
    """Канал - на свои копии дескрипторов; stdin/stdout процесса - прочь от него.

    ⚠ Канал идёт по stdin/stdout. Команда, напечатавшая что-нибудь `print`-ом
    (или библиотека, пишущая в fd 1 из C), вклинилась бы в поток единиц, и хост
    снял бы процесс как испорченный; команда, читающая `sys.stdin`, съела бы
    байты канала. Поэтому ДО загрузки команд: канал уходит на копии
    дескрипторов, fd 1 указывает на stderr, fd 0 - на пустое устройство.
    Так делает и система со своими процессами (075, §6).

    На Windows оба дескриптора канала - в двоичный режим: иначе среда
    исполнения C превращала бы `\n` в `\r\n` и портила бы двоичный канал.
    """
    вход = os.dup(0)
    выход = os.dup(1)
    os.dup2(2, 1)
    пусто = os.open(os.devnull, os.O_RDONLY)
    os.dup2(пусто, 0)
    os.close(пусто)
    sys.stdout = sys.stderr
    sys.stdin = open(os.devnull, "r", encoding="utf-8")  # noqa: SIM115 - живёт до конца процесса
    if os.name == "nt":
        import msvcrt

        msvcrt.setmode(вход, os.O_BINARY)
        msvcrt.setmode(выход, os.O_BINARY)
    return вход, выход


def _обязательное(параметры: dict, имя: str):
    """Взять поле, которого не может не быть.

    Отсутствие - поломка канала, а не пустое значение. Отказ должен быть
    один и громкий, а не N тихих отказов на каждую команду.
    """
    if имя not in параметры:
        raise ChannelError(
            f"в сообщении о прогоне нет обязательного поля {имя!r}: "
            "кадр повреждён или отправитель не наш"
        )
    return параметры[имя]


def _пределы(параметры: dict) -> Limits | None:
    """Пределы разбора из сообщения о прогоне. Нет поля - умолчания движка.

    ⚠ Поля - строго имена `Limits` и целые: чужое имя или не число - поломка
    канала (отправитель не наш или другой версии), а не «пусть будет по
    умолчанию»: молча взятое умолчание разошлось бы с `inspect` у вызывающего.
    """
    сырые = параметры.get("limits")
    if сырые is None:
        return None
    if not isinstance(сырые, dict) or any(
        isinstance(v, bool) or not isinstance(v, int) for v in сырые.values()
    ):
        raise ChannelError(f"пределы разбора в сообщении о прогоне негодны: {сырые!r}")
    try:
        return Limits(**сырые)
    except TypeError as err:
        raise ChannelError(f"пределы разбора в сообщении о прогоне негодны: {err}") from None


class RemoteFailure(Exception):
    """Ошибка, пришедшая с той стороны канала (§3.13).

    ⚠ Оригинальный тип исключения НЕ переезжает - типы не переносимы. Главный
    метод получает это объявленное исключение с текстом и родом ошибки, а
    перехват по своему типу здесь не сработает; сказано это прямо, чтобы автор
    не искал причину в своём коде.
    """

    def __init__(
        self, text: str, kind: str = "internal", name: str | None = None
    ) -> None:
        self.text = text
        self.kind = kind
        #: Имя, к которому относится отказ, - в том виде, как его написал
        #: агент. Есть у отказов файловой системы.
        self.name = name
        super().__init__(text)


class HostChannel:
    """Канал главного метода к своим методам на стороне вызывающего.

    ⚠ Вызов идёт ПО ИМЕНИ (§3.4), а не мешком байт. При безымянном обмене
    каждая пара изобретала бы свою диспетчеризацию, и внутри завёлся бы
    переключатель на десять веток у каждого автора. При вызове по имени разбор
    делает движок, а автор просто пишет несколько методов.
    """

    def __init__(
        self,
        transport: "WorkerLoop",
        run: int,
        link: int,
        command: str,
        context: Any = None,
    ):
        self._transport = transport
        self._run = run
        self._link = link
        self._command = command
        self._context = context

    async def call(self, method: str, data: Any = None) -> Any:
        # ⚠ Текущее место берётся В МОМЕНТ ВЫЗОВА, из контекста звена.
        #
        # Хосту оно нужно, чтобы достроить путь агента до абсолютного перед
        # проверкой правил. Зафиксировать место заранее было бы ошибкой:
        # между звеньями его меняет `cd`, и путь достроился бы не от того
        # каталога, откуда агент смотрит.
        место = getattr(self._context, "location", "") if self._context else ""
        return await self._transport.exchange(
            self._run, self._link, self._command, method, data, место
        )


class WorkerLoop:
    def __init__(self, arguments: list[str]) -> None:
        paths, roles = _split_arguments(arguments)
        self.registry = Registry()
        for path in paths:
            self.registry.register_path(path)
        # Роли ищутся по имени в собственном словаре: движок про эти команды
        # знает только то, какую роль они исполняют.
        self.services = Services(
            write=self._role(roles.get("write")),
            read=self._role(roles.get("read")),
            list=self._role(roles.get("list")),
        )

        self.counters = Counters()
        self._pending: dict[int, asyncio.Future] = {}
        self._pending_by_run: dict[int, set[int]] = {}
        self._next_exchange = 0
        self._writer_lock = asyncio.Lock()
        #: Канал к хосту. Задаёт `main` (свои копии дескрипторов); без него -
        #: стандартные 0 и 1, как прежде, для запуска рабочего цикла вручную.
        self._канал = None
        self._cancels: dict[int, CancelFlag] = {}
        self._run_tasks: dict[int, asyncio.Task] = {}
        # Отсрочка между обрывом обменов и жёсткой отменой задачи прогона.
        # Нужна, чтобы команда, которая на отмену РЕАГИРУЕТ, успела
        # свернуться сама: иначе средняя ступень стала бы единственной и
        # кооперативный флаг потерял бы смысл.
        self.hard_cancel_delay = 0.1

    def _role(self, name: str | None):
        """Найти команду, исполняющую роль.

        Движок знает три роли и не знает имён: соответствие приходит снаружи,
        а здесь только поиск в собственном словаре.
        """
        if not name or not self.registry.has(name):
            return None
        return self.registry.lookup(name, {name})

    # -- транспорт ---------------------------------------------------------

    async def _send(self, message: dict) -> None:
        """Отправить единицу канала. Байты внутри записи не кодируются."""
        async with self._writer_lock:
            await self._канал.write(encode(message))

    async def exchange(
        self,
        run: int,
        link: int,
        command: str,
        method: str,
        data: Any,
        location: str = "",
    ) -> Any:
        self._next_exchange += 1
        exchange_id = self._next_exchange
        future: asyncio.Future = asyncio.get_running_loop().create_future()
        self._pending[exchange_id] = future
        self._pending_by_run.setdefault(run, set()).add(exchange_id)
        try:
            # ⚠ Переносимость проверяет СЕРИАЛИЗАТОР: что он умеет уложить, то
            # и переедет. Отдельная проверка дублировала бы его правила и
            # разошлась бы с ними при первом же новом типе.
            #
            # Укладываем ВПУСТУЮ, только ради проверки: сам кадр уложит всё
            # сообщение целиком, и класть сюда уже уложенное значило бы
            # уложить дважды.
            serial.dump(data)
        except SerialError as err:
            del self._pending[exchange_id]
            self._pending_by_run.get(run, set()).discard(exchange_id)
            raise RemoteFailure(str(err), "invalid argument")
        await self._send(
            {
                "t": Kind.CALL,
                "id": exchange_id,
                "run": run,
                "link": link,
                "command": command,
                "method": method,
                "data": data,
                # Откуда агент смотрит - хост достроит от этого путь.
                "location": location,
            }
        )
        try:
            reply = await future
        finally:
            self._pending.pop(exchange_id, None)
            self._pending_by_run.get(run, set()).discard(exchange_id)
        if not reply.get("ok"):
            raise RemoteFailure(
                reply.get("text", "the operation did not succeed"),
                reply.get("kind", "internal"),
                reply.get("name"),
            )
        # Ответ приходит целиком: байты внутри него уложил сериализатор.
        return reply.get("value")

    # -- цикл --------------------------------------------------------------

    async def serve(self, вход: int = 0, выход: int = 1) -> None:
        self._канал = _канал(вход, выход, self._занят)
        await self._канал.start()

        await self._send({"t": Kind.READY, "commands": self.registry.names()})

        # ⚠ Поломка канала (порча, чужая версия, обрыв) здесь НЕ ловится:
        # процесс падает, хост видит конец потока и снимает его, пул поднимает
        # новый. Читать дальше испорченный поток нечем - границу следующей
        # единицы не найти.
        источник = ByteSource(self._канал.read)
        while True:
            message = await read_unit(источник)
            if message is None:
                return
            await self._dispatch(message)

    async def _dispatch(self, message: dict) -> None:
        kind = message.get("t")
        if kind == Kind.REPLY:
            future = self._pending.get(message["id"])
            if future is not None and not future.done():
                future.set_result(message)
            return
        if kind == Kind.CANCEL:
            run_id = message.get("run")
            flag = self._cancels.get(run_id)
            if flag is not None:
                flag.set()
            # ⚠ Одного флага мало (§7.6 + §3.12). Флаг кооперативный, и
            # проверять его - обязанность команды; но команда, ждущая ответа по
            # каналу, находится в await и проверить ничего не может. Поэтому
            # отмена обязана оборвать висящие обмены и дойти до той стороны,
            # иначе она не работает ровно там, где нужнее всего.
            for exchange_id in list(self._pending_by_run.get(run_id, set())):
                future = self._pending.get(exchange_id)
                if future is not None and not future.done():
                    future.set_exception(Cancelled())
                await self._send(
                    {"t": Kind.CANCEL_EXCHANGE, "id": exchange_id, "run": run_id}
                )
            self._pending_by_run.pop(run_id, None)
            # Ступень вторая (§7.6): отмена самой задачи прогона.
            #
            # ⚠ Порядок обязателен. Обмены рвутся ПЕРВЫМИ и задачи той стороны
            # отменяются тоже первыми: отмени сначала задачу прогона - главный
            # метод свернётся, а на той стороне останется висеть задача, про
            # которую все забыли.
            #
            # Дыра, которую эта ступень закрывает: команда, которая флаг не
            # проверяет И на канале не висит - считает в длинном цикле, - не
            # остановится ничем, кроме снятия процесса, а снятие обесценивает
            # пул.
            asyncio.create_task(self._hard_cancel(run_id))
            return
        if kind == Kind.RUN:
            task = asyncio.create_task(self._handle_run(message))
            self._run_tasks[message["id"]] = task
            return

    def _занят(self) -> bool:
        """Есть ли работа: идёт прогон или ждёт ответа обмен."""
        return bool(self._run_tasks or self._pending)

    async def _hard_cancel(self, run_id: int) -> None:
        await asyncio.sleep(self.hard_cancel_delay)
        task = self._run_tasks.get(run_id)
        if task is not None and not task.done():
            task.cancel()

    async def _handle_run(self, message: dict) -> None:
        run_id = message["id"]
        flag = CancelFlag()
        self._cancels[run_id] = flag
        executor = _ChannelExecutor(
            self, run_id, self.registry, self.services, self.counters
        )
        parameters = RunParameters(
            # ⚠ Поле обязательно, и умолчания у него быть не должно.
            #
            # С `get("allowed", [])` порча кадра превращалась в пустое
            # множество, и каждая команда получала отдельный отказ «не
            # разрешена». В журнале это выглядит как «модель не видит перечня
            # разрешённого» - то есть протокольный сбой подделывался под
            # наблюдение, ради которого журнал и заведён.
            allowed_commands=frozenset(_обязательное(message["params"], "allowed")),
            extra=None,
            variables=dict(message["params"].get("variables", {})),
            location=message["params"].get("location", ""),
            output_enabled=message["params"].get("output_enabled", False),
        )
        try:
            # Пределы разбора - хоста, те же, что у его `inspect`. Сборка
            # ВНУТРИ блока ответа: негодные пределы дают отказ прогона, а не
            # молча упавшую задачу, ответа от которой хост ждал бы вечно.
            parameters.limits = _пределы(message["params"])
            # Стиль путей хоста (Windows / POSIX) - для `ctx.resolve`.
            windows = message["params"].get("windows")
            parameters.windows = None if windows is None else bool(windows)
        except ChannelError as err:
            self._cancels.pop(run_id, None)
            self._run_tasks.pop(run_id, None)
            await self._send({"t": Kind.RESULT, "id": run_id, "ok": False,
                              "error": {"id": "internal", "text": str(err)}})
            return
        try:
            result = await executor.run(message["text"], parameters, flag)
            payload = {
                "t": Kind.RESULT,
                "id": run_id,
                "ok": result.ok,
                "code": result.code,
                "executed": list(result.executed),
                "hint": result.hint,
                # Диагностика - байты, и они кладутся в запись как есть:
                # сериализатору набор байтов такой же тип, как число.
                "diagnostic": result.diagnostic,
                "error": result.error,
                # ⚠ Подробности падений едут ВЫЗЫВАЮЩЕМУ, а не агенту.
                # Без них отладка через процессы слепая: я потратил на это
                # ползахода, подставляя перехватчики руками.
                "failures": result.failures,
                "counters": self.counters.drain(),
            }
            # ⚠ Выход - обычное поле записи.
            #
            # Прежде байты в записи не помещались (JSON текстовый), и их
            # кодировали base64: плюс треть объёма и время на перекодирование
            # в обе стороны. Теперь запись укладывает сериализатор, для
            # которого набор байтов - такой же тип, как число.
            payload["value"] = result.value
            if result.state is not None:
                payload["state"] = {
                    "variables": result.state.variables,
                    "location": result.state.location,
                }
            await self._send(payload)
        except Cancelled:
            await self._send({"t": Kind.RESULT, "id": run_id, "ok": False,
                              "error": {"id": "cancelled", "text": "cancelled"}})
        except asyncio.CancelledError:
            # Задача прогона снята средней ступенью. Ответ уйти обязан - иначе
            # вызывающий будет ждать вечно результата, которого не будет.
            await asyncio.shield(
                self._send(
                    {
                        "t": Kind.RESULT,
                        "id": run_id,
                        "ok": False,
                        "error": {"id": "cancelled", "text": "cancelled"},
                        "counters": self.counters.drain(),
                    }
                )
            )
        finally:
            self._cancels.pop(run_id, None)
            self._run_tasks.pop(run_id, None)


class _ChannelExecutor(Executor):
    """Исполнитель, дающий командам канал и зовущий завершение обеих сторон."""

    def __init__(self, loop: WorkerLoop, run_id: int, registry, services,
                 counters=None):
        super().__init__(registry, services, counters)
        self._loop = loop
        self._run_id = run_id
        self._link_counter = 0

    def next_link(self) -> int:
        self._link_counter += 1
        return self._link_counter

    def make_context(self, value, state, command: str):
        context = super().make_context(value, state, command)
        context.channel = HostChannel(
            self._loop, self._run_id, self.next_link(), command, context
        )
        return context

    async def _invoke(self, item, context):
        link = context.channel._link if context.channel is not None else self.next_link()
        try:
            return await super()._invoke(item, context)
        finally:
            # §3.8: движок зовёт завершение обеих сторон - и при нормальном
            # конце, и при отмене. Свою он уже позвал внутри _call; чужую
            # просит позвать хостовую часть, потому что дотянуться до чужого
            # состояния одна точка не может.
            #
            # ⚠ Отправка ПРИКРЫТА от отмены. Отправка в канал не мгновенна:
            # труба может быть заполнена, та сторона занята. Без прикрытия
            # повторная отмена или отменивший, который не стал ждать, обрывают
            # await прямо здесь - и сообщение не уходит. Тогда чужое завершение
            # не вызовется, открытое останется открытым, и всё это молча,
            # ровно в том случае, ради которого завершение и заведено.
            await asyncio.shield(
                self._loop._send(
                    {
                        "t": Kind.TEARDOWN,
                        "run": self._run_id,
                        "link": link,
                        "command": item.command.name,
                        "reason": (
                            TeardownReason.CANCELLED.value
                            if self.cancel.is_set
                            else TeardownReason.FINISHED.value
                        ),
                    }
                )
            )


def _split_arguments(arguments: list[str]) -> tuple[list[str], dict[str, str]]:
    """Пути к файлам команд и соответствие ролей именам."""
    if "--role" not in arguments:
        return list(arguments), {}
    edge = arguments.index("--role")
    roles = {}
    for item in arguments[edge + 1 :]:
        role, _, name = item.partition("=")
        roles[role] = name
    return arguments[:edge], roles


def main(argv: list[str]) -> None:
    # ⚠ ДО загрузки команд: команда может печатать уже при импорте.
    вход, выход = _забрать_стандартные_потоки()
    loop = WorkerLoop(argv)
    asyncio.run(loop.serve(вход, выход))


if __name__ == "__main__":
    main(sys.argv[1:])
