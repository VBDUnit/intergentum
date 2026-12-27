# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Исполнение (ТЗ ЧАСТЬ 6, ЧАСТЬ 7).

Структура -> результат. Разбирать не умеет и не должно (§1.1).

Порядок фаз (§6.1):

    1. запуск подстановки                    (её аргументы - внутри неё)
    2. раскрытия: переменные, слова, шаблоны
    3. разбор флагов                          (флаги известны только теперь)
    4. по звену: проверка перенаправлений     (как в bash: не открылось -
                                               звено не запускается)
    5. по звену: запуск, затем перенаправления его выхода

"До исполнения" означает "до вызова команд СВОЕГО конвейера", а не "до того,
как в прогоне что-либо произошло": чтобы узнать аргументы, надо раскрыть
подстановку, а для этого - выполнить её.

⚠ Сверки видов между звеньями больше нет: по трубе течёт поток байтов с
необязательной подсказкой, и сходиться нечему (ТЗ байтового потока).

Канал к стороне хозяина исполнитель знает только как место в контексте звена:
обмены по нему ведёт рабочий процесс (`worker.py`), а здесь - лишь вызов
главного метода команды.
"""

from __future__ import annotations

import inspect as _inspect
from dataclasses import dataclass, field
from typing import Any

from .declaration import (
    Declaration,
    RESERVED_FAILURE_CODE,
    RESERVED_NOT_FOUND_CODE,
    TeardownReason,
)
from .expansion import ExpansionError, expand_assignment_value, expand_word
from .flags import Argument, HelpRequested, parse_arguments
from .lexer import LexError, Limits, Pos, Token
from .messages import Counters, MessageId, render
from .parser import (
    Assignment,
    Chain,
    Command,
    Pipeline,
    Program,
    Redirect,
    RedirectKind,
    parse,
)
from .paths import Style
from .registry import Registry
from .streams import ENCODING, LinkStatus, Stream, StreamError, as_bytes, join

DEFAULT_MAX_EXPANSION = 16 * 1024 * 1024


class CommandFailure(Exception):
    """Объявленное библиотекой исключение (§6.4).

    Команда, желающая сообщить свой код и прерваться, бросает его - и это
    работает из глубины вызовов, в отличие от возврата. Второго способа задать
    код нет: он породил бы вопрос "что побеждает при расхождении".
    """

    def __init__(self, code: int, text: str = "", reason: str = "internal") -> None:
        self.code = code
        self.text = text
        # ⚠ РОД отказа, а не вид значения. Слово «kind» из этого слоя убрано
        # вместе с типизацией, и возвращать его нельзя даже в другом смысле:
        # читающий решит, что виды где-то остались.
        self.reason = reason
        super().__init__(text or f"code {code}")


class Cancelled(Exception):
    """Прогон отменён (§7.6)."""


# --- служебные механизмы (§3.14) ------------------------------------------


class Service:
    """Роли, которые движок зовёт сам, встретив синтаксис.

    ⚠ РЕШЕНИЕ 6. §3.14 говорит, что запись, чтение и перечисление - обычные
    классы команд, и зовёт их движок. Но как движок их находит, ТЗ не говорит:
    имена команд объявляет автор, а фиксировать их в движке нельзя - это
    внесло бы в него знание о конкретных командах (§0.2, §10).

    Поэтому роль объявляется отдельно от имени: реестру говорят, какая
    зарегистрированная команда исполняет какую роль. Движок знает роли -
    неизменный список из трёх, - но не знает имён.
    """

    WRITE = "write"
    APPEND = "append"
    READ = "read"
    LIST = "list"


@dataclass
class Services:
    write: Declaration | None = None
    read: Declaration | None = None
    list: Declaration | None = None


# --- состояние и контекст --------------------------------------------------


@dataclass
class RunState:
    """Состояние прогона (§7.3): переменные и текущее место.

    Одно на весь прогон, изменяемое. Между прогонами не переносится ничего;
    финальное состояние возвращается наружу и годится как параметры следующего
    вызова - это не ломает изоляцию, а подчёркивает, что движок сам не
    переносит ничего.
    """

    variables: dict[str, str] = field(default_factory=dict)
    location: str = ""
    exit_code: int = 0


@dataclass
class RunParameters:
    """Параметры прогона (§7.1)."""

    allowed_commands: frozenset[str] | set[str] | None = None
    extra: Any = None
    variables: dict[str, str] = field(default_factory=dict)
    location: str = ""
    max_expansion: int = DEFAULT_MAX_EXPANSION
    #: Пределы разбора строки. Хост присылает свои - те же, с которыми
    #: вызывающий проверяет строку `inspect`-ом; не задано - умолчания.
    limits: Limits | None = None
    #: Стиль путей хоста: Windows (`C:/…`) или POSIX. Хост присылает всегда.
    windows: bool | None = None
    output_enabled: bool = False


class Context:
    """Контекст звена (§7.4). Создаётся движком на каждое звено.

    ⚠ Вход и выход - БАЙТЫ. Ни видов, ни конверсии: что течёт по конвейеру,
    то команда и получает.

    Удобства для тех, кому нужен текст, здесь есть - но они именно удобства:
    декодирует команда, у себя, когда ей надо, и единственной кодировкой
    движка, чтобы она не расползлась по командам и не разошлась в мелочах.

    Чего в контексте НЕТ: самой строки, соседних команд, доступа к словарю и
    собственного номера в цепочке. Номер дал бы соблазн вести себя иначе
    первой и не первой - зависимость от цепочки, которую нельзя отладить.
    """

    def __init__(
        self,
        incoming: Stream,
        state: RunState,
        extra: Any,
        cancelled: "CancelFlag",
        windows: bool | None = None,
    ) -> None:
        self.input = incoming
        self.output_enabled = False
        self.terminal_output = False
        #: Стиль путей хоста - для `resolve`. Хост присылает его с прогоном; без
        #: него - POSIX (ОС процесса здесь не спрашивается).
        self._стиль = Style(bool(windows))
        self.extra = extra
        self._state = state
        self._cancel = cancelled
        self._out: bytes | None = None
        self.incomplete = False
        self._hint: str | None = None
        self._hint_said = False
        self._diagnostic: list[bytes] = []
        self._location = state.location
        self._variable_changes: dict[str, str] = {}
        # §7.4: обращение к своим методам той стороны. Пока канала нет (один
        # процесс), поле есть, но пусто - чтобы команда, потянувшаяся к нему
        # без канала, получила внятный отказ, а не AttributeError.
        self.channel: Any = None

        # ⚠ Слова в порядке написания - у КАЖДОЙ команды, всегда.
        #
        # Разобранные флаги порядка не хранят, и правильно: `sort -r -n` и
        # `sort -n -r` - одно и то же. Но там, где порядок несёт смысл -
        # у `find` условия образуют выражение, - без него `-name a -o -type d`
        # неотличимо от `-name a -type d`.
        self.written: list = []

    # -- выход -------------------------------------------------------------

    def write(self, value: Any) -> None:
        """Отдать выход. Принимает байты или строку - строка кодируется."""
        self._out = as_bytes(value)

    def mark_incomplete(self) -> None:
        """A source failed, even if the command can still answer the question."""
        self.incomplete = True

    def write_error(self, value: Any) -> None:
        """Диагностический выход - тоже байты (§1.2 байтового ТЗ).

        ⚠ Так `2>&1` становится простой склейкой двух потоков, а не особым
        случаем с проверкой, текстовый ли основной выход. Прежде склеить
        диагностику с двоичным выходом было нельзя.
        """
        self._diagnostic.append(as_bytes(value))

    def set_hint(self, hint: str | None) -> None:
        """Назвать подсказку типа для своего выхода.

        Вызов с `None` означает «не знаю» и СНИМАЕТ прежнюю подсказку - в
        отличие от того, чтобы не вызывать вовсе.
        """
        self._hint = hint
        self._hint_said = True

    # -- состояние прогона -------------------------------------------------

    def variable(self, name: str, default: str = "") -> str:
        """Прочитать переменную прогона."""
        return self._state.variables.get(name, default)

    def set_variable(self, name: str, value: str) -> None:
        """Изменить переменную.

        ⚠ Изменение применяется ПОСЛЕ завершения звена (§7.3): внутри
        конвейера соседи его не видят. Иначе порядок звеньев стал бы значим
        там, где он значить не должен.
        """
        self._variable_changes[name] = value

    @property
    def location(self) -> str:
        return self._location

    def set_location(self, path: str) -> None:
        """Сменить текущее место. Применяется так же - после звена."""
        self._location = path

    def resolve(self, path: str) -> str:
        """Достроить имя от текущего места (§7.4).

        ⚠ Удобство, а не политика: движок не знает, что стоит за именем, и
        никуда по нему не ходит. Он лишь склеивает то, что склеили бы все
        команды по отдельности, - чтобы не разошлись в мелочах.
        """
        if self._стиль.is_absolute(path):
            return path
        if not self._location:
            return path
        return self._стиль.join(self._location, path)

    # -- вход: байты и удобства поверх них ---------------------------------

    @property
    def data(self) -> bytes:
        """Вход как байты. Основной способ читать."""
        return self.input.data

    @property
    def hint(self) -> str | None:
        """Подсказка типа, пришедшая с входом. Команда вольна не смотреть."""
        return self.input.hint

    def text_input(self) -> str:
        """Вход как текст.

        ⚠ Удобство, а не конверсия движка: решает команда, и только когда ей
        нужна посимвольная работа. Нерасшифровываемые байты заменяются, а не
        роняют работу: настоящие утилиты на двоичном не отказывают.
        """
        return self.input.data.decode(ENCODING, "replace")

    def lines(self) -> list[bytes]:
        """Построчное чтение БАЙТАМИ.

        ⚠ Разбиение на строки - байтовая операция: строки разделяет байт
        перевода. Поэтому `wc -l`, `head -n`, `sort` работают на двоичном
        даром, как настоящие.
        """
        data = self.input.data
        if not data:
            return []
        cut = data.split(b"\n")
        return cut[:-1] if data.endswith(b"\n") else cut

    # -- что осталось после звена ------------------------------------------

    def taken(self) -> "LinkOutcome":
        """Отдать всё, что звено накопило: выход, диагностику, изменения.

        ⚠ Одна точка вместо чтения полей снаружи. Поля назывались закрытыми,
        но закрытыми не были, и любое изменение устройства контекста ломало бы
        исполнителя молча.
        """
        return LinkOutcome(
            stream=Stream(self._out or b"", self._hint, present=self._out is not None),
            hint_said=self._hint_said,
            diagnostic=list(self._diagnostic),
            variables=dict(self._variable_changes),
            location=self._location,
        )

    # -- отмена ------------------------------------------------------------

    @property
    def cancelled(self) -> bool:
        """Кооперативный флаг (§7.6). Проверять - обязанность команды."""
        return self._cancel.is_set

    def raise_if_cancelled(self) -> None:
        if self._cancel.is_set:
            raise Cancelled()


@dataclass(frozen=True)
class LinkOutcome:
    """Всё, что звено оставило после себя."""

    stream: Stream
    hint_said: bool

    @property
    def hint(self) -> str | None:
        return self.stream.hint
    diagnostic: list[bytes]
    variables: dict[str, str]
    location: str


class CancelFlag:
    def __init__(self) -> None:
        self._set = False

    def set(self) -> None:
        self._set = True

    @property
    def is_set(self) -> bool:
        return self._set


# --- результат -------------------------------------------------------------


@dataclass
class RunResult:
    ok: bool
    code: int | None = None
    #: Выход прогона - БАЙТЫ. Вызывающий решает, что с ними делать.
    value: bytes = b""
    #: Подсказка типа, если последняя команда её назвала. Движок её не
    #: толковал - просто донёс.
    hint: str | None = None
    #: Диагностический выход - БАЙТЫ (§1.2). Показать их текстом - забота
    #: вызывающего: он знает, куда показывает.
    diagnostic: bytes = b""
    #: Подробности падений команд. Пусто, если всё прошло. Показывать агенту
    #: не следует - это устройство, а не сообщение ему.
    failures: list = field(default_factory=list)
    state: RunState | None = None
    error: dict | None = None
    executed: tuple[str, ...] = ()


# --- исполнитель -----------------------------------------------------------


class Executor:
    def __init__(
        self,
        registry: Registry,
        services: Services | None = None,
        counters: Counters | None = None,
    ) -> None:
        self.registry = registry
        self.services = services or Services()
        # §9.2: инкремент делает слой НАД разбором, а не сама функция разбора -
        # иначе она перестанет быть чистой. Здесь это исполнитель.
        self.counters = counters or Counters()

    async def run(
        self, text: str, parameters: RunParameters, cancel: CancelFlag | None = None
    ) -> RunResult:
        if parameters.allowed_commands is None:
            # §7.1: перечень разрешённых обязателен. Умолчание "не указан
            # значит всё" было бы незаметной дырой: вызов выглядит безобидно,
            # а означает "разрешено всё".
            raise ValueError(
                "параметры прогона без перечня разрешённых команд: "
                "разрешение должно быть явным действием"
            )
        self.executed: set[str] = set()
        self.allowed = frozenset(parameters.allowed_commands)
        self.parameters = parameters
        self._substitutions = 0
        self.cancel = cancel or CancelFlag()
        self.diagnostic: list[bytes] = []
        #: Подробности падений - для вызывающего, не для агента.
        self.failures: list[str] = []
        state = RunState(dict(parameters.variables), parameters.location)

        self.counters.start_run()

        try:
            program = parse(text, parameters.limits)
        except LexError as err:
            return self._refuse(err)

        try:
            value, code = await self._run_program(program, state)
        except Cancelled:
            self.counters.note(MessageId.CANCELLED)
            return RunResult(
                ok=False,
                state=state,
                error={"id": MessageId.CANCELLED.value, "text": "cancelled"},
            )
        except LexError as err:
            # ⚠ §6.5: отказ движка кода не имеет вовсе, значит связке не по чему
            # срабатывать - `||` не спасает, и прогон обрывается целиком.
            return self._refuse(err, state)

        # ⚠ Проверки «переносимо ли значение» больше нет: байты переносимы
        # всегда. Прежде здесь отказывали, если команда отдала объект, который
        # нельзя отправить наружу.
        поток = value if value is not None else Stream.nothing()
        return RunResult(
            ok=True,
            executed=tuple(sorted(self.executed)),
            code=code,
            value=поток.data,
            hint=поток.hint,
            diagnostic=b"".join(self.diagnostic),
            failures=list(self.failures),
            state=state,
        )

    def make_context(self, value: Stream, state: RunState, command: str) -> Context:
        """Создать контекст звена.

        Единая точка: служебные роли (§3.14) - такие же команды с двумя
        сторонами, и канал нужен им так же, как прочим. Раздавать его только
        основным звеньям значило бы, что роль записи не может ничего записать.
        """
        return Context(value, state, self.parameters.extra, self.cancel,
                       windows=self.parameters.windows)

    def _refuse(self, err: LexError, state: RunState | None = None) -> RunResult:
        # Диагностика, накопленная до отказа, не пропадает: конвейер мог что-то
        # сообщить прежде, чем упёрся.
        """Единственный выход отказа наружу - и единственное место учёта.

        Считать в каждой точке отказа означало бы забыть в одной из них, и
        забытой оказалась бы редкая - та, ради которой счётчик и заведён.
        """
        self.counters.note(err.message_id)
        if err.message_id is MessageId.COMMAND_NOT_AVAILABLE:
            name = err.params.get("name")
            if name:
                self.counters.note_unknown_name(name)
        result = _refusal(err, state)
        result.diagnostic = b"".join(getattr(self, "diagnostic", []))
        return result

    # -- программа ---------------------------------------------------------

    async def _run_program(
        self, program: Program, state: RunState
    ) -> tuple[Stream | None, int]:
        # ⚠ Выход КАЖДОГО цепочки копится, а не заменяет прежний: в настоящей
        # оболочке `echo a; echo b` печатает обе строки. Прежде здесь держали
        # только последний, и `identify a.png && identify b.png` отдавал агенту
        # одну картинку - он решал, что первая команда ничего не сделала.
        части: list[Stream | None] = []
        code = 0
        for chain in program.chains:
            value, code = await self._run_chain(chain, state)
            части.append(value)
            state.exit_code = code
        return _склеить(части), code

    async def _run_chain(
        self, chain: Chain, state: RunState
    ) -> tuple[Stream | None, int]:
        value, code = await self._run_pipeline(chain.first, state)
        части: list[Stream | None] = [value]
        state.exit_code = code
        for connective, pipeline in chain.rest:
            # §6.5: связки работают по коду. Ненулевой код конвейер не обрывает,
            # а вот сбой - обрывает, и код тогда от сбойного звена.
            if connective == "&&" and code != 0:
                continue
            if connective == "||" and code == 0:
                continue
            # Невыполненный конвейер вывода не даёт; выполненный - дописывает.
            value, code = await self._run_pipeline(pipeline, state)
            части.append(value)
            state.exit_code = code
        return _склеить(части), code

    async def _run_pipeline(
        self, pipeline: Pipeline, state: RunState
    ) -> tuple[Stream | None, int]:
        self._check_cancelled()

        prepared: list[_Prepared] = []
        for link in pipeline.links:
            if isinstance(link, Assignment):
                await self._apply_assignment(link, state)
                return None, 0
            prepared.append(await self._prepare(link, state))

        # ⚠ Фазы сверки видов больше НЕТ.
        #
        # Прежде здесь проверялось, сходятся ли соседи по конвейеру, и
        # работа обрывалась до запуска. Отменено вместе с видами: по трубе
        # течёт поток байтов, и сходиться нечему. Порядок фаз стал короче
        # на самую мудрёную из них.

        value = Stream.nothing()
        code = 0
        outcomes: list[tuple[_Prepared, LinkOutcome]] = []

        for index, item in enumerate(prepared):
            self._check_cancelled()
            if index == 0:
                прочитано = await self._read_input(item, state)
                if isinstance(прочитано, bytes):
                    # ⚠ Как bash: вход не открылся - команда не запускается,
                    # код 1, причина в поток ошибок.
                    code = 1
                    outcomes.append((item, LinkOutcome(
                        stream=Stream.nothing(),
                        hint_said=False,
                        diagnostic=[прочитано],
                        variables={},
                        location=state.location,
                    )))
                    value = Stream.nothing()
                    break
                value = прочитано
            # ⚠ Право на запись проверяется ДО запуска звена, как в bash:
            # перенаправление открывается прежде команды, и если не открылось -
            # команда не запускается вовсе. Иначе `rm x > запрещённое` удалил
            # бы x и только потом отказал.
            отказ = await self._проверить_перенаправления(item, state)
            if отказ is not None:
                code = 1
                outcomes.append((item, LinkOutcome(
                    stream=Stream.nothing(),
                    hint_said=False,
                    diagnostic=[отказ],
                    variables={},
                    location=state.location,
                )))
                value = Stream.nothing()
                break
            context = self.make_context(value, state, item.command.name)
            context.output_enabled = self.parameters.output_enabled
            context.terminal_output = (
                self._substitutions == 0 and index == len(prepared) - 1
                and not any(r.kind in (RedirectKind.OUT, RedirectKind.APPEND, RedirectKind.ALL_OUT)
                            for r, _ in item.targets)
            )
            if item.parsed is not None:
                context.written = list(item.parsed.written)
            self.executed.add(item.command.name)
            code, produced = await self._invoke(item, context)
            outcome = context.taken()
            outcomes.append((item, outcome))
            # ⚠ Перенос подсказки типа (§1.3). Движок её НЕ ТОЛКУЕТ - он лишь
            # решает, чья она теперь:
            #
            #   команда не сказала ничего   прежняя едет дальше
            #   команда назвала свою        заменяет
            #   команда сказала «не знаю»   снимается
            #
            # Объявление при регистрации - тот же голос команды, только
            # сказанный заранее.
            сказала = outcome.hint_said or item.hint_said
            подсказка = outcome.hint if outcome.hint_said else item.hint
            if item.failed:
                kind = "fatal"
            elif context.incomplete:
                kind = "error"
            elif code == 0:
                kind = "success"
            elif code in item.declaration.negative_codes:
                kind = "negative"
            else:
                kind = "error"
            status = LinkStatus(item.declaration.name, code, kind)
            value = produced.with_hint(подсказка if сказала else value.hint, True).after(value, status)
            if code != 0 and item.failed:
                # §6.5: сбой обрывает конвейер. В оболочке второе звено получило
                # бы пустой вход и честно отработало - наружу ушёл бы молчаливый
                # неверный результат.
                #
                # ⚠ Но перенаправления применяются и здесь, до обрыва:
                # `команда 2> файл` нужен именно тогда, когда команда упала, и
                # не записать поток ошибок ровно в этом случае значило бы, что
                # он не работает никогда, когда нужен.
                #
                # ⚠ И СЛИЯНИЕ тоже: `wc -l нет.txt 2>&1` в настоящей печатает
                # сообщение в основной выход, хотя команда отказала. Прежде мы
                # звали здесь только запись ошибок, и слияние на отказе молча
                # теряло диагностику - то есть работало ровно наоборот тому,
                # ради чего его пишут.
                try:
                    value = await self._redirect_output(item, value, outcome, state)
                    await self._redirect_errors(item, outcome, state)
                except _ЗаписьНеУдалась as ошибка:
                    outcome.diagnostic.append(ошибка.текст)
                    value = Stream.nothing()
                break
            try:
                value = await self._redirect_output(item, value, outcome, state)
                await self._redirect_errors(item, outcome, state)
            except _ЗаписьНеУдалась as ошибка:
                # Гонка: право было, но к моменту записи пропало. Звено уже
                # отработало - отказ записи становится его кодом.
                outcome.diagnostic.append(ошибка.текст)
                value = Stream.nothing()
                code = 1
                break

        # §6.7: диагностика, которую не увели перенаправлением, возвращается
        # вызывающему. Иначе она видна только при явном 2>, а в настоящей
        # оболочке поток ошибок идёт на экран сам - и агент, не написавший 2>,
        # получал бы голый код без объяснения.
        for item, outcome in outcomes:
            if not item.diagnostic_taken and outcome.diagnostic:
                self.diagnostic.extend(outcome.diagnostic)

        # §7.3: изменения применяются после завершения звена, и внутри конвейера
        # соседи их не видят.
        for _, outcome in outcomes:
            state.variables.update(outcome.variables)
            state.location = outcome.location

        return value, code

    # -- подготовка звена --------------------------------------------------

    async def _prepare(self, command: Command, state: RunState) -> "_Prepared":
        declaration = self.registry.lookup(command.name, self.allowed, command.pos)

        arguments: list[Argument] = []
        total = 0
        for token in command.args:
            expanded = await self._expand(token, state)
            for argument in expanded:
                total += len(argument.value)
                if total > self.parameters.max_expansion:
                    raise ExpansionError(
                        MessageId.LIMIT_EXPANSION_SIZE,
                        command.pos,
                        name=command.name,
                        limit=self.parameters.max_expansion,
                    )
            arguments.extend(expanded)

        try:
            parsed = parse_arguments(declaration, arguments, command.pos)
        except HelpRequested:
            # ⚠ Справка - не подготовленная команда, а ДРУГОЙ исход подготовки.
            # Прежде она ехала через ту же структуру с фиктивным `parsed=None`
            # и флагом: по типу значения нельзя было понять, что запускать
            # нечего, и любой, кто тронул бы `_Prepared`, наткнулся бы на None.
            return _Help(command, declaration)
        if (
            declaration.max_positional is not None
            and len(parsed.positional) > declaration.max_positional
        ):
            # Внятный отказ вместо падения внутри вызова с голым кодом 125.
            raise StreamError(
                MessageId.TOO_MANY_ARGUMENTS,
                command.pos,
                name=command.name,
                expected=declaration.max_positional,
                given=len(parsed.positional),
            )
        targets: list[tuple[Redirect, str | None]] = []
        for redirect in command.redirects:
            if redirect.target is None:
                targets.append((redirect, None))
                continue
            expanded = await self._expand(redirect.target, state)
            targets.append((redirect, expanded[0].value if expanded else ""))

        hint, hint_said = declaration.hint_for(parsed.given_forms)

        # ⚠ Проверки «можно ли слить диагностику с выходом» больше нет:
        # `2>&1` теперь простая склейка байтов (§1.2). Прежде она отказывала,
        # если выход не текстовый - то есть на любой картинке.

        return _Prepared(command, declaration, parsed, targets, hint, hint_said)

    async def _expand(self, token: Token, state: RunState) -> list[Argument]:
        return await expand_word(
            token,
            state.variables,
            lambda tokens: self._run_substitution(tokens, state),
            self._make_lister(state),
            state.exit_code,
        )

    def _make_lister(self, state: RunState):
        if self.services.list is None:
            return None

        async def lister(pattern: str) -> list[str]:
            context = self.make_context(
                Stream.nothing(), state, self.services.list.name
            )
            code, value = await _call(
                self.services.list, context, [pattern], {}
            )
            if code != 0 or not value.data:
                return []
            # ⚠ Второй и последний стык с текстом (первый - подстановка).
            #
            # Имена ПРИХОДЯТ из строки команды и в неё же возвращаются:
            # раскрытый шаблон становится словами командной строки, а она
            # текстовая по природе. Значит здесь тоже нужно решение, и оно
            # то же: единственная кодировка движка.
            #
            # Роль отдаёт имена, разделённые переводом, - потому что наружу у
            # неё поток байтов, а не список.
            try:
                text = value.data.decode(ENCODING)
            except UnicodeDecodeError:
                # Имя, которое не разбирается как текст, в командную строку не
                # встроить - как и в настоящей оболочке.
                return []
            return [имя for имя in text.split("\n") if имя]

        return lister

    async def _run_substitution(self, tokens: list[Token], state: RunState) -> str:
        """Фазы 1-2: подстановка исполняется до того, как известны аргументы.

        ⚠ Сверки внутри неё больше нет - сверять нечего. Осталось одно:
        результат встраивается в строку команды, а она текстовая.
        """
        from .parser import Parser

        inner = Parser(list(tokens), self.parameters.limits).parse()
        self._substitutions += 1
        try:
            value, _ = await self._run_program(inner, state)
        finally:
            self._substitutions -= 1
        if value is None or not value.data:
            return ""
        # ⚠ ЕДИНСТВЕННОЕ место, где движок трогает содержимое байтов.
        #
        # Результат подстановки встраивается в СТРОКУ КОМАНДЫ, а она текстовая
        # по природе - её пишет модель, и разбирается она как текст. Значит на
        # этом стыке двух слоёв нужно решение, и оно такое: декодируем той же
        # единственной кодировкой.
        #
        # Не разбирается - отказ, и он честный: двоичное в командную строку не
        # встроить, настоящая оболочка ведёт себя так же.
        try:
            text = value.data.decode(ENCODING)
        except UnicodeDecodeError:
            raise StreamError(
                MessageId.SUBSTITUTION_NEEDS_TEXT,
                Pos(1, 1),
                name="the command",
            )
        return text.rstrip("\n")

    # -- присваивание ------------------------------------------------------

    async def _apply_assignment(self, node: Assignment, state: RunState) -> None:
        """§2.9: правая часть не разбивается на слова и не глоббится.

        Она проходит только подстановку - иначе `X=$(команда)` перестал бы быть
        присваиванием, стоило команде вернуть два слова.
        """
        state.variables[node.name] = await expand_assignment_value(
            node.value,
            state.variables,
            lambda tokens: self._run_substitution(tokens, state),
            state.exit_code,
        )

    # -- вызов -------------------------------------------------------------

    async def _read_input(
        self, item: "_Prepared", state: RunState
    ) -> Stream | bytes:
        """Вход звена по `<`: поток - или текст отказа (bytes).

        ⚠ Здесь жили те же два дефекта, что когда-то в `_store`, и починены так
        же (0.4.2, письмо сессии модуля изображений):

        Роль чтения получала НОВОЕ ПУСТОЕ состояние вместо текущего - и после
        `cd` `<` искал имя не там, откуда смотрит агент.

        Роль звалась мимо перехвата исключений. Отказ (нет файла) поднимался
        наружу, задача прогона падала, результат не уходил - и хост ждал до
        срока. `wc -l < нет.txt` висел вместо мгновенного отказа.
        """
        for redirect, target in item.targets:
            if redirect.kind is RedirectKind.IN:
                if target == DEV_NULL:
                    # Explicit input at EOF is a valid, empty stream.
                    return Stream()
                if self.services.read is None:
                    raise StreamError(
                        MessageId.NO_READER, item.command.pos
                    )
                context = self.make_context(
                    Stream.nothing(), state, self.services.read.name
                )
                try:
                    code, value = await _call(
                        self.services.read, context, [target or ""], {}
                    )
                except Cancelled:
                    raise
                except Exception as ошибка:  # noqa: BLE001
                    return _отказ_чтения(target or "", ошибка)
                if code != 0:
                    # Роль вызывающего вправе отказать кодом, а не исключением.
                    return (b"".join(context.taken().diagnostic)
                            or f"{target}: No such file or directory\n".encode(ENCODING))
                # ⚠ Байты как есть: конверсии больше нет. Прежде здесь
                # чтение приводилось к виду, которого ждала команда, и
                # `grep шаблон < картинка` отказывал.
                return value
        return Stream.nothing()

    async def _invoke(
        self, item: "_Prepared", context: Context
    ) -> tuple[int, Stream]:
        """§6.6: каждый вызов под перехватом, без исключений."""
        if isinstance(item, _Help):
            # §9.6: данные берутся из объявленного при регистрации, движок их
            # не сочиняет.
            return 0, Stream(describe(item.declaration).encode(ENCODING), "text/plain")
        try:
            code, value = await _call(
                item.declaration,
                context,
                item.parsed.positional,
                item.parsed.options,
            )
        except Cancelled:
            raise
        except CommandFailure as failure:
            context.mark_incomplete()
            # §5.2: команда сообщает код И текст. Текст обязан дойти до
            # вызывающего - иначе агент получит голое число, а всё, что автор
            # написал по правилам §9.4, не увидит никто.
            if failure.text:
                context.write_error(failure.text)
            item.failed = failure.code not in item.declaration.result_codes
            return failure.code, context.taken().stream
        except LexError:
            raise
        except Exception as ошибка:  # noqa: BLE001 - §6.4: прочее - 125
            if getattr(ошибка, "kind", None) in _РОДА_ФС:
                # ⚠ Отказ ФАЙЛОВОЙ СИСТЕМЫ - обычный отказ команды, код 1, а
                # не падение с кодом 125.
                #
                # Прежде запрет выглядел поломкой: «could not complete, проверьте
                # аргументы». Агент искал бы ошибку у себя, а совет вёл не туда.
                # Текст - как у настоящей утилиты: `cat: f: Permission denied`.
                #
                # Правил, режимов и разрешённых путей текст не называет; имя -
                # то, что агент написал сам.
                текст = _отказ_фс(item.command.name, ошибка)
                context.write_error(текст)
                # Код - тот, что команда объявила для беды с файлом: у
                # настоящих `grep`, `sed`, `sort`, `ls` это 2, у прочих 1.
                код = getattr(item.declaration.cls, "missing_file_code", 1)
                item.failed = код not in item.declaration.result_codes
                context.mark_incomplete()
                return код, context.taken().stream
            # ⚠ Подробность падения сохраняется ДЛЯ ВЫЗЫВАЮЩЕГО, но НЕ в
            # диагностику.
            #
            # Агенту она не идёт: там устройство - имена файлов, кадры стека, -
            # а тексты для модели природу не выдают (§0.3). Разработчику же без
            # неё приходится подставлять перехватчики руками.
            import traceback
            self.failures.append(traceback.format_exc(limit=8))
            # §6.6: падение ловится всегда, и сообщается, ЧТО произошло. Голый
            # код без единого слова снаружи неотличим от «отработала и ничего
            # не нашла».
            context.write_error(
                render(MessageId.COMMAND_FAILED, name=item.command.name)
            )
            item.failed = True
            return RESERVED_FAILURE_CODE, Stream.nothing()

        item.failed = code not in item.declaration.result_codes
        return code, value

    async def _redirect_output(
        self,
        item: "_Prepared",
        value: Stream,
        outcome: "LinkOutcome",
        state: RunState,
    ) -> Stream:
        """Перенаправить основной выход - и поток ошибок, если просили слить.

        ⚠ Раздельно с _redirect_errors, а не одним методом с флагом режима.
        Флаг переключал поведение изнутри, и по вызову не было видно, что
        именно применится, - а применяется здесь разное и в разные моменты.
        """
        # ⚠ `2>&1` - СЛИЯНИЕ ПОТОКОВ, а не запись куда-то.
        #
        # Диагностика приписывается к основному выходу и едет дальше по
        # конвейеру. Прежде исполнитель этой формы не знал вовсе: разборщик её
        # разбирал, а здесь она молча ничего не делала - `wc -l нет 2>&1`
        # терял сообщение, ради которого его и пишут.
        #
        # Склейка простая, потому что оба потока байтовые. При типизации она
        # требовала бы, чтобы выход был текстом.
        for redirect, _ in item.targets:
            if redirect.kind is RedirectKind.ERR_TO_OUT and outcome.diagnostic:
                value = join(value, Stream(b"".join(outcome.diagnostic)))
                item.diagnostic_taken = True

        for redirect, target in item.targets:
            if redirect.kind not in (
                RedirectKind.OUT, RedirectKind.APPEND, RedirectKind.ALL_OUT
            ):
                continue
            payload = value
            if redirect.kind is RedirectKind.ALL_OUT and outcome.diagnostic:
                # ⚠ `&>` - склейка байтов, а не особый случай. Прежде здесь
                # требовалось, чтобы выход был текстом.
                payload = join(value, Stream(b"".join(outcome.diagnostic)))
            await self._store(
                item,
                payload,
                target,
                append=redirect.kind is RedirectKind.APPEND,
                operator=">" if redirect.kind is RedirectKind.OUT else ">>",
                state=state,
            )
            value = value.redirected()
            item.diagnostic_taken = True
        return value

    async def _redirect_errors(
        self, item: "_Prepared", outcome: "LinkOutcome", state: RunState
    ) -> None:
        """Перенаправить поток ошибок.

        ⚠ Зовётся и при сбое звена, до обрыва конвейера: `команда 2> файл`
        нужен именно тогда, когда команда упала, и не записать поток ошибок
        ровно в этом случае значило бы, что он не работает никогда, когда
        нужен.
        """
        for redirect, target in item.targets:
            if redirect.kind not in (RedirectKind.ERR, RedirectKind.ERR_APPEND):
                continue
            await self._store(
                item,
                Stream(b"".join(outcome.diagnostic)),
                target,
                append=redirect.kind is RedirectKind.ERR_APPEND,
                operator="2>",
                state=state,
            )
            item.diagnostic_taken = True

    async def _store(
        self,
        item: "_Prepared",
        payload: Stream,
        target: str | None,
        append: bool,
        operator: str,
        state: RunState,
    ) -> None:
        """Отдать значение роли записи (§3.14).

        ⚠ Два дефекта, живших здесь с самого начала и не видных, пока запись
        никогда не отказывала:

        Роль записи получала НОВОЕ ПУСТОЕ состояние вместо текущего - и после
        `cd` перенаправление писало бы не туда, откуда смотрит агент.

        Роль звалась мимо перехвата исключений. Отказ записи поднимался из
        перенаправления наружу, задача прогона падала, результат не уходил, и
        хост ждал вечно. Проявилось с правилами доступа: `echo x > ro/f`.
        """
        if target == DEV_NULL:
            # Поглощается молча: это не файл хозяина, и правила доступа его
            # не касаются.
            return
        if self.services.write is None:
            raise StreamError(
                MessageId.NO_WRITER, item.command.pos, operator=operator
            )
        context = self.make_context(payload, state, self.services.write.name)
        try:
            await _call(
                self.services.write, context, [target or ""], {"append": append}
            )
        except Cancelled:
            raise
        except Exception as ошибка:  # noqa: BLE001
            raise _ЗаписьНеУдалась(_отказ_записи(target or "", ошибка)) from None

    async def _проверить_перенаправления(
        self, item: "_Prepared", state: RunState
    ) -> bytes | None:
        """Проверить право на все записи звена ДО его запуска.

        ⚠ Как bash: он открывает файл перенаправления до команды, и если не
        открылось - команда не запускается вовсе. Иначе `rm x > запрещённое`
        удалил бы x и только потом отказал.

        Возвращает текст отказа или None.

        ⚠ Роль записи вызывающий вправе написать свою. Проверку делаем, только
        если её главный метод принимает `check_only`; чужая роль без него
        работает по-старому - запись после звена.
        """
        роль = self.services.write
        if роль is None or not _принимает(роль, "check_only"):
            return None
        for redirect, target in item.targets:
            if redirect.kind not in (
                RedirectKind.OUT, RedirectKind.APPEND, RedirectKind.ALL_OUT,
                RedirectKind.ERR, RedirectKind.ERR_APPEND,
            ):
                continue
            if target == DEV_NULL:
                continue
            дописать = redirect.kind in (RedirectKind.APPEND, RedirectKind.ERR_APPEND)
            context = self.make_context(Stream.nothing(), state, роль.name)
            try:
                await _call(
                    роль, context, [target or ""],
                    {"append": дописать, "check_only": True},
                )
            except Cancelled:
                raise
            except Exception as ошибка:  # noqa: BLE001
                return _отказ_записи(target or "", ошибка)
        return None

    def _check_cancelled(self) -> None:
        if self.cancel.is_set:
            raise Cancelled()


@dataclass(frozen=True)
class _Help:
    """Второй исход подготовки: запускать нечего, надо показать справку."""

    command: Command
    declaration: Declaration

    #: Справка ничего не потребляет и отдаёт текст - чтобы конвейер сверялся
    #: обычным порядком, без особого случая.
    hint: str | None = None
    hint_said: bool = False
    failed: bool = False
    diagnostic_taken: bool = True
    targets: tuple = ()
    #: ⚠ Разбирать было нечего, но поле обязано быть: звено есть звено, и
    #: исполнитель обращается к нему одинаково. Особый случай здесь стоил бы
    #: проверки на вид в каждом месте, где звено трогают.
    parsed: Any = None


@dataclass
class _Prepared:
    command: Command
    declaration: Declaration
    parsed: Any
    targets: list[tuple[Redirect, str | None]]
    hint: str | None
    hint_said: bool
    failed: bool = False
    diagnostic_taken: bool = False


class _ЗаписьНеУдалась(Exception):
    """Запись перенаправления отказала уже ПОСЛЕ запуска звена.

    Проверка до запуска это почти исключает; остаётся гонка - звено само
    создало файл, куда потом велено писать. Отказ превращается в код 1 звена,
    а не роняет прогон.
    """

    def __init__(self, текст: bytes) -> None:
        super().__init__(текст)
        self.текст = текст


def _отказ_записи(target: str, ошибка: Exception) -> bytes:
    """Текст отказа перенаправления - как у bash: `имя: причина`.

    ⚠ Имя - ровно то, что написал агент. Причина - из исключения ОС, без
    пути: обёртка доступа намеренно не кладёт в исключения абсолютных путей.
    Правил, режимов и разрешённых путей текст не называет.
    """
    причина = str(ошибка)
    if причина.startswith("[Errno") and "] " in причина:
        причина = причина.split("] ", 1)[1]
    return f"{target}: {причина or 'Permission denied'}\n".encode(ENCODING)


def _отказ_чтения(target: str, ошибка: Exception) -> bytes:
    """Текст отказа `<` - как у bash: `имя: причина`.

    Отказ команды-роли (`CommandFailure`) несёт свой текст - он и идёт. Прочее -
    как отказ записи: причина ОС без пути, имя - то, что написал агент.
    """
    текст = getattr(ошибка, "text", None)
    if isinstance(ошибка, CommandFailure) and текст:
        return (текст if текст.endswith("\n") else текст + "\n").encode(ENCODING)
    return _отказ_записи(target, ошибка)


#: `/dev/null` - не файл хозяина, а устройство оболочки: запись поглощается,
#: чтение пусто, правила доступа не участвуют. Модели пишут `2>/dev/null`
#: постоянно, и каждая такая строка была отказом.
DEV_NULL = "/dev/null"


#: Рода отказов файловой системы, которые приходят с хоста (`host._род_отказа`).
_РОДА_ФС = frozenset({"missing", "denied", "exists", "os"})


def _отказ_фс(команда: str, ошибка: Exception) -> bytes:
    """Текст отказа файловой системы - как у настоящей утилиты.

        cat: f.txt: Permission denied

    ⚠ Имя - то, что написал агент: обёртка доступа подменяет им всё, что
    пришло от ОС. Причина - текст ОС без пути. Правил, режимов и разрешённых
    путей здесь нет и быть не может: их нет в исключении.
    """
    причина = getattr(ошибка, "text", None) or str(ошибка)
    имя = getattr(ошибка, "name", None)
    if имя:
        return f"{команда}: {имя}: {причина}\n".encode(ENCODING)
    return f"{команда}: {причина}\n".encode(ENCODING)


def _принимает(declaration: Declaration, параметр: str) -> bool:
    """Принимает ли главный метод команды такой именованный параметр."""
    try:
        return параметр in _inspect.signature(declaration.main).parameters
    except (TypeError, ValueError):
        return False


async def _call(
    declaration: Declaration,
    context: Context,
    positional: list[str],
    options: dict[str, Any],
) -> tuple[int, Stream]:
    """Позвать главный метод команды.

    Экземпляр создаётся на вызов команды (§3.7): не заново на каждый обмен -
    тогда открытое держать негде, - и не один на весь прогон, потому что одна
    команда может встретиться в строке дважды и это два разных состояния.
    """
    instance = declaration.cls()
    method = getattr(instance, declaration.main.__name__)
    try:
        result = method(context, *positional, **options)
        if _inspect.isawaitable(result):
            result = await result
        code = int(result) if result is not None else 0
        return code, context.taken().stream
    finally:
        teardown = declaration.teardown_main
        if teardown is not None:
            # §3.8: завершение зовётся ВСЕГДА - и при нормальном конце, и при
            # отмене. Здесь причина всегда FINISHED: умри процесс - звать
            # здесь было бы некому, и завершение стороны хозяина с причиной
            # WORKER_DIED зовёт хост (`host._Connection._on_death`).
            outcome = getattr(instance, teardown.__name__)(TeardownReason.FINISHED)
            if _inspect.isawaitable(outcome):
                await outcome


def describe(declaration: Declaration) -> str:
    """Справка по команде из того, что объявлено при регистрации."""
    lines = [f"{declaration.name} - {declaration.description}"
             if declaration.description else declaration.name]
    if declaration.flags:
        lines.append("")
        lines.append("Flags:")
        for flag in declaration.flags:
            forms = ", ".join(flag.forms)
            if flag.takes_value:
                forms += " VALUE"
            lines.append(
                f"  {forms:<24} {flag.description}" if flag.description
                else f"  {forms}"
            )
    else:
        lines.append("")
        lines.append("This command takes no flags.")
    return "\n".join(lines) + "\n"


def _refusal(err: LexError, state: RunState | None = None) -> RunResult:
    return RunResult(
        ok=False,
        code=None,
        state=state,
        error={
            "id": err.message_id.value,
            "severity": err.severity.value,
            "text": err.text,
            "line": err.pos.line,
            "column": err.pos.column,
            "incomplete": err.incomplete,
        },
    )


def _склеить(части: list[Stream | None]) -> Stream | None:
    """Выходы выполненных конвейеров - подряд, в порядке выполнения.

    `None` (присваивание, ничего не выводившее) пропускается; если выводить
    было нечего вовсе - `None`, как прежде.

    ⚠ Подсказка типа (§1.3) у склейки: у единственного непустого куска - его;
    у нескольких - общая, если она у всех одна, иначе снимается. Склейка
    картинки с текстом - не картинка, и называть её так значило бы соврать
    следующему, кто подсказке поверит.
    """
    есть = [ч for ч in части if ч is not None]
    if not есть:
        return None
    if len(есть) == 1:
        return есть[0]
    непустые = [ч for ч in есть if ч.data]
    подсказки = {ч.hint for ч in непустые}
    подсказка = подсказки.pop() if len(подсказки) == 1 else None
    return Stream(b"".join(ч.data for ч in непустые), подсказка if непустые else есть[-1].hint,
                  any(ч.present for ч in есть), есть[-1].producer,
                  next((ч.fault for ч in есть if ч.fault), None))
