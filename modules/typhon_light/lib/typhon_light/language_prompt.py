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
    if имя == "tre":
        return sorted(_regex._RE_DISPATCH)
    return None


def get_language_prompt():
    """Полное описание языка для того, кто на нём пишет.

    Списки имён собираются из белых списков при каждом вызове, поэтому текст не может
    отстать от кода: добавленный модуль или встроенная функция появляются здесь сами."""
    встроенные = _столбцами(_builtins._REGISTRY)
    модули = sorted(_builtins._MODULES)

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
    куски = [_ЯЗЫК, раздел]

    # ── модули ──
    заголовок = " AND ".join("`%s`" % м for м in модули)
    блок = ["## \u26a0 MODULES: %s \u2014 ALREADY HERE, NO IMPORT\n" % заголовок]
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
    куски.append("\n".join(блок))

    куски.append(_TRE_СВЕРХ_RE)
    куски.append(_ЧЕГО_НЕТ)
    куски.append(_ЦЕНА % _decimal.CAP)
    куски.append(_ОШИБКИ)
    return "\n---\n\n".join(куски)


# ═══════════════════════ рукописные части ═══════════════════════

_ЯЗЫК = """# THE LANGUAGE

You are writing a script in a small language. It looks like a subset of Python and behaves
like Python where it exists at all.

## WHAT IS THERE

```
values          int, float, str, bytes, bool, none, Decimal
                list, dict, set, tuple
control         if / elif / else, for, while, break, continue, pass
                ternary:  a if cond else b
operators       + - * / // % **, comparisons, and / or / not, in / not in
                bitwise:  & | ^ ~ << >>
                chained comparisons:  0 < x < 10
                walrus:  if (n := len(xs)) > 3:
                slicing:  s[1:5], s[::-1], s[::2]
del             del x, del xs[i], del xs[i:j], del d[k]
comprehensions  [f(x) for x in xs if cond], and the dict/set forms, nested
f-strings       f"{x}", f"{x:>10}", f"{x!r}", f"{x:05d}", f"{x:,}"
%-formatting    "%s: %5.2f" % (name, x), "%(n)d" % d
generators      sum(x * x for x in xs) -- computed at once, as a list
methods         every method of the built-in types, as in Python
```

Identifiers may be in any language, including Cyrillic: `счёт = 5` works.
"""

_ОПИСАНИЕ_МОДУЛЯ = {
    "math": " \u2014 works exactly as in Python:",
    "tre": " \u2014 regular expressions. `tre.search(\"a+\", \"bbaaa\")` finds `\"aaa\"`:",
}

_ВРЕЗКА_ПРО_МОДУЛИ = """> **This is the single most common thing people miss.** There is no `import` in this
> language, and the natural conclusion \u2014 "so there are no modules" \u2014 is WRONG. The modules
> listed above are always present, fully working, and need no import. Write `math.sin(x)`
> directly.
"""

# ⚠ Каждая конструкция ниже ПРОВЕРЕНА ЗАПУСКОМ на этом дереве. Обещать несуществующее хуже,
# чем промолчать: читатель напишет по обещанию и получит отказ на середине скрипта.
_TRE_СВЕРХ_RE = """## `tre` IS MORE THAN PYTHON'S `re`

Everything from `re` works \u2014 groups, named groups `(?P<x>...)`, backreferences, lazy
quantifiers `a+?`, intervals `a{2,3}`, character classes, anchors, inline flags `(?i)`,
lookahead `(?=...)` / `(?!...)`, lookbehind `(?<=...)`.

**And these, which `re` does not have at all:**

```
(?>...)          atomic group      tre.findall("(?>a+)b", "aaab")
a*+  a++  a?+    possessive        tre.findall("a++b", "aaab")
(?(1)yes|no)     conditional       tre.findall("(a)?(?(1)b|c)", "ab")
(?R)             whole-pattern recursion    tre.match("a(?R)?z", "aazz")
(?1)             subroutine call            tre.match("(a)(?1)", "aa")
```

This is PCRE-level, not `re`-level.

**Why it matters for you:** atomic groups and possessive quantifiers are the standard defence
against catastrophic backtracking. A pattern like `(a+)+b` can explode on a long input;
`(?>a+)+b` and `a++b` cannot. If you write a regex over data you did not produce yourself,
prefer the possessive form \u2014 it is available here, and in plain `re` it is not.
"""

