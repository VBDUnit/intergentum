# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)

"""Описание языка для того, кто на нём пишет — человека или языковой модели.

## Зачем это существует

В соседнем дереве языковой модели дали описание библиотеки и попросили написать скрипт. Она
справилась, но написала всё **без тригонометрии**, вручную собирая то, что делается одной
функцией. `math` был доступен всё это время — полный, без импорта.

Она не узнала, потому что описания языка не существовало. И из общих слов «импорта нет»
следовал единственный логичный вывод: модулей нет. **Единственный способ узнать правду —
нарушить запрет:** написать `import math` и прочесть в тексте отказа, что модули доступны
без импорта.

Промах тихий: ошибки нет, результат получается — просто хуже и длиннее. Ни в тестах, ни в
логах не всплывает.

## Правило, ради которого модуль написан

    Всё, что агент может вызвать, должно быть перечислено там же, где перечислено
    остальное, что он может вызвать.

И перечислено МАШИННО — из тех же белых списков, по которым язык решает, что существует.
Список, написанный руками, отрывается от кода: именно так `math` и потерялся.

## Что собирается машинно

    builtins._REGISTRY        встроенные функции
    builtins._MODULES         модули (is_module смотрит СЮДА, других мест нет)
    builtins._STATICS         статические методы типов
    DANGER_math._DISPATCH     функции math
    DANGER_math._CONSTS       константы math
    DANGER_regex._RE_DISPATCH члены tre

Это ровно те словари, по которым работает язык: нет имени в `_REGISTRY` → «имя не
определено»; `math.sin` есть, потому что он в `_DISPATCH`. Отсюда двусторонняя гарантия:
**имя в промпте → оно вызывается; вызывается → оно в промпте.**

## Что осталось рукописным и почему

Правила языка, а не списки имён: подпрограммы и их ограничения, типы как значения, что
заблокировано и чем это заменить, отсутствие случайности, цена операций, невозвратность
потраченного при ошибке, возможности `tre` сверх питоновского `re`. Извлечь это машинно неоткуда — оно меняется
вместе с языком, а не вместе с реестрами.
"""

from . import builtins as _builtins
from .values import DANGER_decimal as _decimal
from .values import DANGER_math as _math
from .values import DANGER_regex as _regex


def _столбцами(имена, ширина=7, отступ="  "):
    """Разложить имена по строкам — иначе шестьдесят имён в одну строку никто не прочтёт."""
    имена = sorted(имена, key=lambda и: и.lower())
    строки = []
    for начало in range(0, len(имена), ширина):
        строки.append(отступ + "  ".join(имена[начало:начало + ширина]))
    return "\n".join(строки)


def _члены_модуля(имя):
    """Члены модуля из его собственного словаря диспетчеризации.

    Модуль, устройство которого этой функции неизвестно, всё равно попадает в промпт — с
    пометкой вместо списка. Промолчать было бы хуже: пишущий хотя бы узнает, что модуль
    есть, а мы увидим пометку в тексте и допишем разбор."""
    if имя == "math":
        return sorted(set(_math._DISPATCH) | set(_math._CONSTS))
    if имя == "re":
        return sorted(_regex._RE_DISPATCH)
    return None


def _functions():
    встроенные = _столбцами(_builtins._REGISTRY)

    статики = []
    for тип in sorted(_builtins._STATICS):
        for метод in sorted(_builtins._STATICS[тип]):
            статики.append("%s.%s" % (тип, метод))

    # Статики — часть ТОГО ЖЕ раздела, поэтому склеиваются в один кусок, а не добавляются
    # отдельным: куски разделяются горизонтальной чертой, и отдельный кусок разорвал бы
    # список встроенных пополам.
    раздел = ("## BUILT-IN FUNCTIONS\n\nAvailable immediately, no import:\n\n```\n"
              + встроенные + "\n```\n")
    if статики:
        раздел += ("\nPlus these type-level helpers, called on the type itself:\n\n```\n"
                   + _столбцами(статики, ширина=4) + "\n```\n")
    return раздел


