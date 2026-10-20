# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)

"""
Слой 7 — парсер регекс-паттерна (фаза A, совместимость с `re`).

Рекурсивный спуск ПРЯМО ПО СИМВОЛАМ (лексера нет — регекс контекстно-зависим). Грамматика по
убыванию приоритета:

    alternation := concat ('|' concat)*
    concat      := repeat*
    repeat      := atom quantifier?          quantifier ∈ * + ? {n,m}, с необяз. '?' (ленивый)
    atom        := group | class | '.' | anchor | escape | literal

Группы: `(...)` захват, `(?:...)` без захвата, `(?P<name>...)` именованная, `(?>...)` атомарная,
`(?=)`/`(?!)` lookahead, `(?<=)`/`(?<!)` lookbehind. Кванторы `* + ? {n,m}` — жадные, ленивые (суффикс
`?`) и притяжательные (суффикс `+`). Классы `[...]`/`[^...]` с диапазонами `a-z`, сокращениями
`\\d\\w\\s`, экранировками. Якоря `^ $ \\b \\B \\A \\Z`. Обратные ссылки `\\1`, `(?P=name)`.

Серотонин стадии 1: за КАЖДЫЙ съеденный символ — 1 (в `_advance`); за вход в группу/lookaround —
depth_cost(глубина) (кап вложенности + защита собственной рекурсии: depth_cost взрывается раньше
потолка стека Python). Ошибки — TyphonError(SYNTAX, …, Position(1, столбец)).
"""

from ..errors import TyphonError, ErrorKind, Position
from ..config import depth_cost
from .ast_nodes import (
    Literal, AnyChar, CharClass, Anchor, Backref, Call, Keep,
    Empty, Concat, Alternate, Repeat, Group, Lookaround, Atomic, Conditional, Scoped, Define,
)
import unicodedata

_DIGITS = "0123456789"
_OCTDIGITS = frozenset("01234567")
_HEXDIGITS = frozenset("0123456789abcdefABCDEF")
_SHORTHANDS = "dwsDWS"
_QUANT_START = "*+?"
_FLAG_LETTERS = "imsxaLu"        # буквы флагов в (?…)/(?…:…); поддержаны i/m/s/x, u — no-op, a/L — отказ
_VERBOSE_WS = " \t\n\r\f\v"
# Больше цифр в `{n}` перевести в целое нельзя (предел Python на перевод строки в число); такой
# повтор заведомо абсурден, и ответ — чистая ошибка, а не сбой перевода.
_ЦИФР_ПОВТОРА = 4000
# управляющие экранировки, дающие конкретный символ ('0' и прочие цифры — отдельно: восьмеричный/бэкреф)
_CTRL = {"n": "\n", "t": "\t", "r": "\r", "f": "\f", "v": "\v", "a": "\a"}

# Поддержанные общие категории Юникода для \p{…}/\P{…} (вариант A — чистый stdlib unicodedata.category).
# Однобуквенные — «семейство» (совпадает по первой букве категории), двухбуквенные — точная категория.
# Скрипты/блоки/бинарные свойства (\p{Greek}, \p{IsGreek}, \p{Alphabetic}) НЕ поддержаны → честный отказ.
_UNICODE_CAT_1 = frozenset("LMNPSZC")
_UNICODE_CAT_2 = frozenset((
    "Lu", "Ll", "Lt", "Lm", "Lo", "Mn", "Mc", "Me", "Nd", "Nl", "No",
    "Pc", "Pd", "Ps", "Pe", "Pi", "Pf", "Po", "Sm", "Sc", "Sk", "So",
    "Zs", "Zl", "Zp", "Cc", "Cf", "Cs", "Co", "Cn",
))


def parse(serotonin, pattern, init_flags=frozenset()):
    """Разобрать строку-паттерн в дерево AST. Стресс — посимвольно + depth_cost за вложенность."""
    return parse_with_meta(serotonin, pattern, init_flags)[0]


