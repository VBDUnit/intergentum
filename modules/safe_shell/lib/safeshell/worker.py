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
import sys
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
        self._out = None
        self._in = None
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
            self._out.write(encode(message))
            await self._out.drain()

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

    async def serve(self) -> None:
        loop = asyncio.get_running_loop()
        reader = asyncio.StreamReader()
        await loop.connect_read_pipe(
            lambda: asyncio.StreamReaderProtocol(reader), sys.stdin.buffer
        )
        transport, protocol = await loop.connect_write_pipe(
            asyncio.streams.FlowControlMixin, sys.stdout.buffer
        )
        self._in = reader
        self._out = asyncio.StreamWriter(transport, protocol, None, loop)

        await self._send({"t": Kind.READY, "commands": self.registry.names()})

        # ⚠ Поломка канала (порча, чужая версия, обрыв) здесь НЕ ловится:
        # процесс падает, хост видит конец потока и снимает его, пул поднимает
        # новый. Читать дальше испорченный поток нечем - границу следующей
        # единицы не найти.
        источник = ByteSource(self._in.read)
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
        )
        try:
            # Пределы разбора - хоста, те же, что у его `inspect`. Сборка
            # ВНУТРИ блока ответа: негодные пределы дают отказ прогона, а не
            # молча упавшую задачу, ответа от которой хост ждал бы вечно.
            parameters.limits = _пределы(message["params"])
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
    loop = WorkerLoop(argv)
    asyncio.run(loop.serve())


if __name__ == "__main__":
    main(sys.argv[1:])