def _modules():
    модули = sorted(имя for имя in _builtins.import_modules() if имя != "tre")

    # ── модули ──
    заголовок = " AND ".join("`%s`" % м for м in модули)
    блок = ["## \u26a0 MODULES: %s \u2014 AVAILABLE TO THE SCRIPT\n" % заголовок]
    for модуль in модули:
        члены = _члены_модуля(модуль)
        описание = _ОПИСАНИЕ_МОДУЛЯ.get(модуль, "")
        if члены is None:
            блок.append("**`%s`** \u2014 present and callable, but this description does not "
                        "yet list its members. Ask before relying on it.\n" % модуль)
            continue
        блок.append("**`%s`**%s\n\n```\n%s\n```\n"
                    % (модуль, описание,
                       _столбцами(["%s.%s" % (модуль, ч) for ч in члены], ширина=5)))
    блок.append(_ВРЕЗКА_ПРО_МОДУЛИ)
    return "\n".join(блок)


def section(name):
    """Часть языковой справки с актуальными именами из словарей исполнителя."""
    if name == "builtins":
        return _functions()
    if name == "imports":
        return _modules()
    if name == "errors":
        from .exception_catalog import PARENTS
        return _ОШИБКИ + "\n---\n\nSupported virtual exception types: " + ", ".join(PARENTS)
    if name == "speed":
        return _ЦЕНА % _decimal.CAP
    return {"syntax": _ЯЗЫК, "regex": _РЕГУЛЯРНЫЕ_ВЫРАЖЕНИЯ, "calls": _ЧЕГО_НЕТ,
            "types": _TYPES, "limits": _LIMITS}[name]


def get_language_prompt():
    """Полная справка в том же порядке и с теми же разделителями, что и прежде."""
    parts = [section(key) for key in ("syntax", "builtins", "imports", "regex")]
    parts.append("\n\n".join(section(key) for key in ("calls", "types", "limits")))
    parts.extend((section("speed"), section("errors")))
    return "\n---\n\n".join(parts)


# ═══════════════════════ рукописные части ═══════════════════════

# ⚠ Подача — «это Python, запрещено всё, кроме перечисленного» (письмо модулей 12.11, норма
# канона v26.195): природу языка не называть, с Python не противопоставлять, о цене и пределе
# не говорить. Сторожа — `test_language_prompt.ПодачаКакУHeavy` и `error_text_lint`.
_ЯЗЫК = """# PYTHON IN THIS ENVIRONMENT

You are writing a Python script. In this environment everything is forbidden except what is
listed below. As on any shared server, a run here gets a fixed share of time and memory.

## WHAT IS THERE

```
values          int, float, str, bytes, bool, None, Decimal
                list, dict, set, tuple
control         if / elif / else, for / else, while / else, break, continue, pass
keywords        data.decode(encoding="utf-8", errors="replace"), items.sort(reverse=True),
                min(items, default=None), max(items, default=None), enumerate(iterable=items, start=1)
                ternary:  a if cond else b
operators       + - * / // % **, comparisons, and / or / not, in / not in
                bitwise:  & | ^ ~ << >>
                chained comparisons:  0 < x < 10
                walrus:  if (n := len(xs)) > 3:
                slices: s[::-1], a[1:3] = items, a[::2] = matching_items
del             del x, del xs[i], del xs[i:j], del d[k]
comprehensions  [f(x) for x in xs if cond], and the dict/set forms, nested
f-strings       f"{x}", f"{x:>10}", f"{x!r}", f"{x:05d}", f"{x:,}"
%-formatting    "%s: %5.2f" % (name, x), "%(n)d" % d
generators      sum(x * x for x in xs) -- computed at once, as a list
methods         every method of the built-in types
```

Identifiers may be in any language, including Cyrillic: `счёт = 5` works.
"""

_ОПИСАНИЕ_МОДУЛЯ = {
    "math": " \u2014 the full module:",
    "re": " \u2014 regular expressions, available with `import re`:",
}

_ВРЕЗКА_ПРО_МОДУЛИ = """> Use `math` directly and `import re` for regular expressions.
> `tre` remains available for existing scripts. Imports are allowed in module-level blocks.
> Import inside def (including eval/exec called there), relative import and import * are blocked.
> No external code is loaded. An unavailable module raises ModuleNotFoundError;
> a missing public imported member raises ImportError.
"""

