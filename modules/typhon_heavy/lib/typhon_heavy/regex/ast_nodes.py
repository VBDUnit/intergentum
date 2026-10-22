# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)

"""
Слой 7 — узлы дерева (AST) разобранного регекс-паттерна.

Парсер строит из строки-паттерна дерево этих узлов; компилятор (следующая ступень) переведёт его в
байткод. Узлы «глупые» — только хранят поля, без логики матчинга (как и узлы языка, слой 4).

У каждого узла есть `_tag` (короткое имя) и `_fields`; общий `to_tuple()` даёт компактный кортежный
слепок для тестов и отладки (позиция в слепок не входит). Равенство — по полям (без позиции).
"""


def _conv(x):
    """Рекурсивно в кортеж: узел → его to_tuple(), список → кортеж элементов, прочее — как есть."""
    if isinstance(x, RxNode):
        return x.to_tuple()
    if isinstance(x, list):
        return tuple(_conv(e) for e in x)
    return x


class RxNode:
    _tag = "?"
    _fields = ()

    def __init__(self, *args, pos=None):
        if len(args) != len(self._fields):
            raise TypeError("internal error: %s expects fields %r, got %d" % (type(self).__name__, self._fields, len(args)))
        for name, value in zip(self._fields, args):
            setattr(self, name, value)
        self.pos = pos

    def to_tuple(self):
        return (self._tag,) + tuple(_conv(getattr(self, f)) for f in self._fields)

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


# ─────────────────────────── атомы ───────────────────────────

class Literal(RxNode):
    """Один символ-литерал: `a`, экранированное `\\.`, управляющее `\\n`."""
    _tag = "lit"
    _fields = ("ch",)


class AnyChar(RxNode):
    """Точка `.` — любой символ (учёт перевода строки — флаг DOTALL на матче)."""
    _tag = "any"
    _fields = ()


class CharClass(RxNode):
    """Класс символов `[...]`/`[^...]` и одиночные сокращения `\\d \\w \\s` (как класс из одного пункта).

    `items` — список кортежей: ("ch", c) | ("range", lo, hi) | ("shorthand", k), k ∈ {d,w,s,D,W,S} |
    ("prop", имя, negate) — общая категория Юникода \\p{имя}/\\P{имя} (negate для \\P).
    `negated` — для `[^...]`.
    """
    _tag = "class"
    _fields = ("negated", "items")


class Anchor(RxNode):
    """Якорь нулевой ширины: kind ∈ {line_start `^`, line_end `$`, word_boundary `\\b`,
    not_word_boundary `\\B`, string_start `\\A`, string_end `\\Z`, word_start `\\m`, word_end `\\M`,
    search_start `\\G` (позиция, с которой начат поиск)}."""
    _tag = "anchor"
    _fields = ("kind",)


class Keep(RxNode):
    """`\\K`: сбросить начало совпадения в текущую позицию (всё слева потреблено, но не входит в спан).
    Компилируется в перезапись начала группы 0 (SAVE 0)."""
    _tag = "keep"
    _fields = ()


class Backref(RxNode):
    """Обратная ссылка: `ref` — целое (`\\1`) или строка (именованная, `(?P=name)`)."""
    _tag = "backref"
    _fields = ("ref",)


class Call(RxNode):
    """Вызов подпрограммы по НОМЕРУ (база рекурсии): ref=0 — весь паттерн `(?R)`, ref=k — группа k
    `(?k)`. Имя `(?&имя)` парсер резолвит в номер заранее. Компилятор превращает в опкод CALL и кладёт
    подпрограмму в общий реестр Program.subprograms."""
    _tag = "call"
    _fields = ("ref",)


# ─────────────────────────── составные ───────────────────────────

class Empty(RxNode):
    """Пустое совпадение: пустая ветка альтернативы `a|` или пустая группа `()`."""
    _tag = "empty"
    _fields = ()


class Concat(RxNode):
    """Последовательность узлов подряд: `abc`."""
    _tag = "concat"
    _fields = ("nodes",)


class Alternate(RxNode):
    """Альтернатива: `a|b|c`."""
    _tag = "alt"
    _fields = ("branches",)


class Repeat(RxNode):
    """Квантор: `node` повторяется от `min` до `max` раз. max=None — бесконечность (`*`,`+`,`{n,}`).
    `mode` ∈ {"greedy","lazy","possessive"}: жадный (по умолчанию), ленивый `*?`,`+?`,`??`,`{n,m}?`,
    или притяжательный `*+`,`++`,`?+`,`{n,m}+` (жадный БЕЗ отката — компилируется атомарно, барьер
    бэктрекинга, как Atomic-группа)."""
    _tag = "repeat"
    _fields = ("node", "min", "max", "mode")


class Group(RxNode):
    """Группа: `capturing` — захватывающая ли; `index` — номер захвата (0 у незахватной);
    `name` — имя или None; `node` — содержимое."""
    _tag = "group"
    _fields = ("capturing", "index", "name", "node")


class Lookaround(RxNode):
    """Окружение нулевой ширины: `behind` — назад ли (lookbehind); `negate` — отрицательное ли;
    `node` — содержимое. `(?=)`/`(?!)`/`(?<=)`/`(?<!)`."""
    _tag = "look"
    _fields = ("behind", "negate", "node")


class Atomic(RxNode):
    """Атомарная группа `(?>...)`: матчит содержимое и «запирает» — отката внутрь нет. Незахватывающая.
    Притяжательный квантор `x*+` семантически эквивалентен `(?>x*)`: обе ставят барьер бэктрекинга и
    компилируются одинаково."""
    _tag = "atomic"
    _fields = ("node",)


class Conditional(RxNode):
    """Условная группа `(?(id)yes|no)`: если группа `ref` (номер или имя) совпала — матчить `yes`,
    иначе `no`. `ref` — целое или строка; `yes`/`no` — узлы (отсутствующая ветка `no` = Empty)."""
    _tag = "cond"
    _fields = ("ref", "yes", "no")


class Scoped(RxNode):
    """Локальная область действия флагов матчинга `(?ims:...)`/`(?i-s:...)`/`(?-i:...)`.
    `on`/`off` — множества флагов {i,m,s}, включаемых/выключаемых на `node`. Флаг `x` (verbose) —
    парсерный (влияет на разбор тела), сюда НЕ попадает: компилятору/ВМ он не нужен."""
    _tag = "scoped"
    _fields = ("on", "off", "node")


class Define(RxNode):
    """Блок определений `(?(DEFINE)...)`: объявляет подшаблоны (обычно именованные группы) для вызова
    через `(?&имя)`/`(?N)`, но САМ не матчит — ведёт себя как пустота (zero-width, совпадает всегда,
    ноль символов). Группы внутри НУМЕРУЮТСЯ как обычно (считаются в общем счёте), но на месте блока не
    захватывают (в результате остаются None). `body` — тело-определения (узел)."""
    _tag = "define"
    _fields = ("body",)
