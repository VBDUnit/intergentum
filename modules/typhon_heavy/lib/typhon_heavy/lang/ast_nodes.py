# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)

"""
Узлы дерева разбора (слой 4).

Парсер строит из токенов дерево из этих узлов, интерпретатор (слой 5) его обходит.
У каждого узла есть позиция `pos` (откуда он в исходнике) — по ней показываются ошибки.

Узлы намеренно «глупые»: только хранят поля, никакой логики. У каждого класса есть
кортеж `_fields` с именами полей — по нему работает общий `repr` (он же годится как
устойчивый слепок дерева для тестов; позиция в слепок не входит).
"""


class Node:
    _fields = ()

    def __init__(self, *args, pos=None):
        if len(args) != len(self._fields):
            raise TypeError("internal error: %s expects fields %r, got %d" % (type(self).__name__, self._fields, len(args)))
        for name, value in zip(self._fields, args):
            setattr(self, name, value)
        self.pos = pos

    def __repr__(self):
        inner = ", ".join("%s=%r" % (f, getattr(self, f)) for f in self._fields)
        return "%s(%s)" % (type(self).__name__, inner)

    def __eq__(self, other):
        if type(self) is not type(other):
            return NotImplemented
        return all(getattr(self, f) == getattr(other, f) for f in self._fields)

    def __ne__(self, other):
        result = self.__eq__(other)
        return result if result is NotImplemented else not result


# ─────────────────────────── верх ───────────────────────────

class Module(Node):
    _fields = ("body",)            # список инструкций


# ─────────────────────────── инструкции ───────────────────────────

class Assign(Node):
    _fields = ("targets", "value")  # targets: список целей (a = b = value); value: выражение

class AugAssign(Node):
    _fields = ("target", "op", "value")   # a += b ; op — строка вроде "+="

class If(Node):
    _fields = ("test", "body", "orelse")  # body, orelse — списки инструкций (orelse может быть пуст)

class While(Node):
    _fields = ("test", "body", "orelse")

class For(Node):
    _fields = ("target", "iter", "body", "orelse")  # target — Name или Tuple имён

class Break(Node):
    _fields = ()

class Continue(Node):
    _fields = ()

class Pass(Node):
    _fields = ()

class FuncDef(Node):
    """Объявление подпрограммы. Только на нулевом уровне.

    ⚠ Цель — процедурное программирование в стиле VB6, а не питоновские функции. Нет
    декораторов и вложенных объявлений. Дефолты — выражения defaults,
    выровненные по params; None означает обязательный параметр. Возникает вопрос
    «а делать ли X, ведь в Python оно есть» — сверяемся с VB6, и почти всегда ответ «нет».
    """
    # params[:positional_count] accept positions, remaining fixed parameters require names.
    _fields = ("name", "params", "body", "defaults", "positional_count", "vararg", "kwarg")

class Return(Node):
    """Возврат из подпрограммы. `value` может быть None — тогда функция вернёт `none`.

    Необязателен: без него значением функции становится ЕЁ ПОСЛЕДНЕЕ ВЫРАЖЕНИЕ, как у
    скрипта целиком. Так уже устроен язык, и модель напишет `return` инстинктивно —
    поддержаны оба способа."""
    _fields = ("value",)

class Global(Node):
    """`global a, b` — писать во внешние имена.

    Без него присваивание внутри функции создаёт локальную переменную, как в Python.
    Эта семантика у языковых моделей в весах, поэтому следуем ей, а не VB6, где
    присваивание внутри процедуры пишет в модульную переменную."""
    _fields = ("names",)


class Delete(Node):
    """`del цель, цель2` (0.10.0, флаг запуска `allow_del`).

    `targets` — список целей в порядке записи: Name, Subscript (индекс или срез), Attribute,
    либо Tuple/List из таких же (`del (a, b)`, `del [a, b]` — как в Python). Удаляются слева
    направо; ошибка на второй цели оставляет первую удалённой — как в Python.
    """
    _fields = ("targets",)


class ExprStmt(Node):
    _fields = ("value",)           # выражение как инструкция


class Try(Node):
    _fields = ("body", "handlers", "orelse", "finalbody")