# ⚠ Каждая конструкция ниже ПРОВЕРЕНА ЗАПУСКОМ на этом дереве. Обещать несуществующее хуже,
# чем промолчать: читатель напишет по обещанию и получит отказ на середине скрипта.
_РЕГУЛЯРНЫЕ_ВЫРАЖЕНИЯ = """## REGULAR EXPRESSIONS

Use `re.search("a+", "bbaaa").group()` to get `"aaa"`. Compiled patterns have their
own search and match methods. Supported constructs include named groups `(?P<x>...)`,
lookahead, lookbehind, conditional groups, recursion `(?R)`, and numbered group
calls `(?1)`. Use atomic groups `(?>...)` or possessive quantifiers such as `a++`
to avoid reconsidering matched text when that suits the pattern.
"""

_ЧЕГО_НЕТ = """## SUBROUTINES

```
def name(a, b):        declare -- TOP LEVEL ONLY, no nested definitions
    return a + b       `return` gives the value...

def other():
    41 + 1             ...but is optional: without it the LAST EXPRESSION is the value

global counter         inside a function: write to an outer variable
```

In `def f(a, *rest, width=2, color, **options)`, rest is a tuple, width and color
are passed by name, and options collects other names in a fresh dict. Use a bare
`*` to require names without collecting extra positions. For calls, use
`f(*items, **options)`. Named argument keys are strings and each name may occur once.
Build collections with `[*items]`, `(*items,)`, `{*items}` and `{**options}`.
A later dictionary entry replaces an earlier value for the same key.
Merge two dictionaries with `defaults | overrides`. To update the original, use
`defaults |= changes`, where changes can also be an iterable of key/value pairs.
Matrix multiplication with `@` is unavailable here.
Defaults are evaluated once when def executes; a forward call must supply any defaults not yet initialized.
`dict(color="red", width=2)` also accepts named items.
A function is **not a value**: you cannot store it in a variable, pass it, or return it --
only call it.

**Order does not matter.** Functions are collected before the script runs, so a function
declared at the bottom can be called from the top.

**Recursion is shallow here: about 22 levels, fewer if the body is complex.** A nested
expression inside the body counts toward the same depth: with heavy arithmetic in the body a
function that calls itself stops after about 10 levels. Ordinary procedural code -- loops,
helpers, straight-line logic -- is unaffected. For genuinely recursive work -- walking a tree,
a graph, nested data, backtracking, divide-and-conquer -- use a loop with your own stack:

```
stack = [root]
while stack:
    node = stack.pop()
    ...                # work with node
    stack.extend(node["children"])
```

**Variables.** Reading an outer variable needs no declaration;
**writing** to one needs `global`. Plain assignment inside a function creates a local:

```
n = 0
def bump():
    n = n + 1          <- ERROR: `n` is local here, read before assignment
def bump_right():
    global n           <- this is what you want
    n = n + 1
```

**`exit(value)` ends the WHOLE script**, even from inside a function. `return` leaves only
the current call. The difference matters.

**Deeply nested DATA stops the same way.** `node = [node]` repeated a hundred times does not
finish -- no traversal yet. So a hundred-level tree cannot be walked at all, neither by
recursion nor by a loop: it cannot even be built. Keep data shallow, or flatten it."""

_TYPES = """## TYPES ARE VALUES

```
type(x)                     returns a TYPE, not a string
type(x) == int              works
isinstance(x, int)          works
isinstance(x, (int, str))   works -- a tuple of types
str(int)                    "<class 'int'>"
int("5")                    same name, called: type and conversion are one thing
```

Types are ordinary values: compare them, print them, put them in a variable or a list. What
you cannot do is create new types or inspect private attributes. Ordinary types match exactly;
virtual exceptions have a fixed inheritance hierarchy. The existing static methods also work
through a type value, e.g. T=float; T.fromhex("1"). Methods cannot be stored as values.

**The full set of type names:**

```
none  bool  int  float  str  bytes  list  tuple  dict  set  decimal
range  enumerate  zip  reversed  Pattern  Match
```

WARNING: **two of those names are not what you might reach for.**

```
none         the name of the EMPTY TYPE. The empty value is `None` (capital N)
decimal      the name of the decimal TYPE. A number is `Decimal("1.5")` (capital D)
```

Both are valid values -- `x = none` assigns the type -- but if you wanted the empty value or
an exact number, you wanted the capitalised name.
"""

