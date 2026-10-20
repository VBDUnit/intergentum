# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Парсер (ТЗ ЧАСТЬ 11, шаг 1) и разбор наружу (ЧАСТЬ 5).

Лексемы -> структура. Ничего не исполняет, словаря команд не знает, работает
при нуле команд.

Грамматика ровно та, что перечислена в §2.1, и ни конструкцией больше:

    программа   := цепочка (разделитель цепочка)*
    цепочка     := конвейер ((&& | ||) конвейер)*
    конвейер    := звено (| звено)*
    звено       := присваивание | команда
    команда     := слово (слово | перенаправление)*
    присваивание:= имя=значение          - только вне конвейера (§2.9)

Раскрытий здесь нет ни одного: имя команды берётся как есть (§2.5), сегменты
слов доезжают неразвёрнутыми до исполнения. Это не оптимизация, а требование:
проверка §5 обязана видеть то же, что исполнится.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

from .lexer import (
    BLOCKED_KEYWORDS,
    LexError,
    Limits,
    Literal,
    Pos,
    Segment,
    Substitution,
    Token,
    TokenKind,
    Variable,
    OPERATOR_SPELLING,
    tokenize,
)
from .messages import MessageId, Severity

_NAME_START = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ_")
_NAME_BODY = _NAME_START | frozenset("0123456789")


class ParseError(LexError):
    """Отказ разбора на уровне строения. Тексты - там же, в каталоге."""


# --- узлы -----------------------------------------------------------------


class RedirectKind(str, Enum):
    OUT = "out"
    APPEND = "append"
    IN = "in"
    ERR = "err"
    ERR_APPEND = "err_append"
    ERR_TO_OUT = "err_to_out"
    ALL_OUT = "all_out"


_REDIRECTS: dict[TokenKind, RedirectKind] = {
    TokenKind.REDIR_OUT: RedirectKind.OUT,
    TokenKind.REDIR_APPEND: RedirectKind.APPEND,
    TokenKind.REDIR_IN: RedirectKind.IN,
    TokenKind.ERR_OUT: RedirectKind.ERR,
    TokenKind.ERR_APPEND: RedirectKind.ERR_APPEND,
    TokenKind.ERR_TO_OUT: RedirectKind.ERR_TO_OUT,
    TokenKind.ALL_OUT: RedirectKind.ALL_OUT,
}

# Какой поток занимает перенаправление - для проверки на повтор.
_STREAM_OF: dict[RedirectKind, str] = {
    RedirectKind.OUT: "out",
    RedirectKind.APPEND: "out",
    RedirectKind.IN: "in",
    RedirectKind.ERR: "err",
    RedirectKind.ERR_APPEND: "err",
    RedirectKind.ERR_TO_OUT: "err",
    RedirectKind.ALL_OUT: "out",
}


@dataclass(frozen=True)
class Redirect:
    kind: RedirectKind
    target: Token | None  # 2>&1 цели не имеет
    pos: Pos


@dataclass(frozen=True)
class Command:
    """Звено конвейера.

    name - строка, взятая из первого слова КАК ЕСТЬ (§2.5): раскрытия там не
    выполняются, поэтому имя известно уже на разборе и перечень §5 полон.
    """

    name: str
    name_token: Token
    args: list[Token]
    redirects: list[Redirect]
    pos: Pos


@dataclass(frozen=True)
class Assignment:
    """X=значение отдельным звеном (§2.9).

    Правая часть НЕ разбивается на слова и НЕ глоббится - она проходит только
    подстановку. Флаг несёт эту разницу до исполнения, чтобы там не пришлось
    вспоминать, откуда сегменты взялись.
    """

    name: str
    value: list[Segment]
    pos: Pos
    split_and_glob: bool = False


Link = Command | Assignment


@dataclass(frozen=True)
class Pipeline:
    links: list[Link]
    pos: Pos


@dataclass(frozen=True)
class Chain:
    """Конвейеры, соединённые && и ||. Связки работают по коду (§6.5)."""

    first: Pipeline
    rest: list[tuple[str, Pipeline]]  # ("&&" | "||", конвейер)
    pos: Pos