class ExceptHandler(Node):
    _fields = ("type", "target", "body")

class Raise(Node):
    _fields = ("value", "cause")

class Assert(Node):
    _fields = ("test", "message")


class With(Node):
    """`with A as a, B: тело` — как `using` в C#: на выходе из блока объекты закрываются.

    `items` — список `WithItem` в порядке записи: входят слева направо, выходят справа налево.
    """
    _fields = ("items", "body")


class WithItem(Node):
    _fields = ("expr", "target")    # target — Name или None (`with A:` без имени)


class Import(Node):
    """`import a.b as c, d` — `names`: список (полное имя через точку, прозвище или None)."""
    _fields = ("names",)


class ImportFrom(Node):
    """`from модуль import a as b, c` — `module`: имя через точку; `names`: список (имя, прозвище
    или None); `*` — имя `"*"` (отказ при исполнении, с перечнем); `level` — число точек
    относительного импорта (отказ при исполнении)."""
    _fields = ("module", "names", "level")


# ─────────────────────────── выражения ───────────────────────────

class BinOp(Node):
    _fields = ("left", "op", "right")     # op — строка: "+", "*", "**", "<<" и т.д.

class UnaryOp(Node):
    _fields = ("op", "operand")           # op — "+", "-", "~", "not"

class BoolOp(Node):
    _fields = ("op", "values")            # op — "and"/"or"; values — список (>=2)

class Compare(Node):
    _fields = ("left", "ops", "comparators")   # цепочка: a<b<=c → left=a, ops=["<","<="], comparators=[b,c]

class IfExp(Node):
    _fields = ("body", "test", "orelse")  # body if test else orelse (тернарник)

class Call(Node):
    _fields = ("func", "args", "keywords")  # args — позиционные; keywords — Keyword или MappingUnpack

class Keyword(Node):
    _fields = ("arg", "value")            # именованный аргумент: arg=value ; arg — строка-имя

class MappingUnpack(Node):
    _fields = ("value",)                  # **value в вызове или словаре

class Subscript(Node):
    _fields = ("value", "index")          # value[index]; index — выражение, Slice или Tuple

class Slice(Node):
    _fields = ("lower", "upper", "step")  # value[lower:upper:step]; части могут быть None

class Attribute(Node):
    _fields = ("value", "attr")           # value.attr ; attr — строка-имя

class Name(Node):
    _fields = ("id",)                     # идентификатор

class Const(Node):
    _fields = ("value",)                  # True / False / None

class Num(Node):
    _fields = ("value",)                  # готовое int или float

class Str(Node):
    _fields = ("value",)                  # готовая строка

class Bytes(Node):
    _fields = ("value",)                  # готовые bytes

class FString(Node):
    _fields = ("parts",)                  # список: строки-литералы и узлы FormattedValue вперемешку

class FormattedValue(Node):
    _fields = ("value", "conversion", "format_spec")
    # value — выражение; conversion — None/"r"/"s"/"a" (из !r и т.п.); format_spec — строка или None (из :…)

class List(Node):
    _fields = ("elts",)

class Tuple(Node):
    _fields = ("elts",)

class Starred(Node):
    _fields = ("value",)                  # *value при сборке или присваивании
    # При присваивании первые цели получают по одному элементу, звёздочка — СПИСОК из
    # остатка, хвостовые цели — последние (Evaluator._unpack).

class Dict(Node):
    _fields = ("keys", "values")          # None в keys обозначает MappingUnpack в values

class NamedExpr(Node):
    _fields = ("target", "value")         # морж: target := value ; target — Name

class ListComp(Node):
    _fields = ("elt", "generators")       # [elt for ... ] ; generators — список Comprehension

class DictComp(Node):
    _fields = ("key", "value", "generators")   # {key: value for ...}

class Set(Node):
    _fields = ("elements",)               # {e1, e2, ...} ; пустого set-литерала нет — {} это словарь

class SetComp(Node):
    _fields = ("elt", "generators")       # {elt for ...}

class Comprehension(Node):
    _fields = ("target", "iter", "ifs")   # for target in iter [if cond ...]
