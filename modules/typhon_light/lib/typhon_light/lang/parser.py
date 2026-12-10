# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)

"""
Парсер (слой 4): из токенов строит дерево разбора.

Устройство:
  - Инструкции (`if/elif/else`, `while`, `for…in`, `def`, `return`, `global`, присваивания,
    выражение-как-инструкция) разбираются рекурсивным спуском.
  - Выражения — по таблице приоритетов («сила сцепления» у каждого оператора), один общий
    цикл восхождения вместо лесенки из полутора десятков уровней грамматики. Сюда же —
    цепочки сравнений (`a < b < c`), тернарник (`a if c else b`), морж (`n := v`).
  - Подпрограммы (`def`) есть, только на нулевом уровне. Классов, `lambda`, `with` и
    прочих конструкций Python нет; `def`/`lambda`/`class` и др. не ключевые слова для
    лексера, а на такую конструкцию парсер даёт отказ-расхождение с объяснением
    (см. _ABSENT_CONSTRUCTS).

Стресс на опасность: за КАЖДЫЙ созданный узел (линейно — держит ширину и длину) плюс
ЭКСПОНЕНТА за глубину рекурсии парсера (держит глубину). Плоская цепочка `1+1+…+1`
разбирается циклом восхождения и стоит линейно; настоящая вложенность `(((…)))` уводит в
рекурсию сам парсер и потому облагается экспонентой — серотонин кончается задолго до стены стека.
"""

import unicodedata

from bisect import bisect_right

from . import ast_nodes as ast
from .tokens import Tok, KEYWORDS
from .lexer import tokenize
from ..errors import TyphonError, ErrorKind, Position
from ..config import depth_cost
from ..values.DANGER_parse_numbers import parse_int_digits

# Порог гейта по длине идентификатора — тот же, что в лексере (см. его комментарий).
_ИМЯ_БИТ = 12


# ─── конструкции Python, которых в Typhon нет ───
#
# Все они отсутствуют ПО ПОСТРОЕНИЮ, а не «пока не сделаны»: язык умышленно сужен и
# без побочных эффектов, и именно на этом держится безопасность. Без отдельной обработки
# такая конструкция упала бы с «ожидался конец строки»: парсер видит два имени подряд.
# Читающему (обычно это модель, пишущая код против Typhon) такое сообщение не говорит ничего.
#
# Поэтому на каждое слово — ответ по существу: ЧЕГО нет, ПОЧЕМУ нет и ЧТО делать вместо.
# Слова здесь НЕ являются ключевыми для лексера: `def_count` останется обычным именем, а
# `class = 5` остаётся присваиванием — подсказка срабатывает только там, где слово
# действительно начинает питоновскую конструкцию (см. _looks_like_construct).
# ⚠ ТЕКСТЫ ОТКАЗОВ — ПО-АНГЛИЙСКИ, И ЭТО НЕ ВОПРОС ВКУСА
#
# Их читает языковая модель, а она работает в англоязычном контексте: промпт языка на
# английском, код на английском. Русский отказ посреди этого — инородное тело, и модель
# скорее сочтёт его сбоем окружения, чем указанием.
#
# Задача отказа шире, чем назвать ошибку. Модель НЕ ЗНАЕТ, что попала в урезанный питон:
# она думает, что ошиблась в синтаксисе, и будет искать опечатку. Промпт она могла не
# прочесть; отказ прочтёт обязательно, потому что он мешает ей работать.
#
# Устройство каждого текста:
#     что именно отсутствует и ПОЧЕМУ (отсутствие — решение, а не недоделка)
#     чем это заменить ЗДЕСЬ
#     общая приписка про язык — одна и та же, чтобы её узнавали и не читали заново

# Приписка. Одна на все отказы об отсутствующих конструкциях.
#
# Короткая намеренно: она повторится в каждом отказе, и длинную модель начнёт пролистывать.
#
# Текст намеренно не называет механизм ограничения и не говорит, что перед агентом отдельный
# интерпретатор: только то, что разрешено ровно перечисленное, и где полный список.
_ЭТО_НЕ_PYTHON = ("Only what is listed in your instructions is allowed here; everything else "
                  "is blocked in this environment.")

# ⚠ ПРИЗНАК РАСХОЖДЕНИЯ рядом с текстом, а не отдельной таблицей: иначе они разъедутся при
# первой же правке. Признак устойчив — он попадает в чужие журналы, и переименование ломает
# накопленный хостом опыт агента.
#
# ═══ КОГДА СТАВИТЬ ПОМЕТКУ, А КОГДА ОБЫЧНУЮ ОШИБКУ ═══
#
# Первая формулировка была: «помечаем, если код верен в Python». Она НЕВЕРНА в одну сторону,
# и это выяснилось перебором обрубленных форм.
#
# Правильный критерий — ЗАРАБОТАЕТ ЛИ КОД, ЕСЛИ ДОПИСАТЬ ПРОПУЩЕННОЕ:
#
#     конструкции НЕТ ВООБЩЕ        → ПОМЕТКА, даже если форма обрублена
#         `class A` без двоеточия — классов нет; сказав «допиши двоеточие», мы отправим
#         автора дописывать то, что всё равно не заработает
#
#     конструкция ЕСТЬ, форма кривая → ОБЫЧНАЯ ОШИБКА
#         `def f(*)` — функции есть; сказав «нет *args», мы уведём от настоящей причины:
#         автор допишет имя параметра, и всё заработает
#
# Проверка «верно ли это в Python» остаётся полезной, но она вторична: она отделяет
# `def f(*a)` (форма верна, конструкции нет) от `def f(*)` (форма неверна). Для `class`,
# `with`, `class` она не нужна вовсе — там нет ни одной рабочей формы.
#
# Формат записи: ключевое слово -> (признак, текст).
_ABSENT_CONSTRUCTS = {
    # ⚠ Тексты про lambda/yield/global ПЕРЕПИСАНЫ: они утверждали, что функций нет. Функции
    # появились, и модель, объявившая `def` и увидевшая, что он работает, получила бы прямое
    # противоречие — после чего перестала бы доверять отказам вообще.
    "lambda": ("lambda",
               "anonymous functions are blocked here. Named functions DO exist (`def`), but a "
               "function is not a value: it cannot be assigned, passed as an argument, or "
               "returned. Call it by name, or inline the expression"),
    "class": ("class",
              "classes and user-defined types are blocked here. Use a dict for named fields "
              "and a tuple for a fixed set"),
    "with": ("with",
             "context managers are blocked here: there is nothing to manage -- no files, no "
             "connections, no external resources of any kind"),
    "yield": ("yield",
              "generators are blocked here: a function cannot be suspended and resumed. Build "
              "a list, or use a comprehension"),
    "async": ("async",
              "asynchrony is blocked here: the program runs start to finish in one go, and "
              "there is nothing outside to wait for. Write the steps in plain order"),
    "await": ("async",
              "asynchrony is blocked here: the program runs start to finish in one go, and "
              "there is nothing outside to wait for. Write the steps in plain order"),
    "nonlocal": ("nonlocal",
                 "`nonlocal` is blocked here: functions cannot be nested, so there is no "
                 "enclosing function to reach into. Use `global` to write to an outer name"),
}

# Конструкции, которые ловятся не по ключевому слову, а по форме записи.
_АННОТАЦИЯ_ТИПА = ("annotation",
                   "type annotations are blocked here: you cannot declare your own types, and "
                   "there is nothing to check against -- the type of a value is known "
                   "anyway. Write `x = 1` without the colon; if you want the hint as text, "
                   "put it in a comment")

_ДЕКОРАТОР = ("decorator",
              "decorators are blocked here: they wrap a function, and a function is not a value "
              "here -- it cannot be passed or returned. Apply the action directly to the "
              "value instead")

# Имена-ключевые слова, которые могут ЗАКОННО стоять сразу после имени внутри выражения
# (`x if c else y`, `k in d`, `a and b`). Если следом идёт одно из них — перед нами обычное имя,
# а не начало отсутствующей конструкции, и подсказку показывать нельзя.
_CONTINUES_EXPRESSION = frozenset({"if", "else", "for", "in", "and", "or", "not", "is"})