def parse_with_meta(serotonin, pattern, init_flags=frozenset()):
    """Разобрать и вернуть (корень, число_групп, имена_групп, глобальные_флаги). Метаданные о группах
    нужны компилятору (размер массива захватов, разрешение именованных ссылок в номера); глобальные
    флаги матчинга {i,m,s} (из ведущего `(?ims)` И из рантайм-флагов flags=) — начальное состояние
    флагов компилятора. init_flags — буквы {i,m,s,x} от рантайм-флагов (x уже учтён как verbose)."""
    p = _Parser(serotonin, pattern, init_flags)
    root = p.parse()
    return root, p.group_count, p.group_names, frozenset(p.global_flags & set("imsa"))


def _is_ident(ch):
    return ch.isalnum() or ch == "_"


class _Parser:
    def __init__(self, serotonin, pattern, init_flags=frozenset()):
        self.serotonin = serotonin
        self.src = pattern
        self.pos = 0
        self.n = len(pattern)
        self.depth = 0
        self.group_count = 0           # номер последней захватывающей группы
        self.group_names = {}          # имя → номер
        self.open_groups = set()       # номера сейчас ОТКРЫТЫХ групп (для проверки ссылок)
        self.pending_num_conds = []    # номерные условия (ref, поз) — валидируются в конце разбора
        self.verbose = "x" in init_flags     # флаг x: пропускать пробелы/комментарии при разборе
        self.global_flags = set(init_flags)  # начальные флаги: рантайм flags= + ведущий (?ims)

    # ── низкоуровневое ──

    def _eof(self):
        return self.pos >= self.n

    def _peek(self, k=0):
        i = self.pos + k
        return self.src[i] if i < self.n else ""

    def _advance(self):
        ch = self.src[self.pos]
        self.serotonin.stress(1)            # стресс за символ (стадия 1)
        self.pos += 1
        return ch

    def _error(self, message, at=None):
        col = (self.pos if at is None else at) + 1
        raise TyphonError(ErrorKind.SYNTAX, message, Position(1, col))

    def _expect(self, ch, group_start):
        if self._peek() != ch:
            self._error("missing %s, unterminated subpattern" % ch, group_start)
        self._advance()

    def _new_group(self, name):
        self.group_count += 1
        idx = self.group_count
        if name is not None:
            if name in self.group_names:
                self._error("redefinition of group name %s" % name)
            self.group_names[name] = idx
        return idx

    # ── грамматика ──

    def parse(self):
        self._parse_global_flags()                      # ведущий (?ims) — глобально, до тела
        node = self._alternation()
        if not self._eof():
            self._error("invalid character %r" % self._peek())
        for ref, pos in self.pending_num_conds:        # номерные условия — против ИТОГОВОГО числа групп
            self.serotonin.stress(1)                         # сперва стресс, потом проверка
            if ref > self.group_count:
                self._error("invalid group reference %d" % ref, pos)
        return node

    def _skip_verbose(self):
        """В режиме verbose (флаг x) пропустить незначащие пробелы и комментарии `#…` до конца строки.
        Вне класса символов; экранированный пробел `\\ ` сюда не попадает (его разбирает _escape)."""
        if not self.verbose:
            return
        while not self._eof():
            self.serotonin.stress(1)            # самозаряд per-символ verbose-пропуска
            c = self._peek()
            if c in _VERBOSE_WS:
                self._advance()
            elif c == "#":
                while not self._eof() and self._peek() != "\n":
                    self.serotonin.stress(1)    # самозаряд per-символ комментария
                    self._advance()
            else:
                break

    def _read_flag_letters(self):
        """Прочитать буквы флагов; вернуть множество. Поддержка: i/m/s/x/a — да, u — no-op (Unicode по
        умолчанию), L — отказ (локаль не делаем), иное — синтаксическая ошибка."""
        flags = set()
        while self._peek() and self._peek() in _FLAG_LETTERS:
            self.serotonin.stress(1)            # самозаряд per-флаг
            ch = self._advance()
            if ch == "L":
                self._error("the 'L' (locale) flag is restricted")
            if ch != "u":                               # u — Unicode по умолчанию, ничего не меняет
                flags.add(ch)
        return flags

    def _parse_global_flags(self):
        """Ведущая конструкция `(?ims)` (без двоеточия) — глобальные флаги на весь паттерн. Только в
        самом начале (как в Python 3.11+); не в начале — это уже scoped-конструкция или ошибка там."""
        if not (self._peek() == "(" and self._peek(1) == "?"):
            return
        # заглянуть: '(' '?' буквы-флагов ')'  ⇒ глобальные флаги
        k = 2
        while self.pos + k < self.n and self.src[self.pos + k] in _FLAG_LETTERS:
            self.serotonin.stress(1)            # самозаряд: lookahead по индексу НЕ идёт через _advance
            k += 1
        if k == 2 or self.pos + k >= self.n or self.src[self.pos + k] != ")":
            return                                      # не «(?флаги)» — пусть разбирает _special_group
        self._advance(); self._advance()                # '(' '?'
        flags = self._read_flag_letters()
        self._expect(")", self.pos)
        if "x" in flags:
            self.verbose = True
        self.global_flags |= flags

    def _capturing_group(self, name, start):
        # единственное место рождения захватывающей группы: пометить открытой, разобрать тело, закрыть.
        idx = self._new_group(name)
        self.open_groups.add(idx)
        try:
            node = self._alternation()
            self._expect(")", start)
            return Group(True, idx, name, node)
        finally:
            self.open_groups.discard(idx)              # снять отметку «открыта» при выходе

    def _alternation(self):
        branches = [self._concat()]
        while self._peek() == "|":
            self.serotonin.stress(1)            # самозаряд per-ветку (независимо от _advance)
            self._advance()
            branches.append(self._concat())
        if len(branches) == 1:
            return branches[0]
        return Alternate(branches)

    def _concat(self):
        nodes = []
        self._skip_verbose()
        while not self._eof() and self._peek() not in ("|", ")"):
            self.serotonin.stress(1)            # самозаряд per-элемент конкатенации
            nodes.append(self._repeat())
            self._skip_verbose()
        if not nodes:
            return Empty()
        if len(nodes) == 1:
            return nodes[0]
        return Concat(nodes)

    def _repeat(self):
        atom = self._atom()
        self._skip_verbose()                   # в verbose пробел между атомом и квантором незначим
        c = self._peek()
        bounds = None
        if c and c in _QUANT_START:
            self._advance()
            bounds = {"*": (0, None), "+": (1, None), "?": (0, 1)}[c]
        elif c == "{":
            bounds = self._try_braces()        # None → '{' это литерал, не квантор
        if bounds is None:
            return atom
        mode = "greedy"
        nxt = self._peek()
        if nxt == "?":
            self._advance()
            mode = "lazy"
        elif nxt == "+":
            self._advance()
            mode = "possessive"            # `*+`/`++`/`?+`/`{n,m}+` — жадный без отката
        nxt2 = self._peek()
        if nxt2 and (nxt2 in _QUANT_START or (nxt2 == "{" and self._try_braces() is not None)):
            self._error("multiple repeat")
        mn, mx = bounds
        return Repeat(atom, mn, mx, mode)

    def _atom(self):
        c = self._peek()
        if c == "":
            self._error("nothing to repeat")
        if c == "(":
            return self._group()
        if c == "[":
            return self._char_class()
        if c == ".":
            self._advance()
            return AnyChar()
        if c == "^":
            self._advance()
            return Anchor("line_start")
        if c == "$":
            self._advance()
            return Anchor("line_end")
        if c == "\\":
            return self._escape()
        if c in _QUANT_START:
            self._error("nothing to repeat")
        if c == ")":
            self._error("unbalanced parenthesis")
        return Literal(self._advance())        # обычный символ (в т.ч. '{','}' не-кванторы)

    def _group(self):
        start = self.pos
        self._advance()                        # '('
        self.depth += 1
        self.serotonin.stress(depth_cost(self.depth))   # стресс за вложенность
        try:
            if self._peek() == "?":
                self._advance()
                return self._special_group(start)
            return self._capturing_group(None, start)   # обычная захватывающая группа
        finally:
            self.depth -= 1

    def _special_group(self, start):
        c = self._peek()
        if c == ":":
            self._advance()
            node = self._alternation()
            self._expect(")", start)
            return Group(False, 0, None, node)             # незахватывающая
        if c == "=":
            self._advance()
            node = self._alternation()
            self._expect(")", start)
            return Lookaround(False, False, node)          # lookahead +
        if c == "!":
            self._advance()
            node = self._alternation()
            self._expect(")", start)
            return Lookaround(False, True, node)           # lookahead −
        if c == ">":
            self._advance()
            node = self._alternation()
            self._expect(")", start)
            return Atomic(node)                            # атомарная группа (?>...)
        if c == "<":
            self._advance()
            c2 = self._peek()
            if c2 == "=":
                self._advance()
                node = self._alternation()
                self._expect(")", start)
                return Lookaround(True, False, node)       # lookbehind +
            if c2 == "!":
                self._advance()
                node = self._alternation()
                self._expect(")", start)
                return Lookaround(True, True, node)        # lookbehind −
            if c2 and _is_ident(c2):
                name = self._read_name(">")
                return self._capturing_group(name, start)   # (?<имя>...) — именованная (PCRE/.NET/Perl)
            self._error("unknown extension ?<", start)
        if c == "(":
            self._advance()
            return self._conditional(start)                # условная группа (?(id)yes|no)
        if c == "P":
            self._advance()
            c2 = self._peek()
            if c2 == "<":
                self._advance()
                name = self._read_name(">")
                return self._capturing_group(name, start)  # именованная захватывающая
            if c2 == "=":
                self._advance()
                name = self._read_name(")")
                self.serotonin.stress(1)                        # сперва стресс, потом проверка ссылки
                if name not in self.group_names:
                    self._error("unknown group name %s" % name, start)
                if self.group_names[name] in self.open_groups:
                    self._error("cannot refer to an open group: %s" % name, start)
                return Backref(name)                       # именованная обратная ссылка
            if c2 == ">":
                self._advance()
                name = self._read_name(")")
                return Call(name)                          # (?P>имя) — вызов группы по имени
            self._error("unknown extension ?P", start)
        if c == "R":
            self._advance()
            self._expect(")", start)
            return Call(0)                                 # (?R) — рекурсия всего паттерна
        if c == "&":
            self._advance()
            name = self._read_name(")")
            return Call(name)                              # (?&имя) — вызов группы по имени
        if c in _DIGITS:
            num = ""
            while self._peek() and self._peek() in _DIGITS:
                num += self._advance()
            self._expect(")", start)
            if len(num) > 9:                               # больше любого числа групп; int() не нужен
                self._error("invalid group reference %s" % num[:20], start)
            return Call(int(num))                          # (?0)=весь паттерн, (?N)=группа N по номеру
        if c in _FLAG_LETTERS or c == "-":
            return self._scoped_flags(start)               # (?ims:…) / (?i-s:…) / (?-i:…)
        self._error("unknown extension ?%s" % c, start)

    def _scoped_flags(self, start):
        """`(?on-off:тело)` — локальная область флагов. on/off — буквы i/m/s/x; x меняет verbose на
        время разбора тела, i/m/s уходят в узел Scoped для компилятора. Без двоеточия здесь — ошибка
        (глобальные `(?ims)` ловятся только в самом начале паттерна)."""
        on = self._read_flag_letters()
        off = set()
        if self._peek() == "-":
            self._advance()
            off = self._read_flag_letters()
            if not off:
                self._error("missing flag", start)
        if self._peek() != ":":
            self._error("global flags not at the start of the expression; use the scoped form '(?flags:...)' elsewhere", start)
        self._advance()                                    # ':'
        if on & off:
            self._error("bad inline flags: flag turned on and off", start)
        saved_verbose = self.verbose                       # x действует на разбор тела
        if "x" in on:
            self.verbose = True
        if "x" in off:
            self.verbose = False
        try:
            node = self._alternation()
        finally:
            self.verbose = saved_verbose
        self._expect(")", start)
        return Scoped(frozenset(on & set("imsa")), frozenset(off & set("imsa")), node)

    def _conditional(self, start):
        # pos сразу после '(' условия: в '(?(1)yes|no)' это '1'. Читаем условие до ')'.
        cond_pos = self.pos
        chars = []
        while not self._eof() and self._peek() != ")":
            chars.append(self._advance())
        if self._eof():
            self._error("missing ), unterminated name", start)
        self._advance()                                    # ')' условия
        cond = "".join(chars)
        if not cond:
            self._error("missing group name", cond_pos)
        if cond == "DEFINE":
            # не условие, а БЛОК ОПРЕДЕЛЕНИЙ: тело объявляет подшаблоны (для вызова (?&имя)/(?N)),
            # но само не матчится. Разбираем тело как обычную альтернацию до закрывающей ')'.
            body = self._alternation()
            self._expect(")", start)
            return Define(body)
        if cond.isdecimal():
            if len(cond) > 9:                              # больше любого числа групп; int() не нужен
                self._error("invalid group reference %s" % cond[:20], cond_pos)
            ref = int(cond)
            self.serotonin.stress(1)
            self.pending_num_conds.append((ref, cond_pos))  # номер — проверим в конце (вперёд можно)
        elif all(_is_ident(ch) for ch in cond):
            ref = cond
            self.serotonin.stress(1)                             # имя — проверяем сейчас (вперёд нельзя)
            if cond not in self.group_names:
                self._error("unknown group name %s" % cond, cond_pos)
        else:
            self._error("invalid group reference %r" % cond, cond_pos)
        yes = self._concat()
        if self._peek() == "|":
            self._advance()
            no = self._concat()
            if self._peek() == "|":
                self._error("conditional backref with more than two branches", start)
        else:
            no = Empty()
        self._expect(")", start)
        return Conditional(ref, yes, no)

    def _read_name(self, terminator):
        chars = []
        while not self._eof() and self._peek() != terminator:
            self.serotonin.stress(1)            # самозаряд per-символ имени
            ch = self._peek()
            if not _is_ident(ch):
                self._error("character not allowed in group name: %r" % ch)
            chars.append(self._advance())
        if self._eof():
            self._error("missing >, unterminated name")
        self._advance()                        # съесть терминатор
        if not chars:
            self._error("missing group name")
        return "".join(chars)

    def _escape(self):
        self._advance()                        # '\'
        if self._eof():
            self._error("trailing backslash at end of pattern")
        c = self._advance()
        # — сокращения-классы —
        if c in _SHORTHANDS:
            return CharClass(False, [("shorthand", c)])
        if c == "h":                           # горизонтальный пробел
            return CharClass(False, [("shorthand", "h")])
        if c in "pP":
            return CharClass(False, [self._parse_unicode_prop(c == "P")])
        # — якоря нулевой ширины —
        if c == "b":
            return Anchor("word_boundary")
        if c == "B":
            return Anchor("not_word_boundary")
        if c == "A":
            return Anchor("string_start")
        if c in "zZ":
            return Anchor("string_end")
        if c == "G":
            return Anchor("search_start")      # позиция старта поиска
        if c == "m":
            return Anchor("word_start")        # начало слова
        if c == "M":
            return Anchor("word_end")          # конец слова
        if c == "K":
            return Keep()                      # сброс начала совпадения
        if c == "R":
            return self._linebreak()           # перенос строки: \r\n | одиночные
        # — символьные с аргументом —
        if c == "N":
            return Literal(self._read_named_escape())
        if c == "x":
            return Literal(self._read_hex_escape(2))
        if c == "u":
            return Literal(self._read_hex_escape(4))
        # — цифры: бэкреф или восьмеричный —
        if c in _DIGITS:
            return self._digit_escape(c)
        # — управляющие n t r f v a —
        if c in _CTRL:
            return Literal(_CTRL[c])
        # — отложенные / отвергаемые буквы (как regex) —
        if c == "X":
            self._error("\\X (grapheme cluster) is restricted")
        if c == "g":
            self._error("\\g<...> in a pattern is restricted")
        if c.isalpha():                        # незнакомая буква — regex такое отвергает
            self._error("'\\%s' is not an allowed escape here" % c)
        return Literal(c)                      # экранированный неалфанумерик (\. \* \\ …)

    def _read_hex_escape(self, n):
        """Прочитать РОВНО n шестнадцатеричных цифр (\\xNN — 2, \\uNNNN — 4) → символ. Форма \\x{…}
        regex отвергает: '{' не hex → ошибка здесь же."""
        digits = ""
        for _ in range(n):
            ch = self._peek()
            if ch == "" or ch not in _HEXDIGITS:
                self._error("incomplete escape \\%s: %d hex digits required" % ("x" if n == 2 else "u", n))
            digits += self._advance()
        self.serotonin.stress(1)
        return chr(int(digits, 16))

    def _read_named_escape(self):
        """\\N{ИМЯ} → символ по имени Юникода (unicodedata.lookup). Голый \\N отложен (ошибка)."""
        if self._peek() != "{":
            self._error("missing {")
        self._advance()                        # '{'
        name = ""
        while not self._eof() and self._peek() != "}":
            name += self._advance()
        if self._eof():
            self._error("missing }, unterminated name")
        self._advance()                        # '}'
        self.serotonin.stress(1)
        try:
            return unicodedata.lookup(name)
        except KeyError:
            self._error("unknown Unicode character name: %r" % name)

    def _octal(self, first):
        """Восьмеричный: first уже съеден, дочитать до 3 восьмеричных цифр всего → символ."""
        val = first
        while len(val) < 3 and self._peek() in _OCTDIGITS:
            val += self._advance()
        self.serotonin.stress(1)
        return chr(int(val, 8))

    def _digit_escape(self, c):
        """\\+цифра вне класса: ведущий 0 → восьмеричный; иначе 3 восьм. цифры подряд → восьмеричный,
        иначе обратная ссылка (1–2 цифры). Правило в точности как у Python/regex."""
        if c == "0":
            return Literal(self._octal(c))     # \0, \0NN
        if c in _OCTDIGITS and self._peek() in _OCTDIGITS and self._peek(1) in _OCTDIGITS:
            d2 = self._advance(); d3 = self._advance()
            self.serotonin.stress(1)
            return Literal(chr(int(c + d2 + d3, 8)))
        num = c                                # бэкреф: c + не более одной доп. цифры
        if self._peek() and self._peek() in _DIGITS:
            num += self._advance()
        ref = int(num)
        self.serotonin.stress(1)
        if ref > self.group_count:
            self._error("invalid group reference %d" % ref)
        if ref in self.open_groups:
            self._error("cannot refer to an open group %d" % ref)
        return Backref(ref)

    def _linebreak(self):
        """\\R — перенос строки: \\r\\n как ОДНО (приоритетно), либо одиночный из набора. Атомарен (как
        regex): съев \\r\\n, не отматывается к одиночному \\r."""
        crlf = Concat([Literal("\r"), Literal("\n")])
        singles = CharClass(False, [("ch", ch) for ch in "\n\r\x0b\f\x85\u2028\u2029"])
        return Atomic(Alternate([crlf, singles]))

    def _parse_unicode_prop(self, negate):
        """После \\p/\\P: разобрать имя свойства — `{имя}` или однобуквенное `\\pX`. Поддержаны ТОЛЬКО
        общие категории Юникода (вариант A); скрипт/блок/бинарное свойство → честный отказ. `\\p{^имя}`
        — отрицание внутри скобок. Возвращает пункт класса `("prop", имя, negate)`."""
        if self._peek() == "{":
            self._advance()                    # '{'
            name = ""
            while not self._eof() and self._peek() != "}":
                name += self._advance()
            if self._eof():
                self._error("missing }, unterminated property name")
            self._advance()                    # '}'
            if name[:1] == "^":                # \p{^L} — отрицание внутри скобок
                negate = not negate
                name = name[1:]
        else:
            if self._eof():
                self._error("missing property name")
            name = self._advance()             # однобуквенная форма \pL
        self.serotonin.stress(1)
        if name not in _UNICODE_CAT_1 and name not in _UNICODE_CAT_2:
            self._error("Unicode property %r is restricted: only general categories are allowed, e.g. L, Lu, Nd"
                        % name)
        return ("prop", name, negate)

    def _char_class(self):
        start = self.pos
        self._advance()                        # '['
        negated = False
        if self._peek() == "^":
            self._advance()
            negated = True
        items = []
        first = True                           # ']' первым символом — литерал
        while True:
            self.serotonin.stress(1)            # самозаряд per-элемент класса
            if self._eof():
                self._error("unterminated character set", start)
            if self._peek() == "]" and not first:
                self._advance()
                break
            first = False
            lo = self._class_atom()
            # диапазон a-z: '-' не в конце класса и не перед ']'
            if lo[0] == "ch" and self._peek() == "-" and self._peek(1) not in ("]", ""):
                self._advance()                # '-'
                hi = self._class_atom()
                if hi[0] != "ch":
                    self._error("character class escape cannot be a range boundary", start)
                if ord(hi[1]) < ord(lo[1]):
                    self._error("character range out of order", start)
                items.append(("range", lo[1], hi[1]))
            else:
                items.append(lo)
        return CharClass(negated, items)

    def _class_atom(self):
        c = self._advance()
        if c != "\\":
            return ("ch", c)
        if self._eof():
            self._error("trailing backslash in character set")
        e = self._advance()
        if e in _SHORTHANDS:
            return ("shorthand", e)
        if e == "h":                           # горизонтальный пробел допустим в классе
            return ("shorthand", "h")
        if e in "pP":
            return self._parse_unicode_prop(e == "P")
        if e == "b":
            return ("ch", "\b")                # в классе \b — это забой (backspace)
        if e == "N":
            return ("ch", self._read_named_escape())
        if e == "x":
            return ("ch", self._read_hex_escape(2))
        if e == "u":
            return ("ch", self._read_hex_escape(4))
        if e in _OCTDIGITS:                     # в классе цифра — восьмеричный (бэкрефов в классе нет)
            return ("ch", self._octal(e))
        if e in _CTRL:
            return ("ch", _CTRL[e])
        # \R \K \m \M \G \X и незнакомые буквы — внутри класса regex отвергает
        if e == "X":
            self._error("\\X is not allowed in a character set")
        if e.isalpha() or e in _DIGITS:        # буквы-якоря/мусор и цифры 8/9 — отказ, как regex
            self._error("'\\%s' is not an allowed escape in a character set" % e)
        return ("ch", e)                       # экранированный неалфанумерик (\. \] \\ …)

    def _try_braces(self):
        """У '{'. Попытаться разобрать квантор {n}/{n,}/{n,m}/{,m}. Вернуть (min,max) или None
        (тогда '{' — обычный литерал). При успехе СЪЕДАЕТ символы (с стрессом); при неуспехе НЕ
        трогает позицию."""
        i = self.pos + 1                       # за '{'
        lo = []
        while i < self.n and self.src[i] in _DIGITS:
            self.serotonin.stress(1)            # самозаряд: lookahead по индексу НЕ идёт через _advance
            lo.append(self.src[i]); i += 1
        comma = False
        hi = []
        if i < self.n and self.src[i] == ",":
            comma = True
            i += 1
            while i < self.n and self.src[i] in _DIGITS:
                self.serotonin.stress(1)        # самозаряд: lookahead по индексу НЕ идёт через _advance
                hi.append(self.src[i]); i += 1
        if i >= self.n or self.src[i] != "}":
            return None                        # не закрыт '}' → не квантор
        if not lo and not comma:
            return None                        # '{}' — не квантор
        if not lo and not hi:
            return None                        # '{,}' — не квантор
        end = i                                # индекс '}'
        while self.pos <= end:                 # теперь действительно съедаем (с стрессом)
            self._advance()
        if len(lo) > _ЦИФР_ПОВТОРА or len(hi) > _ЦИФР_ПОВТОРА:
            # длиннее предела перевода строки в целое — такого числа повторов не бывает
            self._error("the repetition number is too large")
        mn = int("".join(lo)) if lo else 0
        mx = mn if not comma else (int("".join(hi)) if hi else None)
        if mx is not None and mx < mn:
            self._error("min repeat greater than max repeat")
        return (mn, mx)
