# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Лексер (ТЗ ЧАСТЬ 11, шаг 1).

Строка -> поток лексем. Ничего не исполняет, словаря команд не знает, работает
при нуле команд (§1.1, проверка 1).

Слово не строка, а последовательность сегментов. Так приходится делать из-за
трёх требований, которые иначе не выполнить:

  §8.2  флагом считается слово, в котором НИ ОДИН символ не пришёл из
        раскрытия - значит происхождение надо помнить посимвольно;
  §2.4  внутри двойных кавычек нет разбиения на слова и нет глоббинга -
        значит "закавыченность" надо помнить по кускам, а не по слову;
  §2.5  в позиции имени команды раскрытия НЕ ВЫПОЛНЯЮТСЯ - значит сегменты
        должны доезжать до исполнения неразвёрнутыми.

Четыре решения приняты здесь, потому что ТЗ их не описывает или описывает
противоречиво. Каждое помечено РЕШЕНИЕ и локализовано в одном месте.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

from .messages import MessageId, Severity, render, severity_of

# --- ограничители (§5) ----------------------------------------------------

DEFAULT_MAX_INPUT = 256 * 1024
DEFAULT_MAX_WORD = 8 * 1024
DEFAULT_MAX_DEPTH = 32
DEFAULT_MAX_PIPELINE_LINKS = 64
DEFAULT_MAX_COMMANDS = 256


@dataclass(frozen=True)
class Limits:
    max_input: int = DEFAULT_MAX_INPUT
    max_word: int = DEFAULT_MAX_WORD
    max_depth: int = DEFAULT_MAX_DEPTH
    max_pipeline_links: int = DEFAULT_MAX_PIPELINE_LINKS
    max_commands: int = DEFAULT_MAX_COMMANDS


# --- позиции --------------------------------------------------------------


@dataclass(frozen=True)
class Pos:
    """Строка и позиция в ней, обе с единицы (§2.11).

    Смещение в многострочном тексте бесполезно тому, кто читает отказ.
    """

    line: int
    column: int


# --- ошибка ---------------------------------------------------------------


class LexError(Exception):
    """Отказ разбора. Текст берётся из каталога, здесь его нет (§9.1)."""

    def __init__(self, message_id: MessageId, pos: Pos, **params: object) -> None:
        self.message_id = message_id
        self.pos = pos
        # Параметры сохраняются не ради текста (он уже собран), а ради §9.2:
        # счётчику имён нужно само имя, а выковыривать его из готовой строки
        # значило бы разбирать текст, чего мы избегаем везде.
        self.params = params
        self.severity: Severity = severity_of(message_id)
        self.text = render(message_id, line=pos.line, column=pos.column, **params)
        super().__init__(self.text)

    @property
    def incomplete(self) -> bool:
        """§2.2: незавершённый ввод - отдельный вид, дособирается снаружи."""
        return self.severity is Severity.INCOMPLETE


# --- сегменты слова -------------------------------------------------------


class SegmentKind(str, Enum):
    LITERAL = "literal"
    VARIABLE = "variable"
    SUBSTITUTION = "substitution"


@dataclass(frozen=True)
class Literal:
    """Кусок обычного текста.

    quoted=True - пришёл из кавычек: разбиению на слова и глоббингу не
    подлежит (§2.4). Экранированный символ вне кавычек тоже помечается
    quoted=True: `a\\ b` обязано остаться одним словом.
    """

    text: str
    quoted: bool
    kind: SegmentKind = SegmentKind.LITERAL


@dataclass(frozen=True)
class Variable:
    """$имя или ${имя}. Не раскрывается здесь - только на исполнении."""

    name: str
    braced: bool
    in_double_quotes: bool
    pos: Pos
    kind: SegmentKind = SegmentKind.VARIABLE


@dataclass(frozen=True)
class Substitution:
    """$(...). Внутри - обычный поток лексем, разобранный рекурсивно."""

    tokens: list["Token"]
    in_double_quotes: bool
    pos: Pos
    kind: SegmentKind = SegmentKind.SUBSTITUTION


Segment = Literal | Variable | Substitution


# --- лексемы --------------------------------------------------------------


class TokenKind(str, Enum):
    WORD = "word"
    PIPE = "pipe"
    AND_IF = "and_if"
    OR_IF = "or_if"
    SEMI = "semi"
    NEWLINE = "newline"
    REDIR_OUT = "redir_out"
    REDIR_APPEND = "redir_append"
    REDIR_IN = "redir_in"
    ERR_OUT = "err_out"
    ERR_APPEND = "err_append"
    ERR_TO_OUT = "err_to_out"
    ALL_OUT = "all_out"