# ─── сила сцепления операторов (больше — сильнее «приклеивается») ───
_BP_WALRUS = 2
_BP_TERNARY = 4
_BP_OR = 6
_BP_AND = 8
_BP_NOT = 10        # префиксное not
_BP_COMPARE = 12
_BP_BITOR = 14
_BP_BITXOR = 16
_BP_BITAND = 18
_BP_SHIFT = 20
_BP_ADD = 22
_BP_MUL = 24
_BP_UNARY = 26      # префиксные +, -, ~
_BP_POWER = 28
# трейлеры () [] . — самые «липкие», разбираются отдельно в постфиксе

# обычные бинарные операторы (без and/or и без сравнений — те особые)
_BINOP_BP = {
    "|": _BP_BITOR, "^": _BP_BITXOR, "&": _BP_BITAND,
    "<<": _BP_SHIFT, ">>": _BP_SHIFT,
    "+": _BP_ADD, "-": _BP_ADD,
    "*": _BP_MUL, "/": _BP_MUL, "//": _BP_MUL, "%": _BP_MUL,
    "@": _BP_MUL,
    "**": _BP_POWER,
}

_COMPARE_OPS = {"<", ">", "<=", ">=", "==", "!="}

_AUG_OPS = {"+=", "-=", "*=", "/=", "//=", "%=", "**=", "&=", "|=", "^=", ">>=", "<<="}

_LITERAL_TOKENS = (Tok.STRING, Tok.BYTES, Tok.FSTRING)

_SIMPLE_ESCAPES = {
    "n": "\n", "t": "\t", "r": "\r", "\\": "\\", "'": "'", '"': '"',
    "a": "\a", "b": "\b", "f": "\f", "v": "\v",
}


def parse(serotonin, tokens):
    """Разобрать список токенов в дерево (Module). При запредельной вложенности — чистая ошибка."""
    p = _Parser(serotonin, tokens)
    try:
        return p.parse_module()
    except RecursionError:
        # Подстраховка: если калибровка промахнулась и стек всё же пополз — чистая ошибка,
        # а не аварийный сбой Python. В норме сюда не доходит: экспонента кончает серотонин раньше.
        raise TyphonError(ErrorKind.SYNTAX, "too many nested parentheses")


