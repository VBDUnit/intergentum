# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)

"""
Лексер (слой 3): режет исходный текст на токены.

Особенности:
  - Блоки задаются ОТСТУПАМИ. Лексер сам следит за отступами и вставляет служебные токены
    INDENT / DEDENT, чтобы парсер видел границы блоков. Отступы — пробелами ИЛИ табами;
    кривое смешение (несогласованные отступы) — ошибка.
  - Внутри скобок () [] {} переводы строк не считаются (неявный перенос). Обратная косая `\\`
    в конце строки склеивает строки (явный перенос). Пустые строки и строки-только-с-
    комментарием на отступы не влияют. Комментарий — от `#` до конца строки.
  - Строки: одинарные/двойные, тройные (многострочные), сырые `r"..."`, f-строки `f"..."`,
    байты `b"..."` / `rb"..."`. f-строка выдаётся как FSTRING с СЫРЫМ шаблоном между
    кавычками — разбор `{…}` делает парсер.
  - Числа: десятичные, 0x/0o/0b, с разделителями `_`, дробные с экспонентой. Комплексных нет.

Стресс на опасность списывается за КАЖДЫЙ символ (при сдвиге курсора) и за КАЖДЫЙ токен.
Поэтому гигантский исходник или чудовищно длинный токен исчерпывают серотонин, а не память/время.
"""

import unicodedata

from .tokens import Tok, Token, KEYWORDS, _FStringToken
from ..errors import TyphonError, ErrorKind, Position
from ..values.DANGER_parse_numbers import parse_int_digits, parse_float_text

# Порог гейта по длине идентификатора, подобран по типичным объёмам с запасом: типично 3-15
# символов, сгенерированное имя — до ~200. Порог 12 бит (4096) выше любого честного имени.
_ИМЯ_БИТ = 12

_DIGITS = "0123456789"

# Операторы и пунктуация. Сортируем по длине (длинные сперва) — жадное совпадение.
_OPERATORS = sorted([
    "**=", "//=", ">>=", "<<=",
    "**", "//", "<<", ">>", "<=", ">=", "==", "!=", ":=",
    "+=", "-=", "*=", "/=", "%=", "&=", "|=", "^=",
    "+", "-", "*", "/", "%", "&", "|", "^", "~",
    "<", ">", "=", "(", ")", "[", "]", "{", "}",
    ",", ":", ".", ";",
], key=len, reverse=True)

_OPEN = {"(": ")", "[": "]", "{": "}"}
_CLOSE = {")": "(", "]": "[", "}": "{"}

_STR_PREFIXES = {"r", "f", "rf", "fr", "b", "rb", "br"}

_SIMPLE_ESCAPES = {
    "n": "\n", "t": "\t", "r": "\r", "\\": "\\", "'": "'", '"': '"',
    "a": "\a", "b": "\b", "f": "\f", "v": "\v",
}


def tokenize(serotonin, source):
    """Разобрать исходный текст в список токенов. Стресс за каждый символ и токен."""
    return _Lexer(serotonin, source).run()