@dataclass(frozen=True)
class Program:
    chains: list[Chain]


# --- встреченные конструкции (§5) ----------------------------------------


class Construct(str, Enum):
    PIPELINE = "pipeline"
    REDIRECTION = "redirection"
    SUBSTITUTION = "substitution"
    CONNECTIVE = "connective"
    VARIABLE = "variable"
    GLOB = "glob"
    ASSIGNMENT = "assignment"
    MULTILINE = "multiline"
    DIAGNOSTIC_REDIRECT = "diagnostic_redirect"


# --- парсер ---------------------------------------------------------------


class Parser:
    def __init__(self, tokens: list[Token], limits: Limits | None = None) -> None:
        self.tokens = tokens
        self.i = 0
        self.limits = limits or Limits()
        self.command_count = 0

    # -- вспомогательное ---------------------------------------------------

    def _peek(self) -> Token | None:
        return self.tokens[self.i] if self.i < len(self.tokens) else None

    def _kind(self) -> TokenKind | None:
        tok = self._peek()
        return tok.kind if tok else None

    def _advance(self) -> Token:
        tok = self.tokens[self.i]
        self.i += 1
        return tok

    def _skip_separators(self) -> None:
        while self._kind() in (TokenKind.SEMI, TokenKind.NEWLINE):
            self._advance()

    def _last_pos(self) -> Pos:
        return self.tokens[-1].pos if self.tokens else Pos(1, 1)

    # -- верх --------------------------------------------------------------

    def parse(self) -> Program:
        chains: list[Chain] = []
        self._skip_separators()
        while self._peek() is not None:
            chains.append(self._parse_chain())
            # Пустые звенья между разделителями пропускаются: `a;;b` и `a\n\nb`
            # - это одно и то же, и отказывать здесь значило бы придираться
            # к форматированию.
            self._skip_separators()
        return Program(chains)

    def _parse_chain(self) -> Chain:
        pos = self._peek().pos  # type: ignore[union-attr]
        first = self._parse_pipeline()
        rest: list[tuple[str, Pipeline]] = []
        while self._kind() in (TokenKind.AND_IF, TokenKind.OR_IF):
            op_token = self._advance()
            spelling = OPERATOR_SPELLING[op_token.kind]
            if self._at_chain_end():
                raise ParseError(
                    MessageId.MISSING_COMMAND_AFTER, op_token.pos, operator=spelling
                )
            rest.append((spelling, self._parse_pipeline()))
        return Chain(first, rest, pos)

    def _at_chain_end(self) -> bool:
        kind = self._kind()
        return kind is None or kind in (TokenKind.SEMI, TokenKind.NEWLINE)

    def _parse_pipeline(self) -> Pipeline:
        pos = self._peek().pos  # type: ignore[union-attr]
        links: list[Link] = [self._parse_link()]
        while self._kind() is TokenKind.PIPE:
            pipe_token = self._advance()
            if self._at_chain_end() or self._kind() in (
                TokenKind.AND_IF,
                TokenKind.OR_IF,
            ):
                raise ParseError(
                    MessageId.MISSING_COMMAND_AFTER, pipe_token.pos, operator="|"
                )
            links.append(self._parse_link())
            if len(links) > self.limits.max_pipeline_links:
                raise ParseError(
                    MessageId.LIMIT_PIPELINE_LINKS,
                    pos,
                    limit=self.limits.max_pipeline_links,
                )

        if len(links) > 1:
            for link in links:
                if isinstance(link, Assignment):
                    # §2.9: присваивание не производит выхода, значит в конвейере
                    # ему нечего отдать следующему звену.
                    raise ParseError(
                        MessageId.ASSIGNMENT_IN_PIPELINE, link.pos, name=link.name
                    )
        return Pipeline(links, pos)

    def _parse_link(self) -> Link:
        tok = self._peek()
        if tok is None:
            raise ParseError(MessageId.EMPTY_COMMAND_NAME, self._last_pos())

        if tok.kind in _REDIRECTS:
            raise ParseError(
                MessageId.MISSING_COMMAND_BEFORE,
                tok.pos,
                operator=OPERATOR_SPELLING[tok.kind],
            )
        if tok.kind in (TokenKind.PIPE, TokenKind.AND_IF, TokenKind.OR_IF):
            raise ParseError(
                MessageId.MISSING_COMMAND_BEFORE,
                tok.pos,
                operator=OPERATOR_SPELLING[tok.kind],
            )

        self.command_count += 1
        if self.command_count > self.limits.max_commands:
            raise ParseError(
                MessageId.LIMIT_COMMAND_COUNT, tok.pos, limit=self.limits.max_commands
            )

        assignment = self._try_assignment()
        if assignment is not None:
            return assignment
        return self._parse_command()

    # -- присваивание ------------------------------------------------------

    def _try_assignment(self) -> Assignment | None:
        """Распознать X=значение.

        Имя обязано быть литеральным и незакавыченным целиком: `$V=1` именем не
        является, и это то же правило, что в §2.5 и §8.2 - собранное из
        раскрытий не получает особого смысла, иначе разбор видел бы одно, а
        исполнялось бы другое.
        """
        tok = self._peek()
        if tok is None or not tok.is_word or not tok.segments:
            return None

        head = tok.segments[0]
        if not isinstance(head, Literal) or head.quoted:
            return None
        eq = head.text.find("=")
        if eq <= 0:
            return None
        name = head.text[:eq]
        if name[0] not in _NAME_START or any(c not in _NAME_BODY for c in name):
            return None

        self._advance()
        value: list[Segment] = []
        tail = head.text[eq + 1 :]
        if tail:
            value.append(Literal(tail, head.quoted))
        value.extend(tok.segments[1:])

        # Присваивание - целое звено: аргументов у него не бывает, а
        # перенаправлять нечего.
        if self._kind() in _REDIRECTS:
            raise ParseError(
                MessageId.ASSIGNMENT_WITH_REDIRECT, self._peek().pos, name=name
            )

        # §2.10: префиксной формы `X=1 команда` нет. Молча разбирать её как два
        # звена нельзя: выглядело бы работающим, а значило бы другое - в
        # настоящей оболочке переменная живёт только на время той команды, у нас
        # осталась бы до конца прогона. Это тот самый класс молчаливого
        # расхождения, ради которого §2.6 и §2.7 сделаны отказами.
        following = self._peek()
        if following is not None and following.kind is TokenKind.WORD:
            raise ParseError(
                MessageId.ASSIGNMENT_PREFIX,
                tok.pos,
                name=name,
                command=following.raw_text(),
            )
        return Assignment(name, value, tok.pos)

    # -- команда -----------------------------------------------------------

    def _parse_command(self) -> Command:
        first = self._advance()
        pos = first.pos
        name = first.raw_text()
        if not name:
            raise ParseError(MessageId.EMPTY_COMMAND_NAME, pos)

        # §10: ключевые слова узнаются только ЗДЕСЬ - в позиции команды.
        # В настоящей оболочке они служебны лишь там же, поэтому `echo done`
        # и `grep for file` законны и отказа не получают.
        if (
            name in BLOCKED_KEYWORDS
            and first.literal_text() is not None
            and all(isinstance(s, Literal) and not s.quoted for s in first.segments)
        ):
            raise ParseError(MessageId.BLOCKED_KEYWORD, pos, keyword=name)

        args: list[Token] = []
        redirects: list[Redirect] = []
        seen_streams: set[str] = set()

        while True:
            tok = self._peek()
            if tok is None:
                break
            if tok.kind is TokenKind.WORD:
                args.append(self._advance())
                continue
            if tok.kind in _REDIRECTS:
                redirects.append(self._parse_redirect(seen_streams))
                continue
            break

        return Command(name, first, args, redirects, pos)

    def _parse_redirect(self, seen_streams: set[str]) -> Redirect:
        tok = self._advance()
        kind = _REDIRECTS[tok.kind]
        spelling = OPERATOR_SPELLING[tok.kind]

        stream = _STREAM_OF[kind]
        if stream in seen_streams:
            raise ParseError(MessageId.DUPLICATE_REDIRECT, tok.pos)
        seen_streams.add(stream)
        if kind is RedirectKind.ALL_OUT:
            seen_streams.add("err")

        if kind is RedirectKind.ERR_TO_OUT:
            return Redirect(kind, None, tok.pos)

        target = self._peek()
        if target is None or target.kind is not TokenKind.WORD:
            raise ParseError(
                MessageId.MISSING_REDIRECT_TARGET, tok.pos, operator=spelling
            )
        self._advance()
        return Redirect(kind, target, tok.pos)