OPERATOR_SPELLING: dict[TokenKind, str] = {
    TokenKind.PIPE: "|",
    TokenKind.AND_IF: "&&",
    TokenKind.OR_IF: "||",
    TokenKind.SEMI: ";",
    TokenKind.NEWLINE: "\n",
    TokenKind.REDIR_OUT: ">",
    TokenKind.REDIR_APPEND: ">>",
    TokenKind.REDIR_IN: "<",
    TokenKind.ERR_OUT: "2>",
    TokenKind.ERR_APPEND: "2>>",
    TokenKind.ERR_TO_OUT: "2>&1",
    TokenKind.ALL_OUT: "&>",
}


@dataclass(frozen=True)
class Token:
    kind: TokenKind
    pos: Pos
    segments: list[Segment] = field(default_factory=list)

    @property
    def is_word(self) -> bool:
        return self.kind is TokenKind.WORD

    def literal_text(self) -> str | None:
        """Текст слова, если оно целиком литеральное.

        None означает, что в слове есть раскрытия. Ровно этим §8.2 отличает
        флаг от не-флага, и ровно это §2.5 отправляет в словарь как есть.
        """
        parts: list[str] = []
        for seg in self.segments:
            if not isinstance(seg, Literal):
                return None
            parts.append(seg.text)
        return "".join(parts)

    def has_expansion(self) -> bool:
        return any(not isinstance(seg, Literal) for seg in self.segments)

    def raw_text(self) -> str:
        """Слово как его написали - для §2.5, где раскрытия не выполняются.

        Кавычки и экранирование сняты (они лексика), $ и * остались на месте.
        """
        parts: list[str] = []
        for seg in self.segments:
            if isinstance(seg, Literal):
                parts.append(seg.text)
            elif isinstance(seg, Variable):
                parts.append("${" + seg.name + "}" if seg.braced else "$" + seg.name)
            else:
                parts.append("$(...)")
        return "".join(parts)


# --- таблицы --------------------------------------------------------------

# §2.3, закрытый список. Звёздочки и вопросительного знака здесь НЕТ намеренно:
# в именах файлов на Windows они недопустимы, значит `\*` никогда не означало бы
# "звёздочка внутри имени", и экранирование срабатывало бы всегда не по делу.
ESCAPABLE = frozenset(" \t\n\"'\\$|<>&;")

# §10: разборщик обязан узнавать ключевые слова, чтобы внятно на них отказать.
# Список НЕИЗМЕНЕН - это и есть проверочный признак, что протечки нет: список
# команд меняется при каждой регистрации, этот не меняется никогда.
#
# ⚠ Проверяется он только в ПОЗИЦИИ КОМАНДЫ, и делает это парсер, а не лексер.
# В настоящей оболочке эти слова служебны лишь там же: `echo done` и
# `grep for file` совершенно законны, и отказ на них был бы ложным - причём на
# вводе, который пишут постоянно.
BLOCKED_KEYWORDS = frozenset(
    {"for", "while", "until", "do", "done", "if", "then", "elif",
     "else", "fi", "case", "esac", "select", "function", "time", "coproc"}
)

_NAME_START = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ_")
_NAME_BODY = _NAME_START | frozenset("0123456789")
_BLANK = frozenset(" \t")


def normalize_newlines(text: str) -> str:
    """§2.2: \\r\\n и одиночный \\r приводятся к \\n ДО разбора.

    Именно до, а не в разборе: иначе правило пришлось бы помнить в каждом
    месте - продолжение строки, конец аргумента, разделитель, - и забудется
    оно ровно в одном, а вылезет там, где искать не станут.

    Цена, записанная в справку: настоящий возврат каретки внутри кавычек
    написать нельзя.
    """
    return text.replace("\r\n", "\n").replace("\r", "\n")


# --- лексер ---------------------------------------------------------------


