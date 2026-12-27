# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Хостовая часть (ТЗ §1.2, §3.3, §3.8, §3.12, ЧАСТЬ 5).

Здесь живёт публичный вызов и вторая половина каждой команды.

⚠ Вызов асинхронный, синхронной обёртки нет (§5). Команда обращается по каналу
ПОСРЕДИ прогона; будь вызов блокирующим, вызывающему пришлось бы обслуживать
канал изнутри собственного ожидания - реентрантно, из середины своего же
вызова. Асинхронность делает это явным и штатным: обработчик канала становится
обычной задачей цикла событий, а не гостем в чужом стеке.
"""

from __future__ import annotations

import asyncio
import contextvars
import inspect
from dataclasses import asdict, dataclass, field
from typing import Any

from .channel import (
    ChannelCorruptError,
    ChannelVersionError,
    DEFAULT_MAX_BLOCK,
    Kind,
    encode,
)
from .serial import SerialError
from .guarded import GuardSetupError, Guarded, build_rules, link_settings
from .paths import Style
from .declaration import Declaration, TeardownReason
from .host_door import get_host
from .launcher import KillFailed, start_worker
from .lexer import Limits
from .registry import Registry

# ⚠ `asyncio` здесь — ТОЛЬКО ради `asyncio.CancelledError`: отмену надо
# узнавать и пропускать дальше. Процессы, время, ожидание с пределом, фон и
# замки идут через дверь хоста (`host_door`), и тест-сторож это проверяет.

# Признак того, что мы находимся внутри обработчика канала. Нужен, чтобы
# поймать вложенный вызов движка (§1.4).
_inside_handler: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "safeshell_inside_channel_handler", default=False
)


@dataclass(frozen=True)
class SystemContext:
    """Trusted, host-local view of a command invocation. Never sent to the worker."""

    module: Any
    files: Any
    wait_for: Any
    command: str
    run: int
    link: int
    output: Any = None


class _ВКонтексте:
    """Дождаться корутины В ЗАДАННОМ КОНТЕКСТЕ - без новой задачи.

    `await _ВКонтексте(coro, контекст)` исполняет `coro` в ТЕКУЩЕЙ задаче, но
    каждый её шаг - внутри `контекст.run(...)`. Ровно так шагает свою корутину
    сама задача `asyncio` (`Task.__step`); здесь то же, только задача прежняя.

    ⚠ ЗАЧЕМ НЕ НОВАЯ ЗАДАЧА. В 0.7.1 действия уровня процесса и завершения
    шли `контекст.run(door.start_background, …)` и ожиданием её. Это поменяло
    три вещи, которых контракт не обещал (письмо сессии модулей, 13.11):

        дверь вправе не дать задачу   система не даёт модулю задач, пока он
                                      выгружается, - и `close()` не снимал
                                      процесс вовсе: `kill` не исполнялся
        отмена                        отменялось ожидание, а задача жила дальше
                                      без хозяина
        порядок                       действие кончалось до возврата, только
                                      если задача вообще стартовала

    Здесь задачи нет: отказывать нечему, отмена доходит до самой корутины,
    порядок - как у обычного `await`. От двери не нужно ничего: шаги и то, что
    корутина отдаёт циклу (будущие, «уступить»), проходят насквозь, без знания
    о том, чей это цикл.

    ⚠ Контекст КОПИРУЕТСЯ на каждое исполнение - как копировала бы новая
    задача. Иначе две вложенные или одновременные корутины вошли бы в один и
    тот же `Context` (`RuntimeError: cannot enter context`), а переменные,
    выставленные одной, утекли бы в другую.
    """

    __slots__ = ("_coro", "_контекст")

    def __init__(self, coro, контекст: contextvars.Context) -> None:
        self._coro = coro
        self._контекст = контекст.copy()

    def __await__(self):
        шаги = self._coro.__await__()
        контекст = self._контекст
        шаг, довод = шаги.send, None
        while True:
            try:
                ожидаемое = контекст.run(шаг, довод)
            except StopIteration as конец:
                return конец.value
            try:
                довод = yield ожидаемое
                шаг = шаги.send
            except GeneratorExit:
                контекст.run(шаги.close)
                raise
            except BaseException as беда:  # noqa: BLE001 - отмена в том числе
                # Брошенное в ожидание (отмена задачи) - внутрь корутины, в
                # том же контексте: её `finally` и `except` отработают в нём.
                шаг, довод = шаги.throw, беда


class _ЗакрытыйДоступ:
    """Доступ, отказывающий во всём: для обмена, чьих правил хост не знает.

    ⚠ Отказ, а не «нет такого»: обмен без известного прогона - поломка
    обвязки, а не вопрос агента о файле, и выдавать по нему ничего нельзя.
    Текст - как у ОС, без путей.
    """

    def __getattr__(self, имя: str) -> Any:
        if имя.startswith("__"):
            raise AttributeError(имя)

        def отказ(*_: Any, **__: Any) -> Any:
            raise PermissionError(13, "Permission denied")

        return отказ


class ReentrantCall(Exception):
    """Попытка позвать движок из обработчика канала (§1.4).

    ⚠ Обработчик зовётся, пока один процесс занят и ждёт ответа. Позвав движок,
    он попросит второй процесс, тот третий - и при полном пуле получится
    взаимная блокировка: все заняты, все ждут ответа, отвечать некому.
    Ограничение глубины числом её не убирает, а лишь отодвигает.

    Кому нужна вложенность - пусть выполнит задачу после того, как текущий
    прогон кончился.
    """


class WorkerDied(Exception):
    """Рабочий процесс умер посреди прогона."""


@dataclass
class RunOutcome:
    ok: bool
    code: int | None = None
    value: Any = None
    hint: str | None = None
    diagnostic: bytes = b""
    #: Подробности падений команд - для вызывающего, не для агента.
    failures: list = field(default_factory=list)
    error: dict | None = None
    variables: dict[str, str] = field(default_factory=dict)
    location: str = ""
    counters: dict = field(default_factory=dict)
    executed: tuple[str, ...] = ()


class _Ящик:
    """Одно ожидаемое значение: кладётся один раз, ждать можно сколько угодно.

    ⚠ Вместо future - условие двери. Причина в контракте `wait_for`: на
    пределе он ОТМЕНЯЕТ ожидаемое. Отдай ему future результата - и по сроку
    отменился бы сам результат, а не ожидание; прежде это прикрывал
    `asyncio.shield`, которого у двери нет. Здесь на пределе отменяется
    только `взять()`, а сам ящик остаётся и дождётся ответа на отмену.
    """

    def __init__(self, door) -> None:
        self._условие = door.make_condition()
        self.готово = False
        self._значение: Any = None
        self._беда: BaseException | None = None

    async def положить(self, значение: Any = None, беда: BaseException | None = None) -> None:
        async with self._условие:
            if self.готово:
                return
            self.готово = True
            self._значение = значение
            self._беда = беда
            self._условие.notify_all()

    async def взять(self) -> Any:
        async with self._условие:
            while not self.готово:
                await self._условие.wait()
        if self._беда is not None:
            raise self._беда
        return self._значение


class _Connection:
    """Один рабочий процесс и его обслуживание."""

    def __init__(self, worker, host: "Host", generation: int) -> None:
        self.worker = worker
        self.host = host
        self.door = host.door
        self.generation = generation
        self.busy = False
        self.commands: list[str] = []
        self._runs: dict[int, _Ящик] = {}
        #: Контекст каждого прогона - снятый в `Host.run`, в задаче вызывающего.
        #: Всё, что хозяин делает ОТ ИМЕНИ прогона (обращения команд, их
        #: завершение), идёт в нём. Живёт, пока прогон идёт ИЛИ у него остались
        #: экземпляры стороны хозяина, которым ещё предстоит завершение.
        self._контексты: dict[int, contextvars.Context] = {}
        self._instances: dict[tuple[int, int], Any] = {}
        self._teardown_contexts: dict[tuple[int, int], SystemContext] = {}
        #: Обмены, чьи методы той стороны сейчас идут: номер -> хендл фона,
        #: и по прогону - какие номера его.
        self._calls: dict[int, Any] = {}
        self._calls_by_run: dict[int, set[int]] = {}
        self._writer_lock = self.door.make_lock()
        self._pump = None
        self._ready = _Ящик(self.door)
        #: Насос отработал смерть процесса (завершения позваны) - для `close()`.
        self._насос_кончился = _Ящик(self.door)
        self.dead = False
        #: Снят хозяином. В строй не возвращается, даже если насос чтения
        #: ещё не заметил конца потока.
        self.retired = False
        #: Почему умер - для текста отказа вызывающему.
        self.death_reason = ""

    @property
    def usable(self) -> bool:
        """Можно ли дать это соединение следующему прогону.

        ⚠ Три признака, и все нужны. `dead` ставит насос чтения, когда увидел
        конец потока, - но он может не успеть: процесс уже снят, а насос ещё
        ждёт порции. Тогда соединение выглядело живым, прогон уходил в снятый
        процесс и падал `ConnectionResetError` (так и падал
        `test_оболочка_жива_после_снятия`). `retired` ставится в момент
        снятия, `alive` спрашивает дверь.
        """
        return not self.dead and not self.retired and self.worker.alive

    async def start(self) -> None:
        # ⚠ Чтение канала - задача УРОВНЯ ПРОЦЕССА: она живёт, пока жив процесс,
        # и обслуживает все прогоны на нём. Рождается в контексте хоста, а не
        # прогона, который случился поднять процесс: иначе она навсегда держала
        # бы контекст первого агента - и всё, что запускалось из неё, шло бы от
        # его имени (письмо сессии модулей, 13.11).
        #
        # Это ЕДИНСТВЕННАЯ задача уровня процесса, и она задача по природе: живёт
        # дольше любого вызова. Остальное (подъём, снятие, поток ошибок) - ожидание
        # в контексте хоста, без новой задачи (`_ВКонтексте`).
        чтение = self._read_loop()
        try:
            self._pump = self.host.в_контексте_хоста(
                self.door.start_background, чтение, "safeshell: чтение канала"
            )
        except Exception as err:  # noqa: BLE001 - дверь вправе не дать задачу
            # ⚠ Дверь не дала задачу (система выгружает модуль). Корутина не
            # начата - закрываем её сами, иначе «never awaited». Процесс уже
            # поднят - снимаем: читать его некому, и сиротой он остаться не должен.
            чтение.close()
            await self.retire()
            raise WorkerDied(
                "рабочий процесс не поднялся: дверь не дала задачу чтения канала: "
                f"{type(err).__name__}: {err}"
            ) from err
        try:
            await self.door.wait_for(self._ready.взять(), self.host.startup_timeout)
        except TimeoutError:
            details = await self.host.исполнить_от_хоста(
                self.worker.failure_text(wait=self.host.stderr_wait)
            )
            await self.retire()
            raise WorkerDied(
                "рабочий процесс не поднялся"
                + (f":\n{details.strip()}" if details.strip() else "")
            ) from None

    async def send(self, message: dict) -> None:
        """Отправить единицу канала.

        ⚠ В снятый или умерший процесс не пишем вовсе: запись в закрытую трубу
        дала бы `ConnectionResetError`, то есть сбой канала вместо честного
        «процесс умер».
        """
        if self.dead or self.retired:
            raise WorkerDied(self._died_text())
        данные = encode(message, self.host.max_block)
        async with self._writer_lock:
            try:
                await self.worker.send(данные)
            except ConnectionError:
                raise WorkerDied(self._died_text()) from None

    def _died_text(self) -> str:
        return "the worker process died" + (
            f": {self.death_reason}" if self.death_reason else ""
        )

    async def retire(self) -> None:
        """Снять процесс и больше не давать его прогонам.

        ⚠ Отказ снять НЕ глотается: докладывается хозяину (`Host.faults`).
        """
        self.retired = True
        try:
            # Снятие - действие уровня процесса: от имени хоста, а не того
            # прогона, кто случился его снять. Ожиданием, не новой задачей:
            # при выгрузке модуля дверь задач не даёт, а снять процесс надо.
            await self.host.исполнить_от_хоста(self.worker.kill(wait=self.host.kill_wait))
        except KillFailed as err:
            self.host.note_fault("kill", str(err))
        except asyncio.CancelledError:
            # ⚠ Вызывающего отменили посреди снятия (у выгрузки истёк срок, агента
            # сняли). Прерванное снятие могло не дойти до конца - а хозяина у
            # процесса больше не будет: соединение уже `retired`, в пул не
            # вернётся. Поэтому снимаем ещё раз, ограниченно, и только потом
            # отдаём отмену. Снятие уже умершего - не ошибка (контракт `kill`).
            try:
                await self.host.исполнить_от_хоста(
                    self.worker.kill(wait=self.host.kill_wait)
                )
            except KillFailed as err:
                self.host.note_fault("kill", str(err))
            except asyncio.CancelledError:
                self.host.note_fault(
                    "kill", "снятие прервано повторной отменой; процесс мог остаться"
                )
            raise

    def expect(self, run_id: int, контекст: contextvars.Context | None = None) -> _Ящик:
        """Завести ожидание ответа на прогон.

        ⚠ Своя точка вместо того, чтобы Host лез в `_runs` напрямую. Поле
        называлось закрытым, но закрытым не было: снаружи его и заводили, и
        убирали, а значит устройство соединения нельзя было изменить, не
        сломав вызывающего молча.
        """
        ящик = _Ящик(self.door)
        self._runs[run_id] = ящик
        self._контексты[run_id] = контекст if контекст is not None else contextvars.Context()
        return ящик

    def forget(self, run_id: int) -> None:
        """Прогон кончился: новых обращений от него не обслуживать.

        Контекст остаётся, пока у прогона есть экземпляры, ждущие завершения:
        завершение (в том числе при смерти процесса) идёт от ЕГО имени.
        """
        self._runs.pop(run_id, None)
        self._снять_контекст_если_не_нужен(run_id)

    def _снять_контекст_если_не_нужен(self, run_id: int) -> None:
        if run_id in self._runs:
            return
        if any(прогон == run_id for прогон, _ in self._instances):
            return
        self._контексты.pop(run_id, None)

    async def _read_loop(self) -> None:
        try:
            while True:
                message = await self.worker.receive(self.host.max_block)
                if message is None:
                    break
                await self._dispatch(message)
        except ChannelVersionError as err:
            # Расхождение сторон, а не порча: разные поставки либы.
            self.death_reason = f"channel version mismatch: {err}"
        except ChannelCorruptError as err:
            self.death_reason = f"channel corrupted: {err}"
        except asyncio.CancelledError:
            raise
        except Exception as err:  # noqa: BLE001
            # Чтение упало не по протоколу (дверь, труба). Поток всё равно
            # непригоден - причина уходит в текст.
            self.death_reason = f"channel reader failed: {type(err).__name__}: {err}"
        finally:
            try:
                await self._on_death()
            finally:
                await self._насос_кончился.положить(True)

    async def дождаться_насоса(self, срок: float) -> None:
        """Дождаться, пока насос чтения отработает смерть процесса.

        ⚠ Ждём ЯЩИК, а не хендл задачи: у хендла двери есть только `cancel()` и
        `await`, и `wait_for` по сроку отменил бы сам насос посреди завершений.
        А отменённый кем-то насос поднял бы в нас `CancelledError`, неотличимую
        от отмены нас самих.
        """
        if self._pump is None or self.worker.alive:
            # Насоса нет - нечего ждать. Процесс жив (снять не удалось, сбой
            # `kill` уже записан) - насос не кончится, и ждать его - пустой срок.
            return
        try:
            await self.door.wait_for(self._насос_кончился.взять(), срок)
        except TimeoutError:
            self.host.note_fault(
                "pump", f"обслуживание снятого процесса не кончилось за {срок} с"
            )

    async def _dispatch(self, message: dict) -> None:
        kind = message.get("t")
        if kind == Kind.READY:
            self.commands = message.get("commands", [])
            await self._ready.положить(True)
            return
        if kind == Kind.RESULT:
            ящик = self._runs.pop(message["id"], None)
            if ящик is not None:
                await ящик.положить(message)
            return
        if kind == Kind.CALL:
            номер, прогон = message["id"], message["run"]
            контекст = self._контексты.get(прогон)
            if прогон not in self._runs or контекст is None:
                # ⚠ Прогон не идёт (кончился, отменён, чужой номер) - обращение
                # НЕ обслуживается вовсе: обслужить его не от чьего имени, а
                # от чужого - нельзя. Отказ - как у закрытого доступа.
                await self._отказать_в_обмене(номер)
                return
            # ⚠ Номер учитывается ДО запуска, хендл - после. Уборка живёт
            # внутри самой корутины (у хендла двери нет обратных вызовов), и
            # если дверь исполнит её сразу, запись о номере должна уже быть,
            # иначе уборка не найдёт, что убирать, и хендл повиснет навсегда.
            self._calls_by_run.setdefault(прогон, set()).add(номер)
            self._calls[номер] = None
            # ⚠ В КОНТЕКСТЕ ПРОГОНА, а не чтения канала. Дверь копирует в
            # фоновую задачу контекст того, кто её запустил; запусти её отсюда
            # как есть - и обращение шло бы от имени того, в чьём контексте
            # рождено чтение канала (до 0.7.1 - первого прогона процесса).
            #
            # Обмен - задача по природе: насос не ждёт его, а читает дальше
            # (ответы, отмены, другие обмены).
            обработчик = self._handle_call(message)
            try:
                хендл = контекст.run(
                    self.door.start_background, обработчик, f"safeshell: обмен {номер}",
                )
            except Exception as err:  # noqa: BLE001 - дверь вправе не дать задачу
                # ⚠ Дверь не дала задачу. Прежде исключение улетало из насоса,
                # и канал умирал для ВСЕХ прогонов процесса. Теперь отказ -
                # только этому обмену: команда получает обычную ошибку операции,
                # метод стороны хозяина не вызывается, хозяин узнаёт из `faults`.
                обработчик.close()
                self._calls.pop(номер, None)
                self._calls_by_run.get(прогон, set()).discard(номер)
                self.host.note_fault(
                    "background",
                    f"дверь не дала задачу обмену: {type(err).__name__}: {err}",
                )
                await self._отказать_в_обмене(
                    номер, "host is shutting down", kind="internal"
                )
                return
            if номер in self._calls:
                self._calls[номер] = хендл
            return
        if kind == Kind.CANCEL_EXCHANGE:
            # §3.12: отмена переносится явно. Задача той стороны отменяется
            # здесь, дальше - обычная отмена, и блок завершения отрабатывает.
            хендл = self._calls.pop(message["id"], None)
            if хендл is not None:
                хендл.cancel()
            return
        if kind == Kind.TEARDOWN:
            # Завершение - от имени ПРОГОНА, чья команда завершается. Ждём его
            # здесь же: результат прогона идёт по каналу после завершений, и
            # вызывающий получит ответ, когда открытое уже закрыто.
            run = message["run"]
            await self._от_имени_прогона(
                run,
                self._teardown(
                    run, message["link"], message["command"],
                    TeardownReason(message["reason"]),
                ),
            )
            self._снять_контекст_если_не_нужен(run)
            return

    # -- обмены ------------------------------------------------------------

    def _instance_for(self, run: int, link: int, command: str) -> tuple[Any, Declaration]:
        """§3.7: один экземпляр на сторону на ВСЁ ВРЕМЯ вызова команды.

        Не заново на каждый обмен: тогда открытый файл держать негде, и
        запрос-ответ не работает вовсе. И не один на весь прогон: одна команда
        может встретиться в строке дважды, и это два разных состояния.

        ⚠ Экземпляр здесь СВОЙ, отдельный от того, что живёт в рабочем
        процессе (§3.6). Общего `self` между ними нет - и не может быть.
        """
        declaration = self.host.registry.lookup_any(command)
        key = (run, link)
        instance = self._instances.get(key)
        if instance is None:
            instance = declaration.cls()
            self._instances[key] = instance
        return instance, declaration

    async def _handle_call(self, message: dict) -> None:
        reply = {"t": Kind.REPLY, "id": message["id"], "ok": True, "value": None}
        try:
            instance, declaration = self._instance_for(
                message["run"], message["link"], message["command"]
            )
            method = declaration.host_methods.get(message["method"])
            if method is None:
                # §3.4: названного метода нет - это ошибка в самой команде, и
                # она должна быть громкой, а не тихо превращаться в неудачу
                # операции.
                raise LookupError(
                    f"command {message['command']!r} has no host method "
                    f"{message['method']!r}"
                )
            token = _inside_handler.set(True)
            try:
                access = self.host.guarded(message.get("location") or "", run=message["run"])
                system_call = getattr(method, "needs_system_context", False)
                system_teardown = getattr(declaration.teardown_host, "needs_system_context", False)
                if system_call or system_teardown:
                    if self.host.module_context is None:
                        raise OSError("This command needs a system host.")
                    run = message["run"]
                    output, names = self.host._outputs.get(run, (None, ()))
                    system = SystemContext(self.host.module_context, access, self.host.door.wait_for,
                                           declaration.name, run, message["link"],
                                           output if declaration.name in names else None)
                    if system_teardown:
                        self._teardown_contexts[(system.run, system.link)] = system
                    if system_call:
                        access = system
                value = await getattr(instance, method.__name__)(access, message.get("data"))
            finally:
                _inside_handler.reset(token)
            # ⚠ Ответ кладётся ЦЕЛИКОМ, как есть.
            #
            # Байты внутри него законны на любой глубине - их укладывает
            # сериализатор, для которого набор байтов обычный тип. Прежде
            # приходилось вынимать их в отдельную часть кадра, оставляя
            # отметку и длину, а на той стороне возвращать на место: скрытая
            # договорённость между двумя половинами кода, которая молча
            # разошлась бы.
            reply["value"] = value
        except SerialError as err:
            reply.update(ok=False, text=str(err), kind="invalid argument")
        except LookupError as err:
            reply.update(ok=False, text=str(err), kind="internal")
        except asyncio.CancelledError:
            reply.update(ok=False, text="cancelled", kind="cancelled")
            raise
        except OSError as err:
            # ⚠ Отказ файловой системы - РОД, а не безликий сбой.
            #
            # Прежде он уходил как «internal», и команда отвечала агенту кодом
            # 125 и советом «проверьте аргументы» - то есть запрет выглядел
            # поломкой, а совет вёл не туда. Настоящая утилита скажет
            # `cat: f: Permission denied`, код 1.
            #
            # Имя - в том виде, как его написал агент: обёртка доступа
            # подменяет им всё, что пришло от ОС.
            reply.update(
                ok=False,
                text=err.strerror or str(err),
                kind=_род_отказа(err),
                name=err.filename,
            )
        except Exception as err:  # noqa: BLE001
            # §1.4: обработчик упал - команда получает ОБЫЧНУЮ ошибку операции,
            # а не сбой прогона. Так же, как получила бы "файла нет": это
            # обычное дело, и команда вправе её обработать. Не обработала -
            # станет сбоем обычным путём.
            reply.update(ok=False, text=str(err), kind="internal")
        finally:
            if not self.dead:
                # ⚠ Ответ обязан уйти ЛЮБОЙ ЦЕНОЙ.
                #
                # Прежде переносимость проверялась при сборке ответа, и живой
                # объект ловился заранее. Теперь он валит укладку кадра - и
                # если промолчать, процесс будет ждать ответа вечно.
                #
                # Поэтому: не уложился - шлём вместо него отказ, и обмен
                # честно завершается неудачей.
                try:
                    await self.send(reply)
                except SerialError as err:
                    await self._send_refusal(reply["id"], str(err))
                except Exception:  # noqa: BLE001
                    pass
            # Уборка - здесь, в самой корутине: у хендла фона двери обратных
            # вызовов нет.
            self._calls.pop(message["id"], None)
            self._calls_by_run.get(message["run"], set()).discard(message["id"])

    async def _от_имени_прогона(self, run: int, coro):
        """Исполнить и дождаться - в контексте прогона, БЕЗ новой задачи.

        Контекста нет (прогон давно кончился) - в ПУСТОМ контексте: честный
        отказ того, что требует «кто действует», лучше действия от чужого
        имени.
        """
        контекст = self._контексты.get(run) or contextvars.Context()
        return await _ВКонтексте(coro, контекст)

    async def _отказать_в_обмене(
        self, exchange_id: int, text: str = "Permission denied", kind: str = "denied"
    ) -> None:
        """Ответ-отказ на обмен, который обслуживать нельзя."""
        try:
            await self.send({
                "t": Kind.REPLY, "id": exchange_id, "ok": False, "value": None,
                "text": text, "kind": kind,
            })
        except Exception:  # noqa: BLE001 - процесс мог уже умереть
            pass

    async def _send_refusal(self, exchange_id: int, text: str) -> None:
        """Отказ вместо ответа, который не удалось уложить."""
        try:
            await self.send(
                {
                    "t": Kind.REPLY,
                    "id": exchange_id,
                    "ok": False,
                    "value": None,
                    "text": text,
                    "kind": "invalid argument",
                }
            )
        except Exception:  # noqa: BLE001
            pass

    async def _teardown(
        self, run: int, link: int, command: str, reason: TeardownReason
    ) -> None:
        instance = self._instances.pop((run, link), None)
        if instance is None:
            # ⚠ Экземпляра нет - значит команда ни разу не обращалась к своей
            # стороне, и закрывать нечего. Создавать его ради вызова пустого
            # завершения бессмысленно.
            return
        declaration = self.host.registry.lookup_any(command)
        method = declaration.teardown_host
        if method is None:
            return
        try:
            bound = getattr(instance, method.__name__)
            if getattr(method, "needs_system_context", False):
                system = self._teardown_contexts.pop((run, link), None)
                if system is None:  # No system method ran on this standalone host.
                    return
                outcome = bound(system, reason)
            else:
                outcome = bound(reason)
            if inspect.isawaitable(outcome):
                await outcome
        except Exception as err:  # noqa: BLE001
            # Завершение не должно ронять прогон - но и глотать его нельзя:
            # упавшее завершение означает, что ресурс не освобождён, и об этом
            # иначе не узнает никто. Событие редкое, само себя не покажет, а
            # последствия накапливаются - ровно то, для чего заведены счётчики.
            self.host.note_teardown_fault(command, reason, err)

    # -- смерть процесса ---------------------------------------------------

    async def _on_death(self) -> None:
        """⚠ §3.12: главный метод исчез, а метод той стороны может висеть.

        Отменять его некому: отмена пришла бы ответом из процесса, а процесса
        нет. Значит сторона вызывающего обязана заметить смерть и отменить
        висящие методы сама.

        И §3.8: "движок зовёт всегда" верно, пока движок жив. Здесь его нет,
        поэтому завершение своей стороны зовёт хостовая часть - тем же ходом.
        """
        if self.dead:
            return
        self.dead = True

        for хендл in list(self._calls.values()):
            if хендл is not None:
                хендл.cancel()
        self._calls.clear()
        self._calls_by_run.clear()

        for (run, link), instance in list(self._instances.items()):
            declaration = self.host.registry.lookup_any_or_none(instance)
            if declaration is not None and declaration.teardown_host is not None:
                # ⚠ Каждое завершение - от имени СВОЕГО прогона, а не чтения
                # канала, в котором заметили смерть.
                await self._от_имени_прогона(
                    run, self._teardown(run, link, declaration.name, TeardownReason.WORKER_DIED)
                )
        self._instances.clear()
        self._контексты.clear()

        # ⚠ Подъём тоже ждёт ответа. Процесс, умерший до готовности без порчи
        # канала (упал при загрузке файла команды и закрыл поток), прежде не
        # будил ожидание подъёма вовсе, и вызывающий ждал весь срок подъёма
        # вместо того, чтобы сразу получить причину.
        if not self._ready.готово:
            details = (await self.host.исполнить_от_хоста(
                self.worker.failure_text(wait=self.host.stderr_wait)
            )).strip()
            await self._ready.положить(
                беда=WorkerDied(
                    "рабочий процесс умер при подъёме"
                    + (f": {self.death_reason}" if self.death_reason else "")
                    + (f":\n{details}" if details else "")
                )
            )

        for ящик in list(self._runs.values()):
            await ящик.положить(беда=WorkerDied(self._died_text()))
        self._runs.clear()

        # Освободилось место в пуле - будим тех, кто его ждёт.
        await self.host._notify_pool()


class HostRegistry(Registry):
    """Словарь хостовой стороны.

    Обе стороны загружают одни и те же файлы: §4.1 говорит, что файл
    загружается в каждом процессе пула, и хостовый процесс здесь не исключение -
    иначе методов той стороны у него просто не было бы.
    """

    def lookup_any(self, name: str) -> Declaration:
        entry = self._entries.get(name)
        if entry is None:
            raise LookupError(f"command {name!r} is not registered on this side")
        return entry.declaration

    def lookup_any_or_none(self, instance: Any) -> Declaration | None:
        for entry in self._entries.values():
            if entry.declaration.cls is type(instance):
                return entry.declaration
        return None


def _род_отказа(err: OSError) -> str:
    """Род отказа файловой системы - по типу исключения, а не по тексту."""
    if isinstance(err, FileNotFoundError):
        return "missing"
    if isinstance(err, PermissionError):
        return "denied"
    if isinstance(err, FileExistsError):
        return "exists"
    return "os"


def _собрать_доступ(rules, base, unrestricted, fold, стиль, обязательны=True, *, allow_closed_base=False):
    """Проверить правила и базу при СТАРТЕ, а не при первом обращении.

    Старт - это создание хоста (правила по умолчанию) и начало прогона
    (правила прогона). `обязательны=False` - у хоста: правил может не быть
    вовсе, тогда их обязан принести каждый прогон.

    ⚠ Тексты здесь - для ХОСТА, а не агента: ими можно называть пути и
    правила. Их читает тот, кто настраивал.
    """
    def _база(base):
        """Нормализованная база - или отказ: не абсолютная, не путь."""
        место = стиль.normalize(base, base, trusted=True) if стиль.is_absolute(base) else None
        if место is None:
            raise GuardSetupError(f"база должна быть абсолютным путём: {base!r}")
        return место

    if rules is None and not unrestricted and not обязательны:
        return None, (_база(base) if base is not None else None)
    if unrestricted:
        if rules is not None:
            raise GuardSetupError(
                "заданы и правила, и отказ от ограничений - непонятно, что "
                "имелось в виду. Уберите одно из двух"
            )
        if base is not None:
            _база(base)
        return None, base
    if rules is None:
        raise GuardSetupError(
            "не задан перечень доступа к файлам. Передайте rules=[(путь, "
            "режим), ...] или явно unrestricted=True"
        )
    if base is None or not стиль.is_absolute(base):
        raise GuardSetupError(
            f"база (стартовое место) обязательна и должна быть абсолютной: {base!r}"
        )
    собранные = build_rules(rules, fold=fold, style=стиль)
    место = _база(base)
    режим = собранные.набор.resolve(место)
    if not allow_closed_base and режим in ("hide_and_deny", "deny"):
        raise GuardSetupError(
            f"база {место!r} вне перечня ({режим}): агент окажется снаружи и "
            "не найдёт дороги внутрь - дороги к своему месту он не видит"
        )
    return собранные, место


class Host:
    """Публичный вход (§1.2, §5)."""

    def __init__(
        self,
        paths: list[str],
        access: Any = None,
        door: Any = None,
        pool_size: int = 2,
        services: dict[str, str] | None = None,
        *,
        rules: list[tuple[str, str]] | None = None,
        base: str | None = None,
        unrestricted: bool = False,
        fold: bool | None = None,
        limits: Limits | None = None,
        windows: bool | None = None,
        links: str | None = None,
        link_exceptions: list[str] | None = None,
        context: contextvars.Context | None = None,
        module_context: Any = None,
    ) -> None:
        """⚠ Правила доступа к файлам ОБЯЗАТЕЛЬНЫ - у хоста или у прогона.

        `rules` - перечень «абсолютный путь, режим», режимы как в TyphonHeavy:
        rw, ro, wo, deny, hide_and_deny. Всё, о чём перечень молчит, скрыто.

        `base` - стартовое место прогона. Обязано лежать внутри перечня: иначе
        агент окажется снаружи и не найдёт дороги внутрь - дороги к своему
        месту он не видит.

        Правила и база здесь - УМОЛЧАНИЕ для прогонов, которые своих не
        принесли (автономная работа). В системе у каждого вызова свой перечень,
        и он приходит с самим прогоном: `run(..., rules=, base=)`. Хост без
        правил собирается, но прогон без правил ни у хоста, ни у вызова
        получает громкий отказ: молча открытый доступ хуже громкого отказа.

        `unrestricted=True` - ЯВНЫЙ отказ от ограничений. Для автономного
        режима и тестов; модуль агентной системы его не передаёт никогда.

        `limits` - пределы разбора строки (`lexer.Limits`). Одни и те же у
        хоста и у рабочего процесса: уходят с каждым прогоном, и их же отдаёт
        `host.limits` - чтобы `parser.inspect(text, host.limits)` разбирал так
        же, как исполнит рабочий процесс.

        `windows` - стиль путей (`paths.Style`): Windows (`C:/…`,
        `//сервер/ресурс/…`, `/…`) или POSIX. None - спросить дверь
        (`HostMethods.path_style`). `fold` - сравнение правил без учёта
        регистра; None - по стилю (на Windows да).

        `links` - режим ссылок: `deny` (умолчание библиотеки), `deny_except`
        (запрещены, кроме папок `link_exceptions`, и там только на чтение) или
        `allow`. Список проверяется здесь, при создании.

        `context` - контекст УРОВНЯ ПРОЦЕССА: в нём поднимаются и снимаются
        рабочие процессы и рождается чтение их каналов. Не задан - контекст
        того, кто создаёт хост (`contextvars.copy_context()` здесь). ⚠ Хост
        создают от имени МОДУЛЯ, а не изнутри первого тула: созданный лениво
        внутри прогона, он унаследовал бы контекст этого агента. Всё, что
        делается от имени ПРОГОНА, идёт в контексте, снятом в `run()`.

        `door` - дверь хоста (`host_door.HostMethods`) для ЭТОГО хоста. Не
        задана - берётся текущая (`host_door.get_host()`): по умолчанию это
        стандартная библиотека, в системе - дверь, подставленная модулем.
        Процессы, ожидание, фон и замки хост берёт только у неё.
        """
        # §3.14: движок знает три роли и не знает имён. Соответствие «роль ->
        # имя зарегистрированной команды» задаёт вызывающий, иначе объявить его
        # негде и перенаправления с шаблонами отказывают при написанных и
        # зарегистрированных командах.
        self.services = dict(services or {})
        #: Контекст уровня процесса (см. `context`).
        self._контекст_хоста = context if context is not None else contextvars.copy_context()
        self.paths = list(paths)
        self.access = access
        self.module_context = module_context
        self.door = door if door is not None else get_host()
        #: Стиль путей хоста - один на правила, базу, обёртку и рабочие процессы.
        #:
        #: ⚠ ОС здесь не спрашивается: не задан явно - его говорит ДВЕРЬ
        #: (`path_style`). В системе всё, что узнаётся о машине, узнаётся через
        #: акты хоста; дверь по умолчанию отвечает по ОС процесса сама.
        self.style = Style(windows if windows is not None else bool(self.door.path_style()))
        self.fold = self.style.windows if fold is None else bool(fold)
        #: Режим ссылок и папки-исключения - нормализованы, проверены сразу.
        self.links, self.link_exceptions = link_settings(
            links, link_exceptions, self.style
        )
        self.unrestricted = unrestricted
        self.rules, self.base = _собрать_доступ(
            rules, base, unrestricted, self.fold, self.style, обязательны=False
        )
        #: Пределы разбора - одни на хост и его рабочие процессы.
        self.limits = limits if limits is not None else Limits()
        #: Правила доступа ИДУЩИХ прогонов: номер прогона -> (правила, база).
        #:
        #: ⚠ Обмен находит правила по номеру СВОЕГО прогона: два прогона с
        #: разными перечнями на одном хосте, хоть на одном процессе подряд,
        #: хоть одновременно на разных, правил друг друга не видят. Прогон
        #: закончился - запись снимается.
        self._доступ_прогонов: dict[int, tuple[Any, str | None]] = {}
        self._outputs: dict[int, tuple[Any, frozenset[str]]] = {}
        self.pool_size = pool_size
        #: Наибольшая отсрочка после отмены, прежде чем снимать процесс.
        #:
        #: ⚠ Это ПОТОЛОК, а не сама отсрочка. Настоящая берётся долей от
        #: запрошенного срока: `run(timeout=0.5)` обязан вернуться примерно
        #: за полсекунды, а не за три с половиной.
        #:
        #: Прежде отсрочка добавлялась поверх срока целиком, и обещание
        #: «не успел за полсекунды» превращалось в «жди четыре».
        self.cancel_grace = 3.0
        #: ⚠ Сроки обслуживания процессов. Все - атрибуты хоста, чтобы их задавал
        #: хозяин (в системе сроки - его), а не классы внутри либы. Умолчания
        #: нужны автономной работе: без них опечатка в файле команды или
        #: застрявший в ядре процесс дают вечное ожидание вместо причины.
        #:
        #:   startup_timeout   ждать готовности рабочего процесса
        #:   kill_wait         ждать снятия; не снялся - доклад в `faults`
        #:   stderr_wait       ждать последних слов упавшего процесса
        self.startup_timeout = 20.0
        self.kill_wait = 0.5
        self.stderr_wait = 1.0
        #: Предел на тело одного блока канала. Настраивается вызывающим.
        #:
        #: ⚠ Нужен не от злого умысла, а от мусора: битый блок объявит длину
        #: в эксабайт, и попытка её прочитать положит процесс. Считается по
        #: РЕАЛЬНОМУ телу - без прежнего запаса на base64.
        self.max_block = DEFAULT_MAX_BLOCK
        # Файлы команд по пути грузит дверь ЭТОГО хоста: у хозяина динамический
        # импорт и файловая система - только через неё.
        self.registry = HostRegistry(loader=self.door.load_command_file)
        for path in self.paths:
            self.registry.register_path(path)
        self.generation = 0
        # Сбои завершения: событие редкое, само себя не покажет, а последствия
        # накапливаются. Отдаётся вызывающему вместе со счётчиками (§9.2).
        self.teardown_faults: list[dict] = []
        #: Прочие сбои обслуживания процессов - прежде всего неудавшееся
        #: снятие. Не глотаются: копятся здесь до `drain_faults()`.
        self.faults: list[dict] = []
        self._connections: list[_Connection] = []
        self._next_run = 0
        #: Пул под условием двери: и замок взятия, и событие «освободилось».
        #:
        #: ⚠ Прежде здесь был замок и опрос сном по пять миллисекунд, пока пул
        #: полон. Опрос сном - признак, что не хватает события; событие -
        #: освобождение соединения или смерть процесса, и оба теперь будят
        #: ждущих сами.
        self._pool = self.door.make_condition()

    def guarded(self, место: str, run: int | None = None) -> Any:
        """Доступ к файлам для одного вызова хостового метода.

        ⚠ ЕДИНСТВЕННАЯ ТОЧКА, где команда получает доступ к файлам. Других
        путей нет - проверено: все хостовые методы, включая роли чтения,
        записи и перечисления, получают доступ здесь.

        Правила и база - ТОГО ПРОГОНА, к которому относится обмен (`run`).
        Обмена от прогона, которого хост не ведёт (кончился, чужой номер), -
        закрытый доступ: любая операция отказывает. `run=None` - правила хоста
        по умолчанию (для вызова вне прогона, например из тестов).

        Обёртка строится на каждый вызов с текущим местом прогона: оно меняется
        между звеньями, и путь агента надо достраивать от того каталога, откуда
        он смотрит сейчас.

        Если место пусто (прогон ещё не сменил его), берётся база. Если нет и
        базы - доступ отдаётся как есть: так работает режим без ограничений
        без заданного места.
        """
        if run is None:
            if self.rules is None and not self.unrestricted:
                return _ЗакрытыйДоступ()
            правила, база = self.rules, self.base
        else:
            запись = self._доступ_прогонов.get(run)
            if запись is None:
                return _ЗакрытыйДоступ()
            правила, база = запись
        точка = место or база
        if точка is None:
            return self.access
        return Guarded(
            self.access, правила, точка, base=база, style=self.style,
            links=self.links, link_exceptions=self.link_exceptions,
        )

    def _доступ_прогона(self, rules, base, *, allow_closed_base=False) -> tuple[Any, str | None]:
        """Правила и база для одного прогона - проверены ДО отправки задачи.

        Свои у прогона - его; нет своих - хоста по умолчанию; нет и у хоста, и
        хост не отказался от ограничений явно, - отказ этого прогона. Хост и
        пул при отказе живы: задача никуда не ушла.

        База прогона не задана - берётся база хоста; в любом случае она обязана
        лежать внутри перечня прогона.
        """
        if rules is not None:
            return _собрать_доступ(
                rules, base if base is not None else self.base, False, self.fold,
                self.style, allow_closed_base=allow_closed_base,
            )
        if base is not None:
            raise GuardSetupError(
                "задана база прогона без его правил: непонятно, внутри какого "
                "перечня она должна лежать. Передайте rules= вместе с base="
            )
        if self.rules is None and not self.unrestricted:
            raise GuardSetupError(
                "не задан перечень доступа к файлам ни у хоста, ни у прогона. "
                "Передайте run(..., rules=[(путь, режим), ...], base=...) или "
                "создайте хост с rules= либо явно unrestricted=True"
            )
        return self.rules, self.base

    def в_контексте_хоста(self, функция, *args):
        """Вызвать функцию в контексте уровня процесса (см. `context`)."""
        return self._контекст_хоста.run(функция, *args)

    async def исполнить_от_хоста(self, coro):
        """Исполнить и дождаться - в контексте уровня процесса, БЕЗ новой задачи
        (см. `_ВКонтексте`): дверь вправе задач не давать, а снять процесс надо."""
        return await _ВКонтексте(coro, self._контекст_хоста)

    def documentation(
        self,
        only: list[str] | set[str] | None = None,
        exclude: list[str] | set[str] | None = None,
    ) -> dict:
        """Спросить оболочку о командах, ничего не исполняя.

        ⚠ Это не команда внутри строки, а обращение к самой оболочке - рядом
        с разбором строки без исполнения. Процессы для этого не поднимаются:
        всё нужное известно из объявлений.

        Отдаётся структура «имя → сведения» и список пропущенных имён. Текст
        из неё собирает вызывающий: он знает, какие команды разрешены этому
        агенту и сколько места им отвести.
        """
        return self.registry.documentation(only=only, exclude=exclude)

    def note_teardown_fault(self, command: str, reason, error: Exception) -> None:
        """Записать упавшее завершение.

        Не роняем прогон - но и не глотаем: упавшее завершение означает, что
        ресурс не освобождён, и об этом иначе не узнает никто.
        """
        self.teardown_faults.append(
            {
                "command": command,
                "reason": getattr(reason, "value", str(reason)),
                "error": f"{type(error).__name__}: {error}",
            }
        )

    def drain_teardown_faults(self) -> list[dict]:
        faults = list(self.teardown_faults)
        self.teardown_faults.clear()
        return faults

    def note_fault(self, kind: str, text: str) -> None:
        """Записать сбой обслуживания процессов (прежде всего - неснятый процесс).

        ⚠ Не роняем прогон, но и не глотаем: неснятый процесс - утечка, о
        которой иначе не узнает никто. Текст - для хозяина, не для агента.
        """
        self.faults.append({"kind": kind, "error": text})

    def drain_faults(self) -> list[dict]:
        faults = list(self.faults)
        self.faults.clear()
        return faults

    # -- пул ---------------------------------------------------------------

    def _worker_arguments(self) -> list[str]:
        if not self.services:
            return list(self.paths)
        return [
            *self.paths,
            "--role",
            *(f"{role}={name}" for role, name in sorted(self.services.items())),
        ]

    async def _acquire(self) -> _Connection:
        """Ленивый пул (§1.2): процессов ноль до первого вызова.

        Пул полон - ждём события «освободилось» под условием двери, а не
        опрашиваем сном.
        """
        async with self._pool:
            while True:
                for connection in list(self._connections):
                    if not connection.usable:
                        # Умерший или снятый - вон из пула. Прогон, который
                        # ещё держит его, получит «процесс умер» и отпустит.
                        self._connections.remove(connection)
                        continue
                    if connection.generation != self.generation:
                        if not connection.busy:
                            await connection.retire()
                            self._connections.remove(connection)
                        continue
                    if not connection.busy:
                        connection.busy = True
                        return connection
                if len(self._connections) < self.pool_size:
                    # Подъём - действие уровня процесса: процесс общий для всех
                    # прогонов, а не того, кто случился его поднять.
                    #
                    # ⚠ Отмена посреди `spawn` - забота двери (контракт
                    # `HostMethods.spawn`): хендла у нас ещё нет, снимать нечего.
                    worker = await self.исполнить_от_хоста(
                        start_worker(self.door, self._worker_arguments())
                    )
                    connection = _Connection(worker, self, self.generation)
                    try:
                        await connection.start()
                    except BaseException:
                        # ⚠ Процесс поднят, но в пул не попал: подъём не дождался
                        # готовности или вызывающего отменили. Хозяина у процесса
                        # не будет - снимаем здесь же, иначе сирота.
                        if not connection.retired:
                            await connection.retire()
                        raise
                    connection.busy = True
                    self._connections.append(connection)
                    return connection
                await self._pool.wait()

    async def _notify_pool(self) -> None:
        async with self._pool:
            self._pool.notify_all()

    async def _release(self, connection: _Connection) -> None:
        connection.busy = False
        await self._notify_pool()

    async def close(self) -> None:
        """Снять все процессы и дождаться конца их обслуживания.

        ⚠ Новых задач у двери НЕ просит: система вправе не давать их, пока модуль
        выгружается, а снять процессы надо именно тогда.

        Возвращается, когда процессы сняты И насосы чтения отработали смерть:
        завершения команд (`teardown_host`, причина `worker_died`) уже позваны.
        Ожидание насоса ограничено `kill_wait`.
        """
        соединения = list(self._connections)
        self._connections.clear()
        отмена: BaseException | None = None
        for connection in соединения:
            try:
                await connection.retire()
            except asyncio.CancelledError as err:
                # ⚠ Отменили посреди - остальные процессы всё равно снимаем:
                # из пула они уже убраны, хозяина у них больше не будет.
                отмена = err
        if отмена is not None:
            raise отмена
        for connection in соединения:
            await connection.дождаться_насоса(self.kill_wait)

    def set_paths(self, paths: list[str]) -> int:
        """Смена состава увеличивает поколение (§4.5).

        Простаивающие процессы прежнего поколения гасятся при следующем взятии,
        занятые доживают своё. Тот же перечень - поколение не растёт.
        """
        if list(paths) != self.paths:
            self._новое_поколение(list(paths))
        return self.generation

    def renew(self) -> int:
        """Новое поколение БЕЗ смены состава.

        Для того, что рабочий процесс получает при подъёме и чего хост не видит
        в перечне путей: настройки поставщиков команд, окружение запуска, сами
        файлы команд, изменённые на месте. Поведение - как у смены состава:
        простаивающие процессы прежнего поколения гасятся при следующем взятии,
        занятые доживают свой прогон; словарь хоста собирается заново.

        ⚠ Не «set_paths([]) и обратно»: такой обход на мгновение оставляет хост
        без команд, и прогон, пришедший в это мгновение, получит «нет такой
        команды».
        """
        self._новое_поколение(list(self.paths))
        return self.generation

    def _новое_поколение(self, paths: list[str]) -> None:
        # ⚠ Словарь собирается ДО любых перемен: упадёт регистрация - хост
        # остаётся в прежнем поколении целиком (перечень, словарь, номер), а
        # не с новым перечнем при старом словаре.
        словарь = HostRegistry(loader=self.door.load_command_file)
        for path in paths:
            словарь.register_path(path)
        self.paths = paths
        self.registry = словарь
        self.generation += 1

    # -- вызов -------------------------------------------------------------

    async def run(
        self,
        text: str,
        allowed_commands,
        variables: dict[str, str] | None = None,
        location: str = "",
        timeout: float | None = None,
        *,
        rules: list[tuple[str, str]] | None = None,
        base: str | None = None,
        allow_closed_base: bool = False,
        output: Any = None,
    ) -> RunOutcome:
        """Исполнить строку.

        `rules`, `base` - перечень доступа и стартовое место ЭТОГО прогона.
        Проверяются до отправки задачи; не годятся - `GuardSetupError`, и хост
        с пулом живы. Не заданы - правила хоста по умолчанию.
        """
        if _inside_handler.get():
            raise ReentrantCall(
                "нельзя звать движок из обработчика канала: при полном пуле это "
                "даёт взаимную блокировку"
            )
        if allowed_commands is None:
            raise ValueError(
                "перечень разрешённых команд обязателен: разрешение должно быть "
                "явным действием"
            )
        # ⚠ ДО взятия процесса: неверные правила не должны ни занять процесс,
        # ни уйти в него.
        доступ = self._доступ_прогона(rules, base, allow_closed_base=allow_closed_base)
        if output is not None and self.module_context is None:
            raise ValueError("output requires a system host")
        allowed = frozenset(allowed_commands)
        # ⚠ Контекст ВЫЗЫВАЮЩЕГО - «кто действует». Всё, что хозяин сделает от
        # имени этого прогона (обращения команд, их завершение), пойдёт в нём,
        # а не в контексте чтения канала (письмо сессии модулей, 13.11).
        контекст = contextvars.copy_context()

        connection = await self._acquire()
        self._next_run += 1
        run_id = self._next_run
        ящик = connection.expect(run_id, контекст)
        self._доступ_прогонов[run_id] = доступ
        if output is not None:
            self._outputs[run_id] = (output, allowed)
        #: Дошёл ли ответ на прогон. Не дошёл (отмена вызывающим, срок,
        #: смерть) - процесс в строй не возвращается.
        доеден = False
        try:
            await connection.send(
                {
                    "t": Kind.RUN,
                    "id": run_id,
                    "text": text,
                    "params": {
                        "allowed": sorted(allowed),
                        "output_enabled": output is not None,
                        "variables": dict(variables or {}),
                        "location": location,
                        # Пределы разбора хоста - чтобы рабочий процесс
                        # разбирал строку так же, как `inspect` у вызывающего.
                        "limits": asdict(self.limits),
                        # Стиль путей хоста - для `ctx.resolve` в командах.
                        "windows": self.style.windows,
                    },
                }
            )
            if timeout is None:
                message = await ящик.взять()
            else:
                try:
                    # ⚠ На пределе отменяется ОЖИДАНИЕ, а не ящик: ответ на
                    # отмену придёт в тот же ящик (см. `_Ящик`).
                    message = await self.door.wait_for(ящик.взять(), timeout)
                except TimeoutError:
                    # §7.6: отмену шлёт вызывающий из своей задачи; собственного
                    # сторожа времени библиотеке не нужно, но дать его как
                    # удобство можно - политика остаётся у вызывающего.
                    await connection.send({"t": Kind.CANCEL, "run": run_id})
                    # ⚠ И ЖДЁМ ОТВЕТА ОГРАНИЧЕННО.
                    #
                    # Прежде здесь было безусловное ожидание: если команда не
                    # проверяет флаг и не отдаёт управление циклу, отмену
                    # принять некому, и «не успел за секунду» превращалось в
                    # «жду сколько угодно». Проверено: просили секунду -
                    # возвращалось через двадцать девять, причём с успехом.
                    #
                    # Не дождались - снимаем процесс. Это крайняя мера (§7.6),
                    # но ждать вечно хуже: вызывающий не получит ни ответа, ни
                    # отказа.
                    # ⚠ Отсрочка СОРАЗМЕРНА сроку, а не постоянна.
                    #
                    # Вызывающий просил срок - он и должен получить ответ или
                    # отказ примерно в этот срок. Ступени отмены внутри
                    # процесса укладываются в доли секунды, так что доли
                    # запрошенного хватает; потолок нужен для очень больших
                    # сроков, где ждать пропорционально было бы незачем.
                    отсрочка = min(max(timeout * 0.5, 0.1), self.cancel_grace)
                    try:
                        message = await self.door.wait_for(ящик.взять(), отсрочка)
                    except TimeoutError:
                        await connection.retire()
                        raise WorkerDied(
                            "команда не отозвалась на отмену; процесс снят"
                        ) from None
            доеден = True
        finally:
            connection.forget(run_id)
            # Прогон кончился - его правила забыты: поздний обмен от него
            # получит закрытый доступ, а не чужие или хоста.
            self._доступ_прогонов.pop(run_id, None)
            self._outputs.pop(run_id, None)
            if not доеден and not connection.retired:
                # ⚠ Прогон не доеден - процесс в строй НЕ возвращается.
                #
                # Отмена посреди прогона (вызывающий снял свою задачу) или
                # смерть оставляют в процессе недоеденную работу: команда ещё
                # крутится, обмены висят. Верни такой процесс в пул - и
                # следующий прогон делил бы его с остатками прежнего. Дефект
                # найден на общем устройстве пула в TyphonLight.
                await connection.retire()
            await self._release(connection)

        state = message.get("state") or {}
        return RunOutcome(
            ok=message.get("ok", False),
            code=message.get("code"),
            # Выход - обычное поле записи: байты в ней законны, их укладывает
            # сериализатор.
            value=message.get("value") or b"",
            hint=message.get("hint"),
            diagnostic=message.get("diagnostic") or b"",
            failures=list(message.get("failures") or []),
            error=message.get("error"),
            variables=state.get("variables", {}),
            location=state.get("location", ""),
            counters=message.get("counters", {}),
            executed=tuple(message.get("executed", ())),
        )