# --- разбор наружу (ЧАСТЬ 5) ---------------------------------------------


@dataclass
class Inspection:
    """Что отдаётся вызывающему для проверки строки ДО запуска.

    Всё поле за полем - простые данные: структура едет через границу процесса
    (§5), значит переносимой она должна быть по устройству, а не по обещанию.
    """

    ok: bool
    command_names: list[str] = field(default_factory=list)
    link_count: int = 0
    constructs: list[str] = field(default_factory=list)
    structure: list[dict] = field(default_factory=list)
    error: dict | None = None


def _segments_data(segments: list[Segment]) -> list[dict]:
    out: list[dict] = []
    for seg in segments:
        if isinstance(seg, Literal):
            out.append({"kind": "literal", "text": seg.text, "quoted": seg.quoted})
        elif isinstance(seg, Variable):
            out.append(
                {
                    "kind": "variable",
                    "name": seg.name,
                    "braced": seg.braced,
                    "quoted": seg.in_double_quotes,
                }
            )
        else:
            out.append(
                {"kind": "substitution", "tokens": _tokens_data(seg.tokens)}
            )
    return out


def _tokens_data(tokens: list[Token]) -> list[dict]:
    return [
        {
            "kind": t.kind.value,
            "line": t.pos.line,
            "column": t.pos.column,
            "segments": _segments_data(t.segments) if t.is_word else [],
        }
        for t in tokens
    ]