class _Lexer:

    def __init__(self, serotonin, source):
        if not isinstance(source, str):
            raise TyphonError(ErrorKind.INTERNAL, "source code must be a string", debug="лексеру нужен текст (str)")
        self.serotonin = serotonin
        # универсальные переводы строк: \r\n и одиночный \r -> \n (важно для Windows-исходников)
        self.s = source.replace("\r\n", "\n").replace("\r", "\n")
        self.n = len(self.s)
        self.i = 0
        self.line = 1
        self.col = 1
        self.tokens = []
        self.indents = [""]       # стек строк-отступов; "" — нулевой уровень
        self.bracket = 0          # глубина открытых () [] {}
        self.bracket_stack = []   # (символ-открывашка, позиция)

    # ───────── низкоуровневое чтение (с стрессом) ─────────

    def _pos(self):
        return Position(self.line, self.col)

    def _peek(self, k=0):
        j = self.i + k
        return self.s[j] if j < self.n else ""

    def _peek_in(self, chars, k=0):
        c = self._peek(k)
        return c != "" and c in chars

    def _advance(self):
        self.serotonin.stress(1)            # стресс за символ
        c = self.s[self.i]
        self.i += 1
        if c == "\n":
            self.line += 1
            self.col = 1
        else:
            self.col += 1
        return c

    def _emit(self, type_, value, position, *, body_pos=None):
        self.serotonin.stress(1)            # стресс за токен
        token = (Token(type_, value, position) if body_pos is None
                 else _FStringToken(type_, value, position, body_pos))
        self.tokens.append(token)

    def _error(self, message, position=None):
        raise TyphonError(ErrorKind.SYNTAX, message, position or self._pos(), guest_type="SyntaxError")

    # ───────── основной цикл ─────────

    def run(self):
        at_line_start = True
        while self.i < self.n:
            if at_line_start and self.bracket == 0:
                if self._handle_indent():
                    continue            # пустая/комментарная строка — остаёмся в начале строки
                at_line_start = False
                continue
            c = self._peek()
            if c == "\n":
                self._advance()
                if self.bracket > 0:
                    continue            # неявный перенос внутри скобок — без NEWLINE
                self._emit(Tok.NEWLINE, None, self._pos())
                at_line_start = True
                continue
            if c in " \t":
                self._advance()         # пробел между токенами
                continue
            if c == "#":
                self._skip_comment()
                continue
            if c == "\\" and self._peek(1) == "\n":
                self._advance(); self._advance()   # явный перенос строки
                continue
            self._read_token()
        self._finish()
        return self.tokens

    def _skip_comment(self):
        while self._peek() not in ("", "\n"):
            self._advance()

    def _handle_indent(self):
        """Обработать отступ в начале физической строки. Вернуть True, если строка
        пустая/только-комментарий (её пропускаем без INDENT/DEDENT)."""
        ws = []
        while self._peek() in (" ", "\t"):
            ws.append(self._advance())
        ws = "".join(ws)
        nxt = self._peek()
        if nxt == "" or nxt == "\n" or nxt == "#":
            if nxt == "#":
                self._skip_comment()
            if self._peek() == "\n":
                self._advance()
            return True
        top = self.indents[-1]
        if ws == top:
            return False
        if ws.startswith(top):
            self.indents.append(ws)
            self._emit(Tok.INDENT, None, self._pos())
            return False
        if top.startswith(ws):
            while self.indents and self.indents[-1] != ws:
                self.indents.pop()
                self._emit(Tok.DEDENT, None, self._pos())
            if not self.indents or self.indents[-1] != ws:
                self._error("unindent does not match any outer indentation level")
            return False
        self._error("inconsistent use of tabs and spaces in indentation")

    def _finish(self):
        if self.tokens and self.tokens[-1].type not in (Tok.NEWLINE, Tok.INDENT, Tok.DEDENT):
            self._emit(Tok.NEWLINE, None, self._pos())
        if self.bracket > 0:
            op, pos = self.bracket_stack[-1]
            self._error("'%s' was never closed" % op, pos)
        while len(self.indents) > 1:
            self.indents.pop()
            self._emit(Tok.DEDENT, None, self._pos())
        self._emit(Tok.ENDMARKER, None, self._pos())

    # ───────── чтение токенов ─────────

    def _read_token(self):
        start = self._pos()
        c = self._peek()
        if c.isalpha() or c == "_":
            self._read_name_or_string(start)
        elif c in "'\"":
            self._read_string(False, False, False, start)
        elif c in _DIGITS or (c == "." and self._peek_in(_DIGITS, 1)):
            self._read_number(start)
        else:
            self._read_operator(start)

    def _read_name_or_string(self, start):
        chars = []
        while True:
            c = self._peek()
            if c.isalnum() or c == "_":
                chars.append(self._advance())
            else:
                break
        name = "".join(chars)
        low = name.lower()
        if low in _STR_PREFIXES and self._peek() in ("'", '"'):
            self._read_string("r" in low, "f" in low, "b" in low, start)
            return
        self._emit(Tok.NAME, name, start)

    def _read_operator(self, start):
        for op in _OPERATORS:
            if self.s.startswith(op, self.i):
                for _ in range(len(op)):
                    self._advance()
                if op in _OPEN:
                    self.bracket += 1
                    self.bracket_stack.append((op, start))
                elif op in _CLOSE:
                    if self.bracket == 0:
                        self._error("unmatched '%s'" % op, start)
                    open_op, _op = self.bracket_stack.pop()
                    if _OPEN[open_op] != op:
                        self._error("opening parenthesis '%s' does not match closing parenthesis '%s'" % (open_op, op), start)
                    self.bracket -= 1
                self._emit(Tok.OP, op, start)
                return
        if self._peek() == "@":
            # Декоратор падал ещё в лексере: `@` не входит в набор операторов, и наружу шло
            # «неожиданный символ '@'». Формально верно, по смыслу бесполезно — языковая
            # модель пишет декораторы рефлекторно и должна получить объяснение, а не отчёт
            # о неизвестном символе. Ловим здесь, потому что до парсера дело не доходит.
            # Расхождение с Python, а не синтаксическая ошибка: `@dec` — правильный
            # питоновский код. Вид и признак те же, что у парсера; текст держится единого
            # устройства (что нет, почему, чем заменить, плюс общая приписка).
            from .parser import _ЭТО_НЕ_PYTHON, _ДЕКОРАТОР
            raise TyphonError(
                ErrorKind.PYTHON_MISMATCH,
                # `@` в Python — И декоратор, И матричное умножение (PEP 465). Текст
                # называет оба: сказав только про декораторы, мы сбили бы с толку того, кто
                # написал `a @ b` над матрицами — он бы не понял, при чём тут обёртки.
                "`@`: %s. There is also no matrix multiplication operator -- `@` between "
                "values does not work either. %s" % (_ДЕКОРАТОР[1], _ЭТО_НЕ_PYTHON),
                start or self._pos(), mismatch=_ДЕКОРАТОР[0])
        self._error("invalid character %r" % self._peek(), start)

    # ───────── числа ─────────

    def _validate_underscores(self, raw, digitset, start):
        for k, ch in enumerate(raw):
            if ch == "_":
                prev = raw[k - 1].lower() if k > 0 else ""
                nxt = raw[k + 1].lower() if k + 1 < len(raw) else ""
                if prev == "" or nxt == "" or prev not in digitset or nxt not in digitset:
                    self._error("invalid decimal literal", start)

    def _read_number(self, start):
        if self._peek() == "0" and self._peek_in("xXoObB", 1):
            self._advance()                      # '0'
            base_char = self._advance().lower()  # x/o/b
            base = {"x": 16, "o": 8, "b": 2}[base_char]
            digitset = {16: "0123456789abcdef", 8: "01234567", 2: "01"}[base]
            dig = []
            while True:
                c = self._peek().lower()
                if c != "" and (c in digitset or c == "_"):
                    dig.append(self._advance())
                else:
                    break
            raw = "".join(dig)
            self._validate_underscores(raw, digitset, start)
            clean = raw.replace("_", "")
            if clean == "":
                self._error("invalid literal: no digits after the base prefix", start)
            value = parse_int_digits(self.serotonin, clean, base, start)
            self._emit(Tok.NUMBER, value, start)
            return

        is_float = False
        body = []
        while self._peek_in(_DIGITS) or self._peek() == "_":
            body.append(self._advance())
        if self._peek() == ".":
            is_float = True
            body.append(self._advance())
            while self._peek_in(_DIGITS) or self._peek() == "_":
                body.append(self._advance())
        if self._peek_in("eE"):
            is_float = True
            body.append(self._advance())
            if self._peek_in("+-"):
                body.append(self._advance())
            if not self._peek_in(_DIGITS):
                self._error("invalid decimal literal", start)
            while self._peek_in(_DIGITS) or self._peek() == "_":
                body.append(self._advance())
        raw = "".join(body)
        self._validate_underscores(raw, _DIGITS, start)
        clean = raw.replace("_", "")
        if is_float:
            value = parse_float_text(self.serotonin, clean, start)
        else:
            value = parse_int_digits(self.serotonin, clean, 10, start)
        self._emit(Tok.NUMBER, value, start)

    # ───────── строки ─────────

    def _read_string(self, is_raw, is_f, is_bytes, start):
        quote = self._peek()
        triple = self._peek(1) == quote and self._peek(2) == quote
        self._advance()
        if triple:
            self._advance(); self._advance()
        if is_bytes:
            self._read_bytes_string(quote, triple, is_raw, start)
        elif is_f:
            self._read_fstring_body(quote, triple, is_raw, start)
        else:
            self._read_plain_string(quote, triple, is_raw, start)

    def _at_close(self, quote, triple):
        if self._peek() != quote:
            return False
        if triple:
            return self._peek(1) == quote and self._peek(2) == quote
        return True

    def _consume_close(self, triple):
        self._advance()
        if triple:
            self._advance(); self._advance()

    def _read_plain_string(self, quote, triple, is_raw, start):
        out = []
        while True:
            c = self._peek()
            if c == "":
                self._error("unterminated string literal", start)
            if not triple and c == "\n":
                self._error("unterminated string literal", start)
            if self._at_close(quote, triple):
                self._consume_close(triple)
                break
            if c == "\\":
                self._advance()
                e = self._peek()
                if e == "":
                    self._error("unterminated string literal", start)
                if is_raw:
                    out.append("\\")
                    out.append(self._advance())
                    continue
                self._advance()
                if e == "\n":
                    pass                      # перенос строки внутри строки — склейка
                elif e in "01234567":
                    out.append(chr(self._read_octal_value(e, start)))   # восьмеричный \ooo (1–3 цифры)
                elif e in _SIMPLE_ESCAPES:
                    out.append(_SIMPLE_ESCAPES[e])
                elif e == "x":
                    out.append(self._read_hex(2, start))
                elif e == "u":
                    out.append(self._read_hex(4, start))
                elif e == "U":
                    out.append(self._read_hex(8, start))
                elif e == "N":
                    out.append(self._read_named_escape(start))
                else:
                    out.append("\\")          # неизвестный escape — оставляем как есть
                    out.append(e)
                continue
            out.append(self._advance())
        self._emit(Tok.STRING, "".join(out), start)

    def _read_bytes_string(self, quote, triple, is_raw, start):
        """Литерал байтов b'...'. В исходнике допустим только ASCII (не-ASCII символ — ошибка; байты
        ≥0x80 пишут через \\xHH). Escape'ы: простые и восьмеричные \\ooo (по модулю 256), \\xHH — по
        байтовому значению; \\u/\\U/\\N в байтах НЕ распознаются и остаются буквально (\\<символ>), как
        в Python. Сырой rb'...' хранит слеш буквально. Значение токена — готовые bytes."""
        out = bytearray()
        while True:
            c = self._peek()
            if c == "":
                self._error("unterminated bytes literal", start)
            if not triple and c == "\n":
                self._error("unterminated bytes literal", start)
            if self._at_close(quote, triple):
                self._consume_close(triple)
                break
            if c == "\\":
                self._advance()
                e = self._peek()
                if e == "":
                    self._error("unterminated bytes literal", start)
                if is_raw:
                    out.append(0x5c)                              # сам слеш
                    self._append_ascii_byte(out, self._advance(), start)
                    continue
                self._advance()
                if e == "\n":
                    pass                                          # перенос строки — склейка
                elif e in "01234567":
                    out.append(self._read_octal_value(e, start) & 0xFF)   # \ooo по модулю 256
                elif e in _SIMPLE_ESCAPES:
                    out.append(ord(_SIMPLE_ESCAPES[e]))           # значения таблицы — ASCII (один байт)
                elif e == "x":
                    out.append(self._read_hex_byte(start))
                else:
                    out.append(0x5c)                              # неизвестный escape (вкл. \u \U \N) —
                    self._append_ascii_byte(out, e, start)        # буквально \<символ>, как в Python-байтах
                continue
            self._append_ascii_byte(out, self._advance(), start)
        self._emit(Tok.BYTES, bytes(out), start)

    def _append_ascii_byte(self, out, ch, start):
        """Добавить один символ исходника в байты. Только ASCII (<0x80); не-ASCII в литерале байтов —
        ошибка (как в Python 3: b'я' недопустимо, такие байты пишут через \\xHH)."""
        if ord(ch) > 0x7f:
            self._error("bytes can only contain ASCII literal characters (use \\xHH)", start)
        out.append(ord(ch))

    def _read_hex_byte(self, start):
        """\\xHH в байтах: ровно две шестнадцатеричные цифры → байт-число 0..255."""
        digits = []
        for _ in range(2):
            ch = self._peek()
            if ch == "" or ch.lower() not in "0123456789abcdef":
                self._error("truncated \\xXX escape", start)
            digits.append(self._advance())
        return parse_int_digits(self.serotonin, "".join(digits), 16, start)

    def _read_hex(self, count, start):
        digits = []
        for _ in range(count):
            c = self._peek()
            if c == "" or c.lower() not in "0123456789abcdef":
                self._error("truncated \\xXX escape", start)
            digits.append(self._advance())
        code = parse_int_digits(self.serotonin, "".join(digits), 16, start)
        try:
            return chr(code)
        except (ValueError, OverflowError):
            self._error("illegal Unicode character", start)

    def _read_octal_value(self, first, start):
        """Восьмеричный escape \\ooo: первая цифра уже прочитана, добираем ещё до двух (всего 1–3).
        Возвращает код-число по основанию 8 (\\777 = 511). Строка делает chr(код); байты берут код & 0xFF."""
        digits = [first]
        while len(digits) < 3 and self._peek() in "01234567":
            digits.append(self._advance())
        return parse_int_digits(self.serotonin, "".join(digits), 8, start)

    def _read_named_escape(self, start):
        """\\N{ИМЯ} → символ по имени Юникода (unicodedata.lookup). Голый \\N (без «{») — неизвестный
        escape: оставляем буквально \\N (как любой неопознанный). Кавычка «N» уже прочитана."""
        if self._peek() != "{":
            return "\\N"
        self._advance()                                  # «{»
        name = []
        while self._peek() not in ("}", "", "\n"):
            name.append(self._advance())
        if self._peek() != "}":
            self._error("malformed \\N character escape", start)
        self._advance()                                  # «}»
        text = "".join(name)
        # Пол и длина — разные страхи, два списания.
        self.serotonin.stress(1)                         # пол: плата за сам шаг
        self.serotonin.stress_magnitude(len(text), _ИМЯ_БИТ)   # гейт по длине имени
        self.serotonin.stress(len(text))                 # плата за работу ∝ длине имени
        try:
            return unicodedata.lookup(text)
        except KeyError:
            self._error("unknown Unicode character name: %r" % text, start)

    def _read_fstring_body(self, quote, triple, is_raw, start):
        """f-строка: захватываем СЫРОЙ шаблон между кавычками, отслеживая `{…}`, `{{`/`}}`
        и вложенные скобки/строки внутри подстановок, чтобы правильно найти конец. Разбор
        самих выражений `{…}` — задача парсера (слой 4)."""
        body_pos = self._pos()
        out = []
        while True:
            c = self._peek()
            if c == "":
                self._error("unterminated f-string literal", start)
            if not triple and c == "\n":
                self._error("unterminated f-string literal", start)
            if self._at_close(quote, triple):
                self._consume_close(triple)
                break
            if c == "{":
                if self._peek(1) == "{":
                    out.append(self._advance()); out.append(self._advance())
                    continue
                out.append(self._advance())              # '{'
                self._capture_fstring_expr(out, triple, start)
                continue
            if c == "}":
                if self._peek(1) == "}":
                    out.append(self._advance()); out.append(self._advance())
                    continue
                self._error("f-string: single '}' is not allowed", self._pos())
            if c == "\\" and not is_raw:
                out.append(self._advance())              # сохраняем escape сырым — слой 4 разберёт
                if self._peek() == "":
                    self._error("unterminated f-string literal", start)
                out.append(self._advance())
                continue
            out.append(self._advance())
        # Позиция тела нужна для координат ошибок внутри подстановки.
        # Флаг сырой строки определяет, раскрывать ли escape в литеральных
        # кусках, решает парсер (слой 4). Для сырой строки (rf"…") он их НЕ раскрывает.
        self._emit(Tok.FSTRING, (is_raw, "".join(out)), start, body_pos=body_pos)

    def _capture_fstring_expr(self, out, triple, start):
        """Захватить подстановку `{…}` целиком (включая закрывающую `}`), отслеживая
        вложенные скобки и строковые литералы внутри выражения."""
        depth = 1
        while True:
            c = self._peek()
            if c == "":
                self._error("f-string: expecting '}'", start)
            if not triple and c == "\n":
                self._error("f-string: expecting '}'", start)
            if c in "([{":
                depth += 1
                out.append(self._advance())
                continue
            if c in ")]}":
                if c == "}":
                    depth -= 1
                    out.append(self._advance())
                    if depth == 0:
                        return
                    continue
                depth -= 1
                out.append(self._advance())
                continue
            if c in "'\"":
                self._capture_inner_string(out, start)
                continue
            out.append(self._advance())

    def _capture_inner_string(self, out, start):
        """Захватить строковый литерал внутри подстановки f-строки целиком (чтобы кавычки/
        скобки в нём не сбили подсчёт глубины)."""
        quote = self._peek()
        triple = self._peek(1) == quote and self._peek(2) == quote
        out.append(self._advance())
        if triple:
            out.append(self._advance()); out.append(self._advance())
        while True:
            c = self._peek()
            if c == "":
                self._error("f-string: unterminated string", start)
            if not triple and c == "\n":
                self._error("f-string: unterminated string", start)
            if c == "\\":
                out.append(self._advance())
                if self._peek() == "":
                    self._error("f-string: unterminated string", start)
                out.append(self._advance())
                continue
            if self._at_close(quote, triple):
                out.append(self._advance())
                if triple:
                    out.append(self._advance()); out.append(self._advance())
                return
            out.append(self._advance())