class Lexer:
    def __init__(self, text: str, limits: Limits | None = None) -> None:
        self.limits = limits or Limits()
        if len(text) > self.limits.max_input:
            raise LexError(
                MessageId.LIMIT_INPUT_LENGTH,
                Pos(1, 1),
                limit=self.limits.max_input,
            )
        self.src = normalize_newlines(text)
        self.i = 0
        self.line = 1
        self.col = 1

    # -- низкий уровень ----------------------------------------------------

    def _pos(self) -> Pos:
        return Pos(self.line, self.col)

    def _peek(self, ahead: int = 0) -> str:
        j = self.i + ahead
        return self.src[j] if j < len(self.src) else ""

    def _advance(self) -> str:
        ch = self.src[self.i]
        self.i += 1
        if ch == "\n":
            self.line += 1
            self.col = 1
        else:
            self.col += 1
        return ch

    def _at_end(self) -> bool:
        return self.i >= len(self.src)

    # -- верхний уровень ---------------------------------------------------

    def tokenize(self) -> list[Token]:
        tokens = self._run(depth=0, stop_at_paren=False)
        return tokens

    def _run(self, depth: int, stop_at_paren: bool) -> list[Token]:
        tokens: list[Token] = []
        while True:
            self._skip_blanks_and_continuations()
            if self._at_end():
                break
            ch = self._peek()
            if stop_at_paren and ch == ")":
                break
            op = self._try_operator()
            if op is not None:
                tokens.append(op)
                continue
            tokens.append(self._read_word(depth))
        return tokens

    def _skip_blanks_and_continuations(self) -> None:
        """Пробелы, табы и продолжение строки обратным слэшем.

        РЕШЕНИЕ 1. §2.2 говорит "обратный слэш в конце строки - продолжение",
        а §2.3 держит перенос строки в списке экранируемых, из чего следовало бы
        `\\<перенос>` = литеральный перенос. Эти два места расходятся.
        Принято §2.2: сочетание "слэш + перенос" - продолжение строки, оба
        символа исчезают. §2.2 конкретнее и описывает ровно этот случай.
        """
        while not self._at_end():
            ch = self._peek()
            if ch in _BLANK:
                self._advance()
            elif ch == "\\" and self._peek(1) == "\n":
                self._advance()
                self._advance()
            elif ch == "\\" and self._peek(1) == "":
                pos = self._pos()
                raise LexError(MessageId.TRAILING_CONTINUATION, pos)
            else:
                return

    # -- операторы ---------------------------------------------------------

    def _try_operator(self) -> Token | None:
        pos = self._pos()
        ch = self._peek()

        if ch == "\n":
            self._advance()
            return Token(TokenKind.NEWLINE, pos)
        if ch == ";":
            self._advance()
            return Token(TokenKind.SEMI, pos)
        if ch == "`":
            raise LexError(MessageId.BLOCKED_BACKTICK, pos)
        if ch in "()":
            raise LexError(MessageId.BLOCKED_SUBSHELL, pos)
        if ch in "{}" and self._peek(1) in ("", " ", "\t", "\n", ";"):
            # Отдельно стоящая скобка - группировка. Разбирать её как имя
            # команды нельзя: имени `{` в словаре нет, и модель получила бы
            # "команда недоступна" - отказ, из которого следует искать команду
            # с таким именем. Это провал проверки §9.4, а не безопасности.
            raise LexError(MessageId.BLOCKED_BRACE_GROUP, pos)
        if ch == "|":
            self._advance()
            if self._peek() == "|":
                self._advance()
                return Token(TokenKind.OR_IF, pos)
            return Token(TokenKind.PIPE, pos)
        if ch == "&":
            self._advance()
            nxt = self._peek()
            if nxt == "&":
                self._advance()
                return Token(TokenKind.AND_IF, pos)
            if nxt == ">":
                self._advance()
                return Token(TokenKind.ALL_OUT, pos)
            raise LexError(MessageId.BLOCKED_BACKGROUND, pos)
        if ch == ">":
            self._advance()
            if self._peek() == ">":
                self._advance()
                return Token(TokenKind.REDIR_APPEND, pos)
            return Token(TokenKind.REDIR_OUT, pos)
        if ch == "<":
            self._advance()
            if self._peek() == "<":
                raise LexError(MessageId.BLOCKED_HEREDOC, pos)
            if self._peek() == "(":
                raise LexError(MessageId.BLOCKED_PROCESS_SUBSTITUTION, pos)
            return Token(TokenKind.REDIR_IN, pos)

        # Дескриптор перед стрелкой: только цифра, вплотную, и только 1 или 2.
        if ch.isdigit() and self._peek(1) in (">", ""):
            if self._peek(1) == ">":
                return self._read_descriptor_redirect(pos)
        return None

    def _read_descriptor_redirect(self, pos: Pos) -> Token:
        digit = self._advance()
        self._advance()  # '>'
        if digit == "1":
            if self._peek() == ">":
                self._advance()
                return Token(TokenKind.REDIR_APPEND, pos)
            return Token(TokenKind.REDIR_OUT, pos)
        if digit != "2":
            raise LexError(MessageId.UNSUPPORTED_DESCRIPTOR, pos, descriptor=digit)
        if self._peek() == ">":
            self._advance()
            return Token(TokenKind.ERR_APPEND, pos)
        if self._peek() == "&" and self._peek(1) == "1":
            self._advance()
            self._advance()
            return Token(TokenKind.ERR_TO_OUT, pos)
        return Token(TokenKind.ERR_OUT, pos)

    # -- слово -------------------------------------------------------------

    def _read_word(self, depth: int) -> Token:
        start = self._pos()
        segments: list[Segment] = []
        buf: list[str] = []
        buf_quoted = False
        length = 0

        def flush() -> None:
            nonlocal buf, buf_quoted
            if buf:
                segments.append(Literal("".join(buf), buf_quoted))
                buf = []
                buf_quoted = False

        def push(text: str, quoted: bool) -> None:
            nonlocal buf, buf_quoted, length
            length += len(text)
            if length > self.limits.max_word:
                raise LexError(
                    MessageId.LIMIT_WORD_LENGTH,
                    start,
                    limit=self.limits.max_word,
                )
            if buf and buf_quoted != quoted:
                flush()
            buf.append(text)
            buf_quoted = quoted

        saw_quotes = False
        first = True
        while not self._at_end():
            ch = self._peek()

            if ch in _BLANK or ch == "\n":
                break
            if ch in "|&;<>":
                break
            if ch == ")":
                break
            if ch == "(" and not segments and not buf:
                break
            if ch == "`":
                raise LexError(MessageId.BLOCKED_BACKTICK, self._pos())

            if first and ch == "~":
                # РЕШЕНИЕ 2. §2.10 перечисляет тильду среди отсутствующего, но
                # не говорит, чем она становится. Литералом её оставлять нельзя:
                # путь уехал бы в команду целым и не нашёлся, а модель искала бы
                # причину в файловой системе. Отказ с готовой заменой честнее.
                raise LexError(MessageId.BLOCKED_TILDE, self._pos())
            first = False

            if ch == "\\":
                self._advance()
                if self._at_end():
                    raise LexError(MessageId.TRAILING_CONTINUATION, self._pos())
                nxt = self._advance()
                if nxt == "\n":
                    continue  # продолжение строки внутри слова
                if nxt in ESCAPABLE:
                    push(nxt, quoted=True)
                else:
                    # §2.3: перед любым другим символом слэш - обычный символ.
                    # Поэтому C:\Users\ivan\file.txt доезжает целым.
                    push("\\", quoted=False)
                    push(nxt, quoted=False)
                continue

            if ch == "'":
                self._advance()
                saw_quotes = True
                self._read_single_quoted(push)
                continue

            if ch == '"':
                self._advance()
                saw_quotes = True
                flush()
                self._read_double_quoted(segments, push, flush, depth)
                continue

            if ch == "$":
                seg = self._read_dollar(depth, in_double_quotes=False)
                if seg is None:
                    push("$", quoted=False)
                    continue
                flush()
                segments.append(seg)
                continue

            if ch == "{":
                if self._looks_like_brace_expansion():
                    raise LexError(MessageId.BLOCKED_BRACE_EXPANSION, self._pos())
                push(self._advance(), quoted=False)
                continue

            push(self._advance(), quoted=False)

        flush()
        if not segments and saw_quotes:
            # ⚠ Пустые кавычки - это АРГУМЕНТ, пустая строка, а не отсутствие
            # аргумента. Без этого сегмента слово исчезало целиком, и
            # `grep -c "" файл` превращался в `grep -c файл`: шаблоном
            # становилось имя файла, а ответом - молчаливый ноль.
            segments.append(Literal("", quoted=True))
        return Token(TokenKind.WORD, start, segments)

    def _looks_like_brace_expansion(self) -> bool:
        j = self.i + 1
        depth = 0
        while j < len(self.src):
            c = self.src[j]
            if c in " \t\n":
                return False
            if c == "{":
                depth += 1
            elif c == "}":
                if depth == 0:
                    return False
                depth -= 1
            elif c == "," and depth == 0:
                return True
            j += 1
        return False

    def _read_single_quoted(self, push) -> None:
        """РЕШЕНИЕ 3. Внутри одинарных кавычек экранирования НЕТ вовсе.

        ТЗ говорит, что список экранируемых закрыт (§2.3), но не говорит, где
        он действует. Взято поведение настоящей оболочки: одинарные кавычки
        буквальны целиком. Иначе '\\' и 'C:\\path' перестали бы работать - а
        §2.3 заведён ровно ради того, чтобы такие пути доезжали целыми.
        """
        opened = Pos(self.line, self.col - 1)
        while True:
            if self._at_end():
                raise LexError(MessageId.UNTERMINATED_QUOTE, opened, quote="'")
            ch = self._advance()
            if ch == "'":
                return
            push(ch, quoted=True)

    def _read_double_quoted(self, segments, push, flush, depth: int) -> None:
        """Двойные кавычки: переменные подставляются, шаблоны нет (§2.4).

        РЕШЕНИЕ 4. Список экранируемых внутри двойных кавычек - тот же самый
        закрытый список §2.3, без сокращения. В настоящей оболочке он здесь
        сужается, но ТЗ даёт один список и говорит, что он одинаков; заводить
        второй означало бы правило, которое надо помнить дважды. Цена: `\\|`
        внутри кавычек даёт |, тогда как в оболочке дало бы \\| - расхождение
        безвредное, потому что результат совпадает с намерением пишущего.
        """
        opened = Pos(self.line, self.col - 1)
        while True:
            if self._at_end():
                raise LexError(MessageId.UNTERMINATED_QUOTE, opened, quote='"')
            ch = self._peek()
            if ch == '"':
                self._advance()
                flush()
                return
            if ch == "\\":
                self._advance()
                if self._at_end():
                    raise LexError(MessageId.UNTERMINATED_QUOTE, opened, quote='"')
                nxt = self._advance()
                if nxt == "\n":
                    continue
                if nxt in ESCAPABLE:
                    push(nxt, quoted=True)
                else:
                    push("\\", quoted=True)
                    push(nxt, quoted=True)
                continue
            if ch == "$":
                seg = self._read_dollar(depth, in_double_quotes=True)
                if seg is None:
                    push("$", quoted=True)
                    continue
                flush()
                segments.append(seg)
                continue
            push(self._advance(), quoted=True)

    # -- $ -----------------------------------------------------------------

    def _read_dollar(self, depth: int, in_double_quotes: bool) -> Segment | None:
        pos = self._pos()
        self._advance()  # '$'
        ch = self._peek()

        if ch == "(":
            # ⚠ `$((` - арифметика, а не подстановка команды и не группировка.
            # Без этой развилки все три получали один текст, и для двух он вёл
            # не туда.
            if self._peek(1) == "(":
                raise LexError(MessageId.BLOCKED_ARITHMETIC, pos)
            return self._read_substitution(depth, in_double_quotes, pos)
        if ch == "{":
            return self._read_braced_variable(in_double_quotes, pos)
        if ch == "?":
            self._advance()
            return Variable("?", False, in_double_quotes, pos)
        if ch in _NAME_START:
            name = []
            while self._peek() in _NAME_BODY and not self._at_end():
                name.append(self._advance())
            return Variable("".join(name), False, in_double_quotes, pos)
        # ⚠ `$`, за которым НЕ МОЖЕТ начинаться имя, - обычный символ, как в
        # настоящей оболочке. Прежде здесь был отказ, и `sed "s/$/</"` -
        # обычная замена в конце строки - его получал: `$` перед `/` считался
        # испорченной переменной.
        #
        # Проверять надо «может ли начаться имя», а не перечислять, где `$`
        # безобиден: перечисление всегда окажется неполным, и отказ вылезет на
        # очередном не учтённом символе.
        return None

    def _read_braced_variable(self, in_double_quotes: bool, pos: Pos) -> Variable:
        self._advance()  # '{'
        name: list[str] = []
        while True:
            if self._at_end():
                raise LexError(MessageId.BAD_VARIABLE_NAME, pos)
            ch = self._peek()
            if ch == "}":
                self._advance()
                break
            if ch in ":-+#?%/^,":
                raise LexError(MessageId.BLOCKED_PARAM_DEFAULT, pos)
            name.append(self._advance())
        text = "".join(name)
        if not text or text[0] not in _NAME_START or any(
            c not in _NAME_BODY for c in text
        ):
            raise LexError(MessageId.BAD_VARIABLE_NAME, pos)
        return Variable(text, True, in_double_quotes, pos)

    def _read_substitution(
        self, depth: int, in_double_quotes: bool, pos: Pos
    ) -> Substitution:
        if depth + 1 > self.limits.max_depth:
            raise LexError(
                MessageId.LIMIT_NESTING_DEPTH, pos, limit=self.limits.max_depth
            )
        self._advance()  # '('
        inner = self._run(depth=depth + 1, stop_at_paren=True)
        if self._at_end():
            raise LexError(MessageId.UNTERMINATED_SUBSTITUTION, pos)
        self._advance()  # ')'
        return Substitution(inner, in_double_quotes, pos)


def tokenize(text: str, limits: Limits | None = None) -> list[Token]:
    """Разобрать строку на лексемы. Без побочных действий (§5)."""
    return Lexer(text, limits).tokenize()