def _has_unquoted_glob(token: Token) -> bool:
    return any(
        isinstance(s, Literal) and not s.quoted and ("*" in s.text or "?" in s.text)
        for s in token.segments
    )


class _Walker:
    """Обход структуры: имена, счёт звеньев, встреченные конструкции.

    Имена из подстановок собираются наравне с прочими, и это обязательно:
    иначе `echo $(rm x)` прошло бы проверку §5 с одним именем `echo`, а
    исполнилось бы два. Полнота перечня - весь смысл §5.
    """

    def __init__(self) -> None:
        self.names: list[str] = []
        self.seen: set[str] = set()
        self.links = 0
        self.constructs: set[Construct] = set()

    def note_name(self, name: str) -> None:
        if name not in self.seen:
            self.seen.add(name)
            self.names.append(name)

    def walk_program(self, program: Program) -> None:
        for chain in program.chains:
            self.walk_chain(chain)

    def walk_chain(self, chain: Chain) -> None:
        if chain.rest:
            self.constructs.add(Construct.CONNECTIVE)
        self.walk_pipeline(chain.first)
        for _, pipeline in chain.rest:
            self.walk_pipeline(pipeline)

    def walk_pipeline(self, pipeline: Pipeline) -> None:
        if len(pipeline.links) > 1:
            self.constructs.add(Construct.PIPELINE)
        for link in pipeline.links:
            self.links += 1
            if isinstance(link, Assignment):
                self.constructs.add(Construct.ASSIGNMENT)
                self.walk_segments(link.value)
            else:
                self.walk_command(link)

    def walk_command(self, command: Command) -> None:
        self.note_name(command.name)
        self.walk_segments(command.name_token.segments, in_name_position=True)
        for arg in command.args:
            self.walk_segments(arg.segments)
            if _has_unquoted_glob(arg):
                self.constructs.add(Construct.GLOB)
        for redirect in command.redirects:
            self.constructs.add(Construct.REDIRECTION)
            if _STREAM_OF[redirect.kind] == "err" or redirect.kind is (
                RedirectKind.ALL_OUT
            ):
                self.constructs.add(Construct.DIAGNOSTIC_REDIRECT)
            if redirect.target is not None:
                self.walk_segments(redirect.target.segments)

    def walk_segments(
        self, segments: list[Segment], in_name_position: bool = False
    ) -> None:
        for seg in segments:
            if isinstance(seg, Variable):
                # В позиции имени раскрытий не бывает (§2.5): переменная там
                # остаётся частью буквального имени, а не отдельной конструкцией.
                if not in_name_position:
                    self.constructs.add(Construct.VARIABLE)
            elif isinstance(seg, Substitution):
                if not in_name_position:
                    self.constructs.add(Construct.SUBSTITUTION)
                    self.walk_tokens(seg.tokens)

    def walk_tokens(self, tokens: list[Token]) -> None:
        """Звенья подстановки считаются отдельно от внешнего конвейера (§5),
        но имена из них попадают в общий перечень."""
        inner = Parser(list(tokens)).parse()
        sub = _Walker()
        sub.walk_program(inner)
        for name in sub.names:
            self.note_name(name)
        self.constructs |= sub.constructs