_LIMITS = """## WHAT IS BLOCKED

```
lambda        blocked \u2014 a function is not a value here
class         blocked: no classes, no custom types
files         blocked: no open(), no paths, no file system of any kind
network       blocked
time          blocked: no clock, no date, no sleep
randomness    blocked: no random module and no seed \u2014 see below
```

### `print` is your only debugger

```
print("checkpoint", x)      output appears AS THE SCRIPT RUNS
```

There is no console and no step-by-step execution: `print` is the only way to see what is
happening inside. Output appears **while the script is still running**, and the whole of it
is also returned at the end.

WARNING: **print at chosen points, not inside hot loops.** Printing in a loop slows the whole
run down sharply. Output is for debugging: a couple of thousand lines in one run is fine, a
megabyte will not get through.

### No randomness: use a sine hash

\u26a0 **`hash()` will NOT do.** Here `hash(5)` is `5`, and consecutive inputs give
consecutive outputs \u2014 the hash is deterministic and order-preserving. Used as noise it
produces straight rows:

```
[hash(i) % 100 for i in range(6)]                              ->  [0, 1, 2, 3, 4, 5]
```

**Use the sine trick instead** \u2014 the classic shader one-liner, and `math` is right here:

```
[int(math.sin(i * 12.9898) * 43758.5453) % 100 for i in range(6)]  ->  [0, 79, 84, 97, 28, 88]
```

```
for i in range(200):
    x = int(math.sin(i * 12.9898) * 43758.5453) % 800
    y = int(math.sin(i * 78.2330) * 12345.6789) % 600
```

Do not hand-roll a linear congruential generator either: it produces visible regular
patterns, and you will spend attempts tuning the multipliers.

### Inspecting the allowed interface and handling errors

`dir(obj)` lists public members; `hasattr(obj, name)` checks declared availability without
calling a getter. `getattr(obj, name)` reads the same declared value as dot access. Use
`getattr(obj, name, default)` for a fallback when the member is missing. Other errors
propagate. Names starting or ending with _ are forbidden. Call methods directly, for example
`obj.method(...)`.

Use ordinary try/except/else/finally, raise (including bare raise and raise ... from), and assert.
Catch matching virtual exception types, tuples of them, or use bare except last. The binding
in except ... as e is deleted on exit. str(e), repr(e), e.args and type(e) are available.
else runs only after normal completion; finally runs on ordinary errors and control transfers.
Infrastructure stops cannot be caught or resumed and do not execute guest finally.
Exception objects cannot be returned to the host: return safe data such as str(e) instead.
ExceptionGroup and except* remain blocked. There are no files or resource managers.

"""

# Советы по скорости — без слов о цене и пределе (письмо модулей 12.11): из «цены» и
# «предела» агент выводит расходуемый счётчик.
#
# Оговорка про обычную работу обязательна: без неё пишущий начнёт микрооптимизировать
# нормальный код — лепить всё в одно выражение, избегать промежуточных переменных, — и
# вложенность вырастет, а это ровно то, что медленно.
_ЦЕНА = """## WRITING FAST CODE

An endless loop does not hang the machine: it stops.

**Ordinary work has room: straightforward scripts finish with plenty to spare. Do not
micro-optimise** \u2014 what slows a run down is depth, size and stubborn repetition, not the
number of plain steps.

**Keep in mind:**

**Deep nesting is slow.** Work grows with nesting depth, and faster than linearly. Flat
loops are far faster than nested ones.

**Size matters too.** Long strings, big collections and huge integers take work in proportion
to their size \u2014 sometimes more. `10 ** 100000` stops while its size is being estimated,
before any memory is allocated.

**Taking from the front of a list.** `xs.pop(0)` and `xs.insert(0, x)` move every element
after that place, so draining a long list from the front takes the square of its length in
steps. Walk it with an index, or take from the end with `xs.pop()`.

**An error ends the run, and nothing done before it comes back.** Trying a method to see
whether it exists throws away the whole run up to that point. Read the lists above instead of
probing.

`Decimal` is exact decimal arithmetic, up to %d significant digits \u2014 use it where float
rounding would show, and plain `float` where it would not: `float` is far faster. `Decimal`
has no methods here (no `sqrt`, `quantize`) and no non-integer powers; `math.sqrt(x)` gives a
float.
"""

_ОШИБКИ = """## ERRORS TELL YOU WHAT TO DO

When something is missing, the message says so plainly and usually suggests the way around
it: what to write instead of `lambda`, that the modules need no import, how to check a condition
instead of catching an error, what to use instead of a type annotation.

Read them: they are written to be acted on, not just to refuse.
"""