class _Parser:

    def __init__(self, serotonin, tokens):
        self.serotonin = serotonin
        self.toks = tokens
        self.i = 0
        self._внутри_функции = False   # правило 1: объявления только на нулевом уровне
        self.depth = 0
        self.loop_depth = 0

    # ───────── навигация по токенам ─────────

    def _cur(self):
        return self.toks[self.i] if self.i < len(self.toks) else self.toks[-1]

    def _peek(self, k=1):
        j = self.i + k
        return self.toks[j] if j < len(self.toks) else self.toks[-1]

    def _advance(self):
        t = self._cur()
        if self.i < len(self.toks) - 1:
            self.i += 1
        return t

    def _at_type(self, type_):
        return self._cur().type == type_

    def _at_op(self, value):
        t = self._cur()
        return t.type == Tok.OP and t.value == value

    def _at_name(self, value):
        t = self._cur()
        return t.type == Tok.NAME and t.value == value

    def _error(self, message, position=None, mismatch=None, debug=None):
        raise TyphonError(ErrorKind.PYTHON_MISMATCH if mismatch else ErrorKind.SYNTAX, message, position or self._cur().position, mismatch=mismatch, debug=debug, guest_type=None if mismatch else "SyntaxError")

    def _расхождение(self, признак, объяснение, position=None):
        """Отказ на ПИТОНОВСКУЮ форму, которой здесь нет.

        Отдельный вид ошибки, а не SYNTAX: автор написал правильный питоновский код, и
        виноват не он, а различие языков. Хост по этому виду накапливает опыт агента и
        готовит ему персональную памятку — разбирать текст сообщения строкой для этого
        нельзя, текст правится."""
        raise TyphonError(ErrorKind.PYTHON_MISMATCH,
                          "%s. %s" % (объяснение, _ЭТО_НЕ_PYTHON),
                          position or self._cur().position,
                          mismatch=признак)

    def _expect_type(self, type_):
        t = self._cur()
        if t.type != type_:
            self._error("expected %s, got %s" % (type_, t.type), t.position)
        return self._advance()

    def _expect_op(self, value):
        if not self._at_op(value):
            self._error("expected '%s'" % value)
        return self._advance()

    def _expect_name(self, value):
        if not self._at_name(value):
            self._error("expected '%s'" % value)
        return self._advance()

    def _new(self, cls, *args, pos=None):
        self.serotonin.stress(1)                 # стресс за узел
        return cls(*args, pos=pos)

    def _skip_newlines(self):
        while self._at_type(Tok.NEWLINE):
            self._advance()

    def _expect_newline(self):
        if self._at_type(Tok.NEWLINE):
            self._advance()
        elif self._at_type(Tok.ENDMARKER):
            pass
        elif self._at_op(":"):
            # `x: int = 1` — аннотация типа. Раньше давала «ожидался конец строки»:
            # сообщение верное по букве и бесполезное по смыслу. Аннотации языковая модель
            # пишет рефлекторно, и ей надо объяснить, а не сообщить о неожиданном токене.
            #
            # Но `x: = 1` неверно и в Python — там за двоеточием обязан быть тип. Помечать
            # это расхождением нельзя: автор пошёл бы искать замену конструкции вместо того,
            # чтобы дописать пропущенное.
            следующий = self._peek()
            if следующий.type == Tok.OP and следующий.value == "=":
                self._error("invalid syntax: expected a type after ':'")
            self._расхождение(_АННОТАЦИЯ_ТИПА[0], "type annotation: %s" % _АННОТАЦИЯ_ТИПА[1])
        else:
            self._error("invalid syntax")

    # ───────── инструкции ─────────

    def parse_module(self):
        p = self._cur().position
        body = []
        self._skip_newlines()
        while not self._at_type(Tok.ENDMARKER):
            self._parse_line(body)
            self._skip_newlines()
        return self._new(ast.Module, body, pos=p)

    def parse_single_expression(self):
        """Разобрать ровно одно выражение и убедиться, что больше ничего нет (для f-строк)."""
        self._skip_newlines()
        node = self.parse_expr()
        self._skip_newlines()
        if not self._at_type(Tok.ENDMARKER):
            self._error("f-string: expecting '}'")
        return node

    def _parse_line(self, out):
        """Одна логическая строка: составная инструкция ИЛИ простые через ';' до конца строки."""
        if self._at_name("if"):
            out.append(self._parse_if()); return
        if self._at_name("while"):
            out.append(self._parse_while()); return
        if self._at_name("for"):
            out.append(self._parse_for()); return
        if self._at_name("try"):
            out.append(self._parse_try()); return
        if self._at_name("def"):
            out.append(self._parse_funcdef()); return
        if self._at_name("elif") or self._at_name("else"):
            self._error("unmatched '%s'" % self._cur().value)
        out.append(self._parse_simple_stmt())
        while self._at_op(";"):
            self._advance()
            if self._at_type(Tok.NEWLINE) or self._at_type(Tok.ENDMARKER):
                break
            out.append(self._parse_simple_stmt())
        self._expect_newline()

    def _parse_simple_stmt(self):
        if self._at_op("@"):
            self._расхождение(*_ДЕКОРАТОР)
        if self._at_name("raise"): return self._parse_raise()
        if self._at_name("assert"): return self._parse_assert()
        if self._at_name("import"): return self._parse_import()
        if self._at_name("from"): return self._parse_from()
        if self._at_name("break") or self._at_name("continue"):
            keyword = self._cur().value
            if self.loop_depth == 0:
                self._error("'%s' outside loop" % keyword)
            pos = self._advance().position
            return self._new(ast.Break if keyword == "break" else ast.Continue, pos=pos)
        if self._at_name("pass"):
            p = self._advance().position; return self._new(ast.Pass, pos=p)
        if self._at_name("return"):
            return self._parse_return()
        if self._at_name("global"):
            return self._parse_global()
        if self._at_name("del") and self._начинает_del():
            return self._parse_del()
        return self._parse_expr_or_assign()

    def _начинает_del(self):
        """`del` — оператор, если за ним идёт что-то, что может начинать цель (имя, литерал,
        скобка, `*`, унарный знак). Обычным именем `del` остаётся там, где за ним присваивание,
        точка или конец выражения (`del = 7`, `del`), — как было до появления оператора."""
        nxt = self._peek(1)
        if nxt.type == Tok.NAME:
            return nxt.value not in _CONTINUES_EXPRESSION
        if nxt.type in (Tok.NUMBER, Tok.STRING, Tok.BYTES, Tok.FSTRING):
            return True                                  # `del 1` — отказ разбора с текстом Python
        if nxt.type == Tok.OP:
            return not (nxt.value in _AUG_OPS
                        or nxt.value in ("=", ".", ")", "]", "}", ",", ";", ":"))
        return False

    def _parse_del(self):
        """`del цель, цель, …` — как в Python: висячая запятая, `del (a, b)`, `del [a, b]`."""
        p = self._advance().position                     # 'del'
        if self._at_type(Tok.NEWLINE) or self._at_type(Tok.ENDMARKER) or self._at_op(";"):
            self._error("invalid syntax", p)
        цели = self._parse_testlist()
        # `del a, b` — список целей. Кортеж в скобках (`del (a, b)`) удаляет то же самое в том
        # же порядке, поэтому разворачивается так же.
        if isinstance(цели, ast.Tuple):
            список = list(цели.elts)
        else:
            список = [цели]
        for цель in список:
            self._check_del_target(цель)
        return self._new(ast.Delete, список, pos=p)

    def _check_del_target(self, node):
        """Цель `del`: имя, элемент, срез, атрибут или кортеж/список из них. Тексты отказов —
        питоновские."""
        if isinstance(node, (ast.Name, ast.Subscript, ast.Attribute)):
            return
        if isinstance(node, (ast.Tuple, ast.List)):
            for e in node.elts:
                self._check_del_target(e)
            return
        if isinstance(node, ast.Starred):
            self._error("cannot delete starred", node.pos)
        if isinstance(node, ast.Const):
            self._error("cannot delete %r" % (node.value,), node.pos)    # None / True / False
        if isinstance(node, (ast.Num, ast.Str, ast.Bytes, ast.FString)):
            self._error("cannot delete literal", node.pos)
        if isinstance(node, ast.Call):
            self._error("cannot delete function call", node.pos)
        self._error("cannot delete expression", node.pos)

    def _parse_return(self):
        """`return` с выражением или без.

        Необязателен: без него значением функции становится её последнее выражение. Оба
        способа поддержаны намеренно — последнее выражение уже конвенция языка, а `return`
        модель напишет инстинктивно."""
        p = self._advance().position
        if self._at_type(Tok.NEWLINE) or self._at_type(Tok.ENDMARKER) or self._at_op(";"):
            return self._new(ast.Return, None, pos=p)
        return self._new(ast.Return, self._parse_testlist(), pos=p)

    def _parse_global(self):
        """`global a, b` — разрешить запись во внешние имена."""
        p = self._advance().position
        имена = []
        while True:
            if not self._at_type(Tok.NAME):
                self._error("invalid syntax: expected a name after 'global'", p)
            имена.append(self._advance().value)
            if not self._at_op(","):
                break
            self._advance()
        return self._new(ast.Global, имена, pos=p)


    def _parse_try(self):
        self.serotonin.stress(1)
        p = self._advance().position
        self._expect_op(":")
        body = self._parse_suite()
        handlers = []
        bare = False
        while self._at_name("except"):
            self.serotonin.stress(1)
            hp = self._advance().position
            if self._at_op("*"):
                self._error(_отказ("`except*` is blocked here; use ordinary except handlers."),
                            hp, mismatch="exception-groups")
            if bare:
                self._error("default 'except:' must be last", hp)
            spec = None if self._at_op(":") else self.parse_expr()
            target = None
            if self._at_name("as"):
                self._advance()
                target = self._new(ast.Name, self._имя_после("as"), pos=self._cur().position)
            bare = spec is None
            self._expect_op(":")
            handlers.append(self._new(ast.ExceptHandler, spec, target,
                                      self._parse_suite(), pos=hp))
        orelse = []
        if self._at_name("else"):
            if not handlers:
                self._error("'else' requires an except handler")
            self._advance(); self._expect_op(":")
            orelse = self._parse_suite()
        finalbody = []
        has_finally = self._at_name("finally")
        if has_finally:
            self._advance(); self._expect_op(":")
            finalbody = self._parse_suite()
        if not handlers and not has_finally:
            self._error("expected 'except' or 'finally' block")
        return self._new(ast.Try, body, handlers, orelse, finalbody, pos=p)


    def _parse_raise(self):
        self.serotonin.stress(1)
        p = self._advance().position
        value = cause = None
        if not (self._at_type(Tok.NEWLINE) or self._at_type(Tok.ENDMARKER) or self._at_op(";")):
            value = self.parse_expr()
            if self._at_name("from"):
                self._advance()
                cause = self.parse_expr()
        return self._new(ast.Raise, value, cause, pos=p)


    def _parse_assert(self):
        self.serotonin.stress(1)
        p = self._advance().position
        test = self.parse_expr()
        message = None
        if self._at_op(","):
            self._advance()
            message = self.parse_expr()
        return self._new(ast.Assert, test, message, pos=p)


    def _импорт_вне_функции(self, позиция):
        """Блоки модуля разрешены; локальные импорты в def пока запрещены."""
        self.serotonin.stress(1)
        if getattr(self, "_внутри_функции", False):
            self._error(_отказ(
                "import is allowed at module level, including its blocks, but not inside `def`. "
                "Move it to the top level."), позиция, mismatch="import-nested")


    def _имя_модуля(self):
        """`a.b.c` → строка. Каждый компонент — имя, не ключевое слово."""
        части = [self._имя_после("import")]
        while self._at_op("."):
            self._advance()
            части.append(self._имя_после("."))
        return ".".join(части)


    def _имя_после(self, что):
        t = self._cur()
        if t.type != Tok.NAME or t.value in KEYWORDS:
            self._error("expected a name after '%s'" % что)
        self._advance()
        self.serotonin.stress(1)
        self.serotonin.stress(len(t.value))
        return t.value


    def _прозвище(self):
        if not self._at_name("as"):
            return None
        self._advance()
        return self._имя_после("as")


    def _parse_import(self):
        p = self._advance().position                      # 'import'
        self._импорт_вне_функции(p)
        имена = []
        while True:
            полное = self._имя_модуля()
            имена.append((полное, self._прозвище()))
            if not self._at_op(","):
                break
            self._advance()
        return self._new(ast.Import, имена, pos=p)


    def _parse_from(self):
        p = self._advance().position                      # 'from'
        self._импорт_вне_функции(p)
        уровень = 0
        while self._at_op(".") or self._at_op("..."):
            уровень += len(self._advance().value)
        модуль = ""
        if not (уровень and self._at_name("import")):
            модуль = self._имя_модуля()
        self._expect_name("import")
        if self._at_op("*"):
            self._advance()
            return self._new(ast.ImportFrom, модуль, [("*", None)], уровень, pos=p)
        скобки = self._at_op("(")
        if скобки:
            self._advance()
        имена = []
        while True:
            имя = self._имя_после("import")
            имена.append((имя, self._прозвище()))
            if not self._at_op(","):
                break
            self._advance()
            if скобки and self._at_op(")"):
                break                                      # висячая запятая — только в скобках
        if скобки:
            self._expect_op(")")
        return self._new(ast.ImportFrom, модуль, имена, уровень, pos=p)


    def _parse_funcdef(self):
        """`def имя(параметры):` — объявление подпрограммы.

        Позиционные и именованные параметры, умолчания и сбор лишних аргументов.
        Цель языка — процедурное программирование в духе VB6, а не питоновский зоопарк;
        каждая добавленная форма расширяет поверхность, которую надо охранять."""
        if getattr(self, "_внутри_функции", False) or self.depth:
            # Только нулевой уровень. Вложенные объявления запрещены НЕ из
            # экономии, а потому что от них зависит вся остальная модель: раз вложенных
            # функций нет, нет и захвата переменных объемлющей функции — захватывать
            # нечего, и таблица функций одна на прогон.
            self._расхождение(
                "nested-def",
                "a function cannot be declared inside another function: functions live at "
                "the top level only. Move the `def` out -- all functions see each other "
                "regardless of declaration order", self._cur().position)
        p = self._advance().position                      # 'def'
        if not self._at_type(Tok.NAME):
            self._error("invalid syntax: expected a function name after 'def'", p)
        имя = self._advance().value
        self._expect_op("(")
        params, defaults, positional_count, vararg, kwarg = self._parse_parameters()
        self._expect_op(")")
        # Стрелка `->` лексеру неизвестна — он видит `-` и `>` по отдельности, поэтому
        # проверяем пару. Иначе отказ был бы «ожидалось ':'» — верно по букве и
        # бесполезно по смыслу: аннотацию возврата модель пишет рефлекторно.
        if self._at_op("-") and self._peek().type == Tok.OP and self._peek().value == ">":
            # Расхождение только если ЗА стрелкой что-то есть: `def f() -> int` — верный
            # питоновский код, `def f() ->:` неверен и в Python.
            хвост = self.toks[self.i + 2] if self.i + 2 < len(self.toks) else None
            если_тип = хвост is not None and not (хвост.type == Tok.OP and хвост.value == ":")
            if если_тип:
                self._расхождение(_АННОТАЦИЯ_ТИПА[0],
                                  "return type annotation: annotations are blocked "
                                  "here, the type of a value is known anyway. Drop the "
                                  "`-> ...`", p)
            self._error("invalid syntax: expected a type after '->'", p)
        self._expect_op(":")
        self._внутри_функции = True
        try:
            тело = self._parse_suite()
        finally:
            self._внутри_функции = False
        return self._new(ast.FunctionDef, имя, params, тело, defaults, positional_count, vararg, kwarg, pos=p)

    def _parse_parameter_name(self, seen):
        token = self._cur()
        if token.type != Tok.NAME or token.value in KEYWORDS:
            self._error("expected a parameter name", token.position)
        name = self._advance().value
        self.serotonin.stress(len(name))
        if name in seen:
            self._error("duplicate argument '%s' in function definition" % name, token.position)
        seen.add(name)
        if self._at_op(":"):
            if self._peek(1).type == Tok.NAME:
                self._расхождение(*_АННОТАЦИЯ_ТИПА)
            self._error("expected a type after ':'")
        return name

    def _parse_parameters(self):
        params, defaults = [], []
        seen = set()
        positional_count = None
        vararg = kwarg = None
        seen_default = False
        while not self._at_op(")"):
            self.serotonin.stress(1)
            token = self._cur()
            if self._at_op("**"):
                self._advance()
                kwarg = self._parse_parameter_name(seen)
                if self._at_op("="):
                    self._error("var-keyword argument cannot have a default value")
                if self._at_op(","):
                    self._advance()
                if not self._at_op(")"):
                    self._error("no parameters may follow a var-keyword parameter")
                break
            if self._at_op("*"):
                if positional_count is not None:
                    self._error("only one * is allowed in a function signature", token.position)
                positional_count = len(params)
                self._advance()
                if self._at_op(","):
                    self._advance()
                    if not self._at_type(Tok.NAME):
                        self._error("named arguments must follow bare *", self._cur().position)
                    continue
                vararg = self._parse_parameter_name(seen)
                if self._at_op("="):
                    self._error("var-positional argument cannot have a default value")
            else:
                parameter = self._parse_parameter_name(seen)
                default = None
                if self._at_op("="):
                    self._advance()
                    default = self.parse_expr()
                    seen_default = True
                elif positional_count is None and seen_default:
                    self._error("non-default argument follows default argument", token.position)
                params.append(parameter)
                defaults.append(default)
            if not self._at_op(","):
                break
            self._advance()
        if positional_count is None:
            positional_count = len(params)
        return params, defaults, positional_count, vararg, kwarg

    def _parse_expr_or_assign(self):
        p = self._cur().position
        first = self._parse_testlist()
        if self._at_op("@="):
            self._расхождение("matrix-assignment", "`@=` is not available here")
        if self._at_op("="):
            targets = [first]
            while self._at_op("="):
                self._advance()
                targets.append(self._parse_testlist())
            value = targets.pop()
            for t in targets:
                self._check_target(t)
            self._check_not_starred(value)
            return self._new(ast.Assign, targets, value, pos=p)
        if self._cur().type == Tok.OP and self._cur().value in _AUG_OPS:
            op = self._advance().value
            value = self._parse_testlist()
            self._check_target(first)
            if isinstance(first, (ast.Tuple, ast.List)):
                self._error("'tuple' is an illegal expression for augmented assignment", p)
            self._check_not_starred(value)
            return self._new(ast.AugAssign, first, op, value, pos=p)
        self._check_not_starred(first)
        return self._new(ast.ExprStmt, first, pos=p)

    def _parse_testlist(self):
        """Одно выражение или кортеж через запятую (без скобок): a, b, c.
        Кортеж может содержать *элемент. Одиночный узел проверяет вызывающий разбор."""
        p = self._cur().position
        first = self._parse_star_or_expr()
        if not self._at_op(","):
            return first
        elts = [first]
        while self._at_op(","):
            self._advance()
            if not self._starts_star_or_expr():
                break
            elts.append(self._parse_star_or_expr())
        return self._new(ast.Tuple, elts, pos=p)

    def _parse_star_or_expr(self, *, star_min_bp=0):
        if self._at_op("*"):
            p = self._advance().position
            if star_min_bp and self._at_name("not"):
                self._error("invalid syntax", self._cur().position)
            return self._new(ast.Starred, self.parse_expr(star_min_bp), pos=p)
        return self.parse_expr()

    def _starts_star_or_expr(self):
        return self._at_op("*") or self._starts_expr()

    def _starts_expr(self):
        t = self._cur()
        if t.type in (Tok.NUMBER, Tok.STRING, Tok.BYTES, Tok.FSTRING):
            return True
        if t.type == Tok.NAME:
            return t.value not in KEYWORDS or t.value in ("True", "False", "None", "not")
        if t.type == Tok.OP:
            return t.value in ("(", "[", "{", "+", "-", "~")
        return False

    def _parse_if(self):
        # Разбираем if/elif/else ЦИКЛОМ (не рекурсией) и сворачиваем в вложенные If с конца —
        # чтобы длинная цепочка elif не углубляла стек самого парсера.
        clauses = []
        p = self._advance().position                      # 'if'
        test = self.parse_expr(); self._expect_op(":")
        body = self._parse_suite()
        clauses.append((test, body, p))
        while self._at_name("elif"):
            ep = self._advance().position
            et = self.parse_expr(); self._expect_op(":")
            eb = self._parse_suite()
            clauses.append((et, eb, ep))
        orelse = self._parse_optional_else()
        node = None
        for test, body, cp in reversed(clauses):
            node = self._new(ast.If, test, body, orelse, pos=cp)
            orelse = [node]
        return node

    def _parse_optional_else(self):
        if not self._at_name("else"):
            return []
        self._advance()
        self._expect_op(":")
        return self._parse_suite()

    def _parse_loop_suites(self):
        self.loop_depth += 1
        try:
            body = self._parse_suite()
        finally:
            self.loop_depth -= 1
        return body, self._parse_optional_else()

    def _parse_while(self):
        p = self._advance().position                      # 'while'
        test = self.parse_expr(); self._expect_op(":")
        body, orelse = self._parse_loop_suites()
        return self._new(ast.While, test, body, orelse, pos=p)

    def _parse_for(self):
        p = self._advance().position                      # 'for'
        target = self._parse_target()
        self._check_target(target)
        self._expect_name("in")
        it = self.parse_expr(); self._expect_op(":")
        body, orelse = self._parse_loop_suites()
        return self._new(ast.For, target, it, body, orelse, pos=p)

    def _parse_suite(self):
        """Тело блока: либо INDENT…DEDENT, либо простые инструкции на той же строке после ':'."""
        self.depth += 1
        self.serotonin.stress(depth_cost(self.depth))     # экспонента за глубину блоков
        try:
            if self._at_type(Tok.NEWLINE):
                self._advance()
                self._expect_type(Tok.INDENT)
                body = []
                self._skip_newlines()
                while not self._at_type(Tok.DEDENT):
                    if self._at_type(Tok.ENDMARKER):
                        self._error("unexpected EOF while parsing")
                    self._parse_line(body)
                    self._skip_newlines()
                self._expect_type(Tok.DEDENT)
                if not body:
                    self._error("expected an indented block")
                return body
            # однострочное тело: if x: a; b
            body = [self._parse_simple_stmt()]
            while self._at_op(";"):
                self._advance()
                if self._at_type(Tok.NEWLINE) or self._at_type(Tok.ENDMARKER):
                    break
                body.append(self._parse_simple_stmt())
            self._expect_newline()
            return body
        finally:
            self.depth -= 1

    def _parse_target(self):
        """Цель цикла: имя/обращение/срез/звёздочка, либо кортеж таких через запятую."""
        p = self._cur().position
        first = self._parse_target_element()
        if not self._at_op(","):
            return first
        elts = [first]
        while self._at_op(","):
            self._advance()
            if not self._starts_target():
                break
            elts.append(self._parse_target_element())
        return self._new(ast.Tuple, elts, pos=p)

    def _parse_target_element(self):
        if self._at_op("*"):
            p = self._advance().position
            return self._new(ast.Starred, self.parse_expr(_BP_COMPARE + 1), pos=p)
        return self.parse_expr(_BP_COMPARE + 1)

    def _starts_target(self):
        t = self._cur()
        if t.type == Tok.OP and t.value in ("*", "(", "["):
            return True
        return t.type == Tok.NAME and t.value not in KEYWORDS

    def _check_target(self, node, in_sequence=False):
        if isinstance(node, ast.Starred):
            if not in_sequence:
                self._error("starred assignment target must be in a list or tuple", node.pos)
            self._check_target(node.value)         # внутреннее — обычная цель
            return
        if isinstance(node, (ast.Name, ast.Subscript, ast.Attribute)):
            return
        if isinstance(node, (ast.Tuple, ast.List)):
            starred = 0
            for e in node.elts:
                if isinstance(e, ast.Starred):
                    starred += 1
                self._check_target(e, in_sequence=True)
            if starred > 1:
                self._error("multiple starred expressions in assignment", node.pos)
            return
        self._error("cannot assign to expression", node.pos)

    def _check_not_starred(self, node):
        """Одиночное *value требует получателя — коллекции или вызова."""
        if isinstance(node, ast.Starred):
            self._error("cannot use starred expression here", node.pos)

    # ───────── выражения: восхождение по приоритетам ─────────

    def parse_expr(self, min_bp=0):
        self.depth += 1
        self.serotonin.stress(depth_cost(self.depth))     # экспонента за глубину выражений
        try:
            left = self._parse_prefix()
            while True:
                # морж: имя := значение
                if self._at_op(":=") and _BP_WALRUS >= min_bp:
                    if not isinstance(left, ast.Name):
                        self._error("cannot use assignment expressions with this target", left.pos)
                    self._advance()
                    value = self.parse_expr(_BP_WALRUS)
                    left = self._new(ast.NamedExpr, left, value, pos=left.pos)
                    continue
                # тернарник: X if C else Y
                if self._at_name("if") and _BP_TERNARY >= min_bp:
                    self._advance()
                    cond = self.parse_expr(_BP_TERNARY + 1)
                    self._expect_name("else")
                    orelse = self.parse_expr(_BP_TERNARY)
                    left = self._new(ast.IfExp, left, cond, orelse, pos=left.pos)
                    continue
                # and / or
                if self._at_name("or") and _BP_OR >= min_bp:
                    left = self._parse_boolop(left, "or", _BP_OR)
                    continue
                if self._at_name("and") and _BP_AND >= min_bp:
                    left = self._parse_boolop(left, "and", _BP_AND)
                    continue
                # цепочка сравнений
                if self._at_comparison() and _BP_COMPARE >= min_bp:
                    left = self._parse_compare(left)
                    continue
                # обычный бинарный оператор
                t = self._cur()
                if t.type == Tok.OP and t.value in _BINOP_BP:
                    lbp = _BINOP_BP[t.value]
                    if lbp < min_bp:
                        break
                    if t.value == "@":
                        self._расхождение("matrix-multiplication",
                                           "Matrix multiplication with `@` is not available here")
                    op = self._advance().value
                    if op == "**":
                        right = self.parse_expr(lbp)        # правоассоциативно
                    else:
                        right = self.parse_expr(lbp + 1)    # левоассоциативно
                    left = self._new(ast.BinOp, left, op, right, pos=left.pos)
                    continue
                break
            return left
        finally:
            self.depth -= 1

    def _parse_boolop(self, left, kw, bp):
        values = [left]
        while self._at_name(kw):
            self._advance()
            values.append(self.parse_expr(bp + 1))
        return self._new(ast.BoolOp, kw, values, pos=left.pos)

    def _at_comparison(self):
        t = self._cur()
        if t.type == Tok.OP and t.value in _COMPARE_OPS:
            return True
        if t.type == Tok.NAME and t.value in ("in", "is"):
            return True
        if t.type == Tok.NAME and t.value == "not" and self._peek(1).type == Tok.NAME and self._peek(1).value == "in":
            return True
        return False

    def _next_compare_op(self):
        t = self._cur()
        if t.type == Tok.OP and t.value in _COMPARE_OPS:
            self._advance(); return t.value
        if t.type == Tok.NAME and t.value == "in":
            self._advance(); return "in"
        if t.type == Tok.NAME and t.value == "is":
            self._advance()
            if self._at_name("not"):
                self._advance(); return "is not"
            return "is"
        if t.type == Tok.NAME and t.value == "not" and self._peek(1).type == Tok.NAME and self._peek(1).value == "in":
            self._advance(); self._advance(); return "not in"
        return None

    def _parse_compare(self, left):
        ops = []
        comps = []
        while True:
            op = self._next_compare_op()
            if op is None:
                break
            ops.append(op)
            comps.append(self.parse_expr(_BP_COMPARE + 1))
        return self._new(ast.Compare, left, ops, comps, pos=left.pos)

    def _parse_prefix(self):
        t = self._cur()
        if t.type == Tok.NAME and t.value == "not":
            self._advance()
            operand = self.parse_expr(_BP_NOT)
            return self._new(ast.UnaryOp, "not", operand, pos=t.position)
        if t.type == Tok.OP and t.value in ("+", "-", "~"):
            self._advance()
            operand = self.parse_expr(_BP_UNARY)
            return self._new(ast.UnaryOp, t.value, operand, pos=t.position)
        return self._parse_postfix()

    def _parse_postfix(self):
        node = self._parse_atom()
        while True:
            if self._at_op("("):
                node = self._parse_call(node)
            elif self._at_op("["):
                node = self._parse_subscript(node)
            elif self._at_op("."):
                self._advance()
                name = self._expect_type(Tok.NAME)
                node = self._new(ast.Attribute, node, name.value, pos=node.pos)
            else:
                break
        return node

    def _parse_call(self, func):
        self._advance()                              # (
        args = []
        keywords = []
        seen = set()
        mapping_seen = False
        if not self._at_op(")"):
            mapping_seen = self._parse_call_arg(args, keywords, seen, mapping_seen)
            if self._at_name("for"):
                if isinstance(args[-1], ast.Starred):
                    self._error("iterable unpacking cannot be used in a comprehension",
                                args[-1].pos)
                # `sum(x for x in xs)` — генераторное выражение единственным аргументом, без
                # своих скобок. Вычисляется СРАЗУ как список, по цене списочного включения
                # (как у TyphonHeavy). Ленивости нет: `any(...)` пройдёт всё до конца.
                if len(args) != 1 or keywords:
                    self._error("Generator expression must be parenthesized")
                gens = self._parse_comp_clauses()
                args[0] = self._new(ast.ListComp, args[0], gens, pos=args[0].pos)
                if not self._at_op(")"):
                    self._error("Generator expression must be parenthesized")
            while self._at_op(","):
                self._advance()
                if self._at_op(")"):
                    break
                mapping_seen = self._parse_call_arg(args, keywords, seen, mapping_seen)
                if self._at_name("for"):
                    self._error("Generator expression must be parenthesized")
        self._expect_op(")")
        return self._new(ast.Call, func, args, keywords, pos=func.pos)

    def _parse_call_arg(self, args, keywords, seen, mapping_seen):
        t = self._cur()
        if self._at_op("**"):
            keywords.append(self._parse_mapping_unpack())
            return True
        if self._at_op("*"):
            if mapping_seen:
                self._error("iterable argument unpacking follows keyword argument unpacking")
            args.append(self._parse_star_or_expr())
            return mapping_seen
        if (t.type == Tok.NAME and t.value not in KEYWORDS
                and self._peek(1).type == Tok.OP and self._peek(1).value == "="):
            name = self._advance().value
            self._advance()
            if name in seen:
                self._error("keyword argument repeated: %s" % name, t.position)
            seen.add(name)
            value = self.parse_expr()
            keywords.append(self._new(ast.Keyword, name, value, pos=t.position))
        else:
            if keywords:
                self._error("positional argument follows keyword argument", t.position)
            args.append(self.parse_expr())
        return mapping_seen

    def _parse_mapping_unpack(self, min_bp=0):
        p = self._expect_op("**").position
        return self._new(ast.MappingUnpack, self.parse_expr(min_bp), pos=p)

    def _parse_subscript(self, value):
        self._advance()                              # [
        index = self._parse_subscript_content()
        self._expect_op("]")
        return self._new(ast.Subscript, value, index, pos=value.pos)

    def _parse_subscript_content(self):
        p = self._cur().position
        lower = None
        if not self._at_op(":"):
            lower = self.parse_expr()
            if self._at_op(","):                     # кортеж-индекс: a[1, 2]
                elts = [lower]
                while self._at_op(","):
                    self._advance()
                    if self._at_op("]"):
                        break
                    elts.append(self.parse_expr())
                return self._new(ast.Tuple, elts, pos=p)
        if self._at_op(":"):                         # срез
            self._advance()
            upper = None
            if not self._at_op(":") and not self._at_op("]"):
                upper = self.parse_expr()
            step = None
            if self._at_op(":"):
                self._advance()
                if not self._at_op("]"):
                    step = self.parse_expr()
            return self._new(ast.Slice, lower, upper, step, pos=p)
        return lower

    def _parse_literals(self):
        """One atom for a run of text or byte literals on the same logical line."""
        first = self._cur()
        is_bytes = first.type == Tok.BYTES
        if self._peek(1).type not in _LITERAL_TOKENS:
            self._advance()
            if first.type == Tok.FSTRING:
                raw, template = first.value
                return self._parse_fstring(raw, template, first.position, first.body_position)
            return self._new(ast.Bytes if is_bytes else ast.Str, first.value, pos=first.position)
        formatted = False
        parts = []
        while self._cur().type in _LITERAL_TOKENS:
            token = self._advance()
            self.serotonin.stress(1)
            if (token.type == Tok.BYTES) != is_bytes:
                self._error("cannot mix bytes and nonbytes literals", token.position)
            if token.type == Tok.FSTRING:
                formatted = True
                raw, template = token.value
                parsed = self._parse_fstring(raw, template, token.position, token.body_position)
                self.serotonin.stress(len(parsed.parts))
                parts.extend(parsed.parts)
            else:
                parts.append(token.value)
        if formatted:
            return self._new(ast.FString, parts, pos=first.position)
        size = 0
        for part in parts:
            self.serotonin.stress(1)
            size += len(part)
        self.serotonin.stress_magnitude(size, 25)
        self.serotonin.stress(size)
        value = (b"" if is_bytes else "").join(parts)
        return self._new(ast.Bytes if is_bytes else ast.Str, value, pos=first.position)

    def _parse_atom(self):
        t = self._cur()
        if t.type == Tok.NUMBER:
            self._advance(); return self._new(ast.Num, t.value, pos=t.position)
        if t.type in _LITERAL_TOKENS:
            return self._parse_literals()
        if t.type == Tok.NAME:
            if t.value == "True":
                self._advance(); return self._new(ast.Const, True, pos=t.position)
            if t.value == "False":
                self._advance(); return self._new(ast.Const, False, pos=t.position)
            if t.value == "None":
                self._advance(); return self._new(ast.Const, None, pos=t.position)
            if t.value in KEYWORDS:
                self._error("invalid syntax: unexpected keyword '%s'" % t.value, t.position)
            запись = _ABSENT_CONSTRUCTS.get(t.value)
            if запись is not None and self._looks_like_construct():
                признак, объяснение = запись
                self._расхождение(признак, "`%s`: %s" % (t.value, объяснение), t.position)
            self._advance(); return self._new(ast.Name, t.value, pos=t.position)
        if self._at_op("("):
            return self._parse_paren()
        if self._at_op("["):
            return self._parse_list_or_comp()
        if self._at_op("{"):
            return self._parse_dict_or_comp()
        self._error("invalid syntax", t.position)

    def _looks_like_construct(self):
        """Правда ли, что текущее слово НАЧИНАЕТ питоновскую конструкцию, а не является обычным
        именем.

        Смотрим на следующий токен. После обычного имени в выражении может стоять оператор
        (`class = 5`, `import + 1`, `foo(del)`), конец строки или связка вроде `in`/`and`. А вот
        имя, число, строка или двоеточие сразу за именем в Typhon не встречаются нигде — это и
        есть след питоновской конструкции: `def f`, `import math`, `assert 1`, `try:`, `lambda:`.

        Такая проверка нужна, чтобы подсказка не срабатывала ложно: `def_count` лексер и так
        отдаёт одним именем, а `x.class` разбирается другим путём (после точки имя берётся
        напрямую), но `class = 5` обязано продолжать работать как присваивание."""
        nxt = self._peek(1)
        if nxt.type in (Tok.NUMBER, Tok.STRING, Tok.BYTES, Tok.FSTRING):
            return True
        if nxt.type == Tok.NAME:
            return nxt.value not in _CONTINUES_EXPRESSION
        return nxt.type == Tok.OP and nxt.value == ":"

    def _parse_paren(self):
        p = self._advance().position                      # (
        if self._at_op(")"):
            self._advance(); return self._new(ast.Tuple, [], pos=p)
        first = self._parse_star_or_expr(star_min_bp=_BP_COMPARE + 1)
        if self._at_name("for"):
            if isinstance(first, ast.Starred):
                self._error("iterable unpacking cannot be used in a comprehension", first.pos)
            # `(x for x in xs)` — генераторное выражение в своих скобках: сразу список
            gens = self._parse_comp_clauses()
            self._expect_op(")")
            return self._new(ast.ListComp, first, gens, pos=p)
        if self._at_op(","):
            elts = self._parse_display_elements(first, ")")
            return self._new(ast.Tuple, elts, pos=p)
        if isinstance(first, ast.Starred):
            self._error("cannot use starred expression here", first.pos)
        self._expect_op(")")
        return first                                 # просто группировка

    def _parse_list_or_comp(self):
        p = self._advance().position                      # [
        if self._at_op("]"):
            self._advance(); return self._new(ast.List, [], pos=p)
        first = self._parse_star_or_expr(star_min_bp=_BP_COMPARE + 1)
        if self._at_name("for"):
            if isinstance(first, ast.Starred):
                self._error("iterable unpacking cannot be used in a comprehension", first.pos)
            gens = self._parse_comp_clauses()
            self._expect_op("]")
            return self._new(ast.ListComp, first, gens, pos=p)
        elts = self._parse_display_elements(first, "]")
        return self._new(ast.List, elts, pos=p)

    def _parse_display_elements(self, first, closing):
        elts = [first]
        while self._at_op(","):
            self._advance()
            if self._at_op(closing):
                break
            elts.append(self._parse_star_or_expr(star_min_bp=_BP_COMPARE + 1))
        self._expect_op(closing)
        return elts

    def _parse_dict_or_comp(self):
        p = self._expect_op("{").position
        if self._at_op("}"):
            self._advance()
            return self._new(ast.Dict, [], [], pos=p)
        if self._at_op("**"):
            keys = [None]
            values = [self._parse_mapping_unpack(_BP_COMPARE + 1)]
        else:
            first = self._parse_star_or_expr(star_min_bp=_BP_COMPARE + 1)
            if not self._at_op(":"):
                if self._at_name("for"):
                    if isinstance(first, ast.Starred):
                        self._error("iterable unpacking cannot be used in a comprehension", first.pos)
                    gens = self._parse_comp_clauses()
                    self._expect_op("}")
                    return self._new(ast.SetComp, first, gens, pos=p)
                return self._new(ast.Set, self._parse_display_elements(first, "}"), pos=p)
            if isinstance(first, ast.Starred):
                self._error("cannot use starred expression as a dictionary key", first.pos)
            self._advance()
            value = self.parse_expr()
            if self._at_name("for"):
                gens = self._parse_comp_clauses()
                self._expect_op("}")
                return self._new(ast.DictComp, first, value, gens, pos=p)
            keys, values = [first], [value]
        while self._at_op(","):
            self._advance()
            if self._at_op("}"):
                break
            if self._at_op("**"):
                keys.append(None)
                values.append(self._parse_mapping_unpack(_BP_COMPARE + 1))
            else:
                keys.append(self.parse_expr())
                self._expect_op(":")
                values.append(self.parse_expr())
        self._expect_op("}")
        return self._new(ast.Dict, keys, values, pos=p)

    def _parse_comp_clauses(self):
        gens = []
        while self._at_name("for"):
            p = self._advance().position                  # for
            target = self._parse_target()
            self._check_target(target)
            self._expect_name("in")
            it = self.parse_expr(_BP_OR)             # источник: без тернарника и без 'for'/'if'
            ifs = []
            while self._at_name("if"):
                self._advance()
                ifs.append(self.parse_expr(_BP_OR))
            gens.append(self._new(ast.Comprehension, target, it, ifs, pos=p))
        return gens

    # ───────── f-строки ─────────

    def _parse_fstring(self, is_raw, template, pos, body_position):
        # Index physical lines once. Nested format fields can be parsed out of order.
        self.serotonin.stress(1)
        self.serotonin.stress_magnitude(len(template), 25)
        self.serotonin.stress(len(template))
        starts = [0]
        for offset, char in enumerate(template):
            if char == "\n":
                self.serotonin.stress(1)
                starts.append(offset + 1)

        def position_at(offset):
            self.serotonin.stress(len(starts).bit_length())
            line = bisect_right(starts, offset) - 1
            column = body_position.column if line == 0 else 1
            return Position(body_position.line + line, column + offset - starts[line])

        self.serotonin.stress(len(template))  # scan the template again to collect fields
        parts = []
        buf = []
        i = 0
        n = len(template)
        # в сырой f-строке (rf"…") литеральные куски берём как есть; иначе раскрываем escape
        decode = (lambda s: s) if is_raw else (lambda s: self._decode_escapes(s, pos))
        while i < n:
            c = template[i]
            if c == "\\" and not is_raw and template[i + 1:i + 3] == "N{":
                # \N{ИМЯ}: фигурные скобки — часть escape, а НЕ поле подстановки. Берём «\N{…}»
                # в литеральный буфер целиком; раскроет его _decode_escapes (через decode ниже).
                close = template.find("}", i + 3)
                if close == -1:
                    self._error("malformed \\N character escape", pos)
                buf.append(template[i:close + 1]); i = close + 1
                continue
            if c == "{":
                if i + 1 < n and template[i + 1] == "{":
                    buf.append("{"); i += 2; continue
                if buf:
                    parts.append(decode("".join(buf))); buf = []
                field_parts, i = self._parse_fstring_field(template, i + 1, pos, position_at)
                parts.extend(field_parts)
                continue
            if c == "}":
                if i + 1 < n and template[i + 1] == "}":
                    buf.append("}"); i += 2; continue
                self._error("f-string: single '}' is not allowed", pos)
            buf.append(c); i += 1
        if buf:
            parts.append(decode("".join(buf)))
        return self._new(ast.FString, parts, pos=pos)

    def _parse_fstring_field(self, template, start, pos, position_at):
        """Разобрать поле `{ … }` ЧЕСТНО. Один проход с КОРРЕКТНЫМ пропуском строковых литералов
        (экранирование `\\<символ>` и тройные кавычки) и учётом скобок находит, где КОНЧАЕТСЯ
        выражение, — первый на глубине скобок 0 терминатор: ':' (формат), '!r/!s/!a' (преобразование),
        отладочный '=' формы `{expr=}` или закрывающая '}'. Дальше текст выражения отдаётся
        настоящему разборщику (`_parse_embedded_expr`), он же и проверяет корректность. Возвращает
        (список_частей, next_i): обычно [FormattedValue]; для `{expr=}` — [литерал-«expr=», FV]."""
        pos = position_at(start - 1)
        n = len(template)
        i = start
        depth = 0
        expr_end = None
        while i < n:
            self.serotonin.stress(1)
            c = template[i]
            if c == "'" or c == '"':
                i = self._skip_string(template, i, n, pos)
                continue
            if c == "(" or c == "[" or c == "{":
                depth += 1; i += 1; continue
            if c == ")" or c == "]" or c == "}":
                if depth == 0:
                    if c == "}":
                        expr_end = i; break                  # закрывающая поля
                    self._error("f-string: unmatched parenthesis", pos)
                depth -= 1; i += 1; continue
            if depth == 0:
                if c == ":":
                    expr_end = i; break                      # начало указателя формата
                if (c == "!" and i + 1 < n and template[i + 1] in "rsa"
                        and (i + 2 >= n or template[i + 2] in ":}")):
                    expr_end = i; break                      # преобразование !r/!s/!a
                if (c == "=" and (i + 1 >= n or template[i + 1] != "=")
                        and (i == start or template[i - 1] not in "=!<>:")):
                    k = i + 1
                    while k < n and template[k] in " \t":
                        self.serotonin.stress(1)
                        k += 1
                    if k < n and template[k] in "}:!":
                        expr_end = i; break                  # отладочный '=' формы {expr=}
            i += 1
        if expr_end is None:
            self._error("f-string: expecting '}'", pos)

        term = template[expr_end]

        if term == "=":                                      # отладочная форма {expr=}
            marker = expr_end + 1                            # первый непробельный после '='
            while marker < n and template[marker] in " \t":
                self.serotonin.stress(1)
                marker += 1
            self.serotonin.stress(marker - start)
            debug_literal = template[start:marker]           # «expr=» с пробелами как в исходнике
            conv, spec, j = self._read_conv_spec(template, marker, n, pos, position_at)
            if conv is None and spec is None:
                conv = "r"                                   # {x=} без формата → repr
            value = self._parse_embedded_expr(template, start, expr_end, pos, position_at)
            fv = self._new(ast.FormattedValue, value, conv, spec, pos=pos)
            return [debug_literal, fv], j

        conv = None
        spec = None
        j = expr_end
        if term == "!":
            conv = template[j + 1]                           # r/s/a (проверено сканером)
            j += 2
        if j < n and template[j] == ":":
            spec, j = self._read_fstring_spec(template, j + 1, pos, position_at)
        if j >= n or template[j] != "}":
            self._error("f-string: expecting '}'", pos)
        value = self._parse_embedded_expr(template, start, expr_end, pos, position_at)
        return [self._new(ast.FormattedValue, value, conv, spec, pos=pos)], j + 1

    def _skip_string(self, template, i, n, pos):
        """`i` указывает на открывающую кавычку (' или "). Вернуть индекс ПОСЛЕ закрывающей кавычки.
        Корректно для одинарных/двойных И ТРОЙНЫХ кавычек; `\\<символ>` не даёт кавычке закрыть строку
        (верно и для сырых строк: слеш мешает закрытию в обоих случаях). Незакрытая строка → ошибка.
        Именно этого не делала прежняя наивная развёртка по кавычкам — ломалась на экранированной
        кавычке внутри строки поля, например {'a\'b'}."""
        q = template[i]
        if template[i + 1:i + 3] == q * 2:                   # тройная кавычка '''…''' / \"\"\"…\"\"\"
            j = i + 3
            while j < n:
                self.serotonin.stress(1)
                if template[j] == "\\":
                    j += 2; continue
                if template[j:j + 3] == q * 3:
                    return j + 3
                j += 1
            self._error("f-string: unterminated triple-quoted string", pos)
        j = i + 1                                            # одинарная/двойная
        while j < n:
            self.serotonin.stress(1)
            cc = template[j]
            if cc == "\\":
                j += 2; continue
            if cc == q:
                return j + 1
            j += 1
        self._error("f-string: unterminated string", pos)

    def _read_conv_spec(self, template, k, n, pos, position_at):
        """После отладочного '=' прочитать необязательные !преобразование и :формат, затем '}'.
        Вернуть (conv|None, spec|None, индекс_после_'}')."""
        while k < n and template[k] in " \t":
            k += 1
        conv = None
        spec = None
        if k < n and template[k] == "!":
            if k + 1 >= n or template[k + 1] not in "rsa":
                self._error("f-string: invalid conversion character: expected 's', 'r', or 'a'", pos)
            conv = template[k + 1]
            k += 2
        if k < n and template[k] == ":":
            spec, k = self._read_fstring_spec(template, k + 1, pos, position_at)
        if k >= n or template[k] != "}":
            self._error("f-string: expecting '}'", pos)
        return conv, spec, k + 1

    def _read_fstring_spec(self, template, start, pos, position_at):
        """Прочитать указатель формата после ':' до ЗАКРЫВАЮЩЕЙ '}' поля. Указатель — мини-f-строка:
        он может содержать вложенные поля `{expr[!conv][:spec]}`, которые ВЫЧИСЛЯЮТСЯ во время работы и
        собирают итоговую строку указателя (например, `{x:{width}.{prec}f}`). Литеральные куски
        указателя берутся КАК ЕСТЬ (без раскрытия escape — '.2f', '>10' и т.п. буквальны). Вложенные
        '{{'/'}}' дают литеральные '{'/'}'; одиночная '}' закрывает поле. Вернуть (указатель, индекс
        закрывающей '}'): указатель — обычная СТРОКА, если вложенных полей нет, иначе узел FString."""
        parts = []
        buf = []
        i = start
        n = len(template)
        while i < n:
            self.serotonin.stress(1)
            c = template[i]
            if c == "{":                                 # вложенное поле (без '{{'-экранирования:
                if buf:                                  # литеральная '{' в указателе всё равно невалидна)
                    parts.append("".join(buf)); buf = []
                self.depth += 1
                try:
                    self.serotonin.stress(depth_cost(self.depth))
                    field_parts, i = self._parse_fstring_field(template, i + 1, pos, position_at)
                finally:
                    self.depth -= 1
                parts.extend(field_parts)
                continue
            if c == "}":
                break                                    # одиночная '}' закрывает поле и указатель
            buf.append(c); i += 1
        if buf:
            parts.append("".join(buf))
        if all(isinstance(p, str) for p in parts):       # без вложенных полей — простая строка
            return "".join(parts), i
        return self._new(ast.FString, parts, pos=pos), i  # иначе — мини-шаблон, соберётся при работе

    def _parse_embedded_expr(self, template, start, end, pos, position_at):
        self.serotonin.stress(end - start)
        raw = template[start:end]
        text = raw.strip()                           # ведущие/хвостовые пробелы поля {  x  } — не отступ
        if text == "":
            self._error("f-string: valid expression required before '}'", pos)
        self.serotonin.stress(len(raw))
        leading = len(raw) - len(raw.lstrip())
        sub_tokens = tokenize(self.serotonin, text, origin=position_at(start + leading))
        sub = _Parser(self.serotonin, sub_tokens)
        sub.depth = self.depth                       # глубину продолжаем, не обнуляем
        return sub.parse_single_expression()

    def _decode_escapes(self, s, pos):
        """Раскрыть escape-последовательности в литеральной части f-строки (\\n, \\t, \\xHH…).
        Неизвестные escape оставляем как есть — это совпадает с поведением сырых строк для
        regex-подобных `\\d`, `\\w` и т.п."""
        self.serotonin.stress(len(s))  # scan even when no escape needs decoding
        if "\\" not in s:
            return s
        out = []
        i = 0
        n = len(s)
        while i < n:
            # ПОЛ ЗА ОБОРОТ. Раньше цикл разэкранирования не платил вовсе: списывали только
            # ветки с разбором числа (`\\x41`, `\\N{…}`), а обычный символ проходил бесплатно.
            # То есть существовал путь, где работа есть, а платы нет, — и длинная f-строка
            # из обычных символов разэкранировалась даром. Лексер платит за символ на своём
            # слое, но каждый слой обязан платить сам.
            self.serotonin.stress(1)                 # пол за оборот: плата за сам шаг
            c = s[i]
            if c != "\\":
                out.append(c); i += 1; continue
            if i + 1 >= n:
                out.append("\\"); break
            e = s[i + 1]
            if e in "01234567":
                j = i + 1                                # первая восьмеричная цифра
                k = j + 1
                while k < n and k < j + 3 and s[k] in "01234567":
                    k += 1
                out.append(chr(parse_int_digits(self.serotonin, s[j:k], 8, pos))); i = k
            elif e in _SIMPLE_ESCAPES:
                out.append(_SIMPLE_ESCAPES[e]); i += 2
            elif e in "xuU":
                width = {"x": 2, "u": 4, "U": 8}[e]
                hexs = s[i + 2:i + 2 + width]
                if len(hexs) == width and all(ch in "0123456789abcdefABCDEF" for ch in hexs):
                    out.append(chr(parse_int_digits(self.serotonin, hexs, 16, pos))); i += 2 + width
                else:
                    out.append("\\"); out.append(e); i += 2
            elif e == "N" and i + 2 < n and s[i + 2] == "{":
                close = s.find("}", i + 3)
                if close == -1:
                    self._error("malformed \\N character escape", pos)
                name = s[i + 3:close]
                self.serotonin.stress(1)                 # пол: плата за сам шаг
                self.serotonin.stress_magnitude(len(name), _ИМЯ_БИТ)
                self.serotonin.stress(len(name))         # плата за работу ∝ длине имени
                try:
                    out.append(unicodedata.lookup(name)); i = close + 1
                except KeyError:
                    self._error("unknown Unicode character name: %r" % name, pos)
            else:
                out.append("\\"); out.append(e); i += 2
        return "".join(out)


def _отказ(text):
    return text + " " + _ЭТО_НЕ_PYTHON