def parse(text: str, limits: Limits | None = None) -> Program:
    """Строка -> структура. Без побочных действий (§5)."""
    return Parser(tokenize(text, limits), limits).parse()


def inspect(text: str, limits: Limits | None = None) -> Inspection:
    """Разбор наружу (ЧАСТЬ 5).

    Не бросает: отказ - тоже результат проверки, и вызывающему он нужен как
    данные, а не как исключение.

    ⚠ Функция синхронная, хотя публичный вызов исполнения асинхронный (§5):
    асинхронность там берётся от границы процесса, а этот разбор чистый, и
    ждать ему нечего. Отдельной асинхронной обёртки над ним нет.
    """
    multiline = "\n" in text.replace("\r\n", "\n").replace("\r", "\n").strip()
    try:
        program = parse(text, limits)
    except LexError as err:
        return Inspection(
            ok=False,
            error={
                "id": err.message_id.value,
                "severity": err.severity.value,
                "text": err.text,
                "line": err.pos.line,
                "column": err.pos.column,
                "incomplete": err.incomplete,
            },
        )

    walker = _Walker()
    walker.walk_program(program)
    if multiline:
        walker.constructs.add(Construct.MULTILINE)

    return Inspection(
        ok=True,
        command_names=walker.names,
        link_count=walker.links,
        constructs=sorted(c.value for c in walker.constructs),
        structure=_program_data(program),
    )


def _program_data(program: Program) -> list[dict]:
    return [_chain_data(chain) for chain in program.chains]


def _chain_data(chain: Chain) -> dict:
    return {
        "line": chain.pos.line,
        "column": chain.pos.column,
        "pipelines": [
            {"connective": None, "links": _pipeline_data(chain.first)},
            *(
                {"connective": op, "links": _pipeline_data(p)}
                for op, p in chain.rest
            ),
        ],
    }


def _pipeline_data(pipeline: Pipeline) -> list[dict]:
    out: list[dict] = []
    for link in pipeline.links:
        if isinstance(link, Assignment):
            out.append(
                {
                    "kind": "assignment",
                    "name": link.name,
                    "value": _segments_data(link.value),
                    "line": link.pos.line,
                    "column": link.pos.column,
                }
            )
        else:
            out.append(
                {
                    "kind": "command",
                    "name": link.name,
                    "args": [_segments_data(a.segments) for a in link.args],
                    "redirects": [
                        {
                            "kind": r.kind.value,
                            "target": (
                                _segments_data(r.target.segments)
                                if r.target is not None
                                else None
                            ),
                        }
                        for r in link.redirects
                    ],
                    "line": link.pos.line,
                    "column": link.pos.column,
                }
            )
    return out