_ЧЕГО_НЕТ = """## SUBROUTINES

```
def name(a, b):        declare -- TOP LEVEL ONLY, no nested definitions
    return a + b       `return` works as in Python...

def other():
    41 + 1             ...but is optional: without it the LAST EXPRESSION is the value

global counter         inside a function: write to an outer variable
```

Think procedural programming, 1980s-90s style: subroutines, and that is all. No decorators,
no default values, no `*args`, no keyword arguments, no nested definitions, no closures.
A function is **not a value**: you cannot store it in a variable, pass it, or return it --
only call it.

**Order does not matter.** Functions are collected before the script runs, so a function
declared at the bottom can be called from the top.

**Recursion is shallow here.** Every level of nesting costs more than the one above it, so a
function that calls itself stops a couple of dozen levels deep. For anything deeper -- walking
a tree, a graph, nested data -- use a loop with your own stack:

```
stack = [root]
while stack:
    node = stack.pop()
    ...                # work with node
    stack.extend(node["children"])
```

**Variables work exactly as in Python.** Reading an outer variable needs no declaration;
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

WARNING: **recursion is shallow -- 22 levels measured, and fewer if the body is complex.**
Every level costs exponentially more, and a nested expression inside the body counts toward
the same depth: with heavy arithmetic in the body the limit drops to about 10.

This is a deliberate trade-off, not an oversight. Ordinary procedural code -- the kind that
makes up the vast majority of scripts -- is unaffected: loops, helpers, straight-line logic
all run freely. What suffers is genuinely recursive algorithms: tree walks, backtracking,
divide-and-conquer. **Rewrite those as loops with an explicit stack in a list.**

**But note what that does not fix: DATA depth is limited the same way.** Building a nested
structure costs exponentially in its depth, measured:

```
depth  20        2 492
depth  50      330 618
depth 100      burns out
```

That is just `node = [node]` in a loop -- no traversal yet. So a hundred-level tree cannot
be walked at all, neither by recursion nor by a loop: it cannot even be built. Keep data
shallow, or flatten it.

## TYPES ARE VALUES

```
type(x)                     returns a TYPE, not a string
type(x) == int              works
isinstance(x, int)          works
isinstance(x, (int, str))   works -- a tuple of types, as in Python
str(int)                    "<class 'int'>"
int("5")                    same name, called: type and conversion are one thing
```

Types are ordinary values: compare them, print them, put them in a variable or a list. What
they cannot do is anything class-like -- there is no inheritance, no attributes, no way to
make your own. `isinstance` here means exactly "the type matches", nothing more.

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


## WHAT IS BLOCKED

```
import        blocked, and not needed: the modules above are already here
lambda        blocked \u2014 a function is not a value here
class         blocked: no classes, no custom types
try / except  blocked: any error ends the run at once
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

WARNING: **printing is expensive, and printing in a loop is very expensive.** The cost grows
with the SQUARE of everything printed during the run -- roughly 198 000 characters in total
in one run. That is plenty for real debugging (about two thousand lines), but you
cannot dump a megabyte. **Print at chosen points, not inside hot loops.**

### No randomness: use a sine hash

\u26a0 **`hash()` will NOT do.** In this language `hash(5)` is `5`, and consecutive inputs give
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

### No `try` / `except`: check first

There is no way to catch an error, so check the condition before acting:

```
if key in table:         instead of   try: table[key]
    value = table[key]                except KeyError: ...
```
"""

# Раздел говорит о последствиях для кода и намеренно не называет механизм ограничения.
#
# Оговорка про обычную работу обязательна: без неё пишущий, прочитавший «работа ограничена»,
# начнёт микрооптимизировать нормальный код — лепить всё в одно выражение, избегать
# промежуточных переменных, — и вложенность вырастет, а это ровно то, что дорого.
_ЦЕНА = """## WHAT RUNS INTO THE LIMIT

Work here is limited, and an infinite loop cannot hang the machine \u2014 it stops.

**Ordinary work has room: straightforward scripts finish with plenty to spare. Do not
micro-optimise** \u2014 what runs into the limit is depth, size and stubborn repetition, not the
number of plain steps.

**Three things to keep in mind:**

**Deep nesting is expensive.** Cost grows with nesting depth, and faster than linearly. Flat
loops are far cheaper than nested ones.

**Size costs too.** Long strings, big collections and huge integers cost in proportion to
their size \u2014 sometimes more. `10 ** 100000` stops while its size is being estimated, before
any memory is allocated.

**Taking from the front of a list.** `xs.pop(0)` and `xs.insert(0, x)` move every element
after that place and pay for each one, so draining a long list from the front costs the
square of its length. Walk it with an index, or take from the end with `xs.pop()`.

**An error ends the run, and nothing spent comes back.** Trying a method to see whether it
exists costs you the whole run up to that point. Read the lists above instead of probing.

`Decimal` is exact decimal arithmetic, up to %d significant digits \u2014 use it where float
rounding would show, and plain `float` where it would not: `float` is far cheaper. `Decimal`
has no methods here (no `sqrt`, `quantize`) and no non-integer powers; `math.sqrt(x)` gives a
float.
"""

_ОШИБКИ = """## ERRORS TELL YOU WHAT TO DO

When something is missing, the message says so plainly and usually suggests the way around
it: what to write instead of `lambda`, that the modules need no import, how to check a condition
instead of catching an error, what to use instead of a type annotation.

Read them: they are written to be acted on, not just to refuse.
"""
