# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)

"""Промпт языка: что агент может вызвать, собранное ИЗ БЕЛЫХ СПИСКОВ.

# ─────────────────────────── зачем ───────────────────────────

Живой прогон вскрыл дыру. Модели дали промпт фасада и попросили нарисовать картинку — она
написала **весь пейзаж без тригонометрии**: свечение солнца собирала стопкой эллипсов,
случайность — самописным конгруэнтным генератором.

`math` всё это время был доступен. Полный, 55 функций, без импорта. Плюс `tre`.

Промпт фасада — про библиотеку; про язык там нет ни слова, и модель судила по общему
описанию: «есть арифметика», «нет импорта». Единственный вывод отсюда — модулей нет.

**Единственный способ узнать проходил через нарушение запрета:** написать `import math` и
прочитать в отказе «Модули math и tre доступны сразу». Дисциплинированный агент, прочитавший
«import НЕТ» и не пробовавший, не узнавал никогда.

Промах при этом тихий: ошибки нет, картинка получается — просто хуже, длиннее и корявее. Ни
в тестах, ни в логах такое не всплывает.

# ─────────── ⚠ ГЛАВНОЕ СВОЙСТВО: промпт не может соврать ───────────

Списки собираются **не из текста здесь**, а из тех же словарей, по которым интерпретатор
решает, что существует:

    builtins._REGISTRY        имя → реализация. Нет в нём → «имя не определено»
    builtins._MODULES         is_module() смотрит СЮДА, других мест нет
    DANGER_math._DISPATCH     math.sin есть, потому что он здесь
    DANGER_math._CONSTS       math.pi читается отсюда
    DANGER_regex._RE_DISPATCH члены tre

Отсюда двусторонняя гарантия: **имя в промпте → оно вызывается; вызывается → оно в промпте.**
Ровно как у промпта фасада, который собирается из белого списка `@typhon_visible`.

Появится третий модуль — попадёт в промпт сам, без правки этого файла. Иначе повторился бы
ровно тот промах, что уже случился: список, написанный руками, оторвался от кода, и `math`
потерялся.

# ─────────────────────────── что рукописное ───────────────────────────

Того, чего в реестрах нет и вывести неоткуда: подпрограммы и их границы, `exit` против
`return`, что заблокировано и чем заменить, отсутствие случайности, цена операций. Это правила
языка, а не списки имён — их неоткуда извлечь машинно, и они меняются вместе с языком, а не
вместе с реестрами.
"""


# ─────────────────────────────────────────────────────────────────────────────
# РУКОПИСНЫЕ ЧАСТИ.
#
# Вынесены константами, а не собираются в коде: это ТЕКСТ, который читает языковая модель, и
# править его будут именно как текст — читая целиком, а не выковыривая строки из функции.
# ─────────────────────────────────────────────────────────────────────────────

# ⚠ ПОДАЧА: агент пишет на PYTHON, и в этой среде запрещено всё,
# кроме перечисленного. Не «небольшой язык, похожий на Python», не «в этом языке», не «в
# отличие от Python»: из текста нельзя вывести, что перед агентом не Python. Отличия
# подаются как ПРАВИЛА СРЕДЫ («here», «in this environment»), а не как свойства другого языка.
_ШАПКА_ШАБЛОН = """# PYTHON IN THIS ENVIRONMENT

You are writing a Python script. In this environment everything is forbidden except what is
listed below. What is listed works as you know it; where this environment has its own rule,
the rule is stated.

## WHAT IS THERE

```
values          int, float, str, bytes, bool, none, Decimal
                list, dict, set, tuple
control         if / elif / else, for, while, break, continue, pass
                ternary:  a if cond else b
{DEL}
operators       + - * / // % **, comparisons, and / or / not, in / not in
                bitwise:  & | ^ ~ << >>
                chained comparisons:  0 < x < 10
                walrus:  if (n := len(xs)) > 3:
                slicing:  s[1:5], s[::-1], s[::2]
comprehensions  [f(x) for x in xs if cond], and the dict/set forms, nested
                generator expressions too -- sum(x * x for x in xs) -- computed at once,
                like a list
f-strings       f"{x}", f"{x:>10}", f"{x!r}", f"{x:05d}", f"{x:,}"
%-formatting    "%s at %d" % (name, n), "%-10s|%5.2f" % (s, x), "%(k)s" % d
methods         every method of the built-in types
```

Identifiers may be in any language, including Cyrillic.

Member names starting or ending with `_` are forbidden; underscores inside names are allowed.
`dir(obj)` lists public members. `hasattr(obj, name)` checks declarations without reading a
property. `getattr(obj, name)` reads the same declared value as dot access when the name is
computed. `getattr(obj, name, default)` returns the default for a missing member. Other errors
propagate. Call methods directly, for example `obj.method(...)`. Existing static methods also
work through type values: `T=float; T.fromhex("1")`.

`Decimal` is exact decimal arithmetic, up to {DIGITS} significant digits: `Decimal(1) /
Decimal(3)` gives {DIGITS} threes. Past that the last digit is rounded half to even, so do
not rely on more precision than this. Use it where float rounding
would show; plain `float` is far faster."""


# ⚠ Врезка про модули стоит СРАЗУ ПОСЛЕ их перечисления и написана заметно.
#
# Это то самое место, где промахнулась живая модель, и промах был не от невнимательности:
# цепочка «импорта нет → значит модулей нет» выглядит безупречно, пока кто-нибудь не скажет
# обратное прямым текстом. Поэтому здесь не «модули доступны», а «естественный вывод
# НЕВЕРЕН» — удар по самой цепочке рассуждения.
# ⚠ 0.9.0: `import` появился (только для модулей прогона), и прежнее «There is no `import`»
# стало бы ложью. Удар по цепочке рассуждения сохранён: модули ЕСТЬ без импорта.
_ВРЕЗКА_ПРО_МОДУЛИ = """> **This is the single most common thing people miss.** Without an `import` line the
> natural conclusion — "so there are no modules" — is WRONG. The modules listed above are
> always present, fully working: write `math.sin(x)` directly. It is not needed to import
> them; `import math` is accepted and changes nothing. Modules not listed here are not
> available in this environment."""


# ⚠ Строка `files` — ОТДЕЛЬНОЙ константой: при файлах скрипта (`script_files`) её нет, а
# вместо неё появляется раздел FILES. Описание языка обязано совпадать с тем, что есть у
# прогона: модель, прочитавшая «no open()», не станет открывать файл, который ей дали.
_СТРОКА_БЕЗ_ФАЙЛОВ = "files         no open(), no paths, no file system of any kind\n"

_ЧЕГО_НЕТ = """## WHAT IS FORBIDDEN HERE

```
import        of the modules above works but is not needed; other modules are not available
class         blocked
lambda        blocked: a function cannot be passed or stored here
except*       blocked; ExceptionGroup is not available
{FILES}network       none
time          no clock, no date, no sleep
randomness    no random module and no seed — see below
```

### Exceptions

Use ordinary `try / except / else / finally`, `except (TypeError, ValueError) as e`,
bare `except:`, `raise`, `raise ValueError("message")`, `raise ... from ...`, and `assert`.
Exception types and instances are virtual values: `type`, `isinstance`, `str`, `repr`,
and read-only `e.args` work. `dir(e)` lists only `args`; no traceback or private members.
Supported exception types (usual inheritance): {EXCEPTIONS}.
A handler's `as e` binding is deleted on exit. `else` runs only after normal completion.
`finally` runs for ordinary errors and return/break/continue/exit; execution stopped by
infrastructure cannot be caught or resumed, and does not run guest cleanup.
Return or pass safe data such as `str(e)` or `e.args`, not the exception object itself.
Imports may appear in module-level blocks, including try/if/loops/with, but not inside
functions (including through eval/exec). Missing modules raise ModuleNotFoundError;
missing public imported names raise ImportError. Neither loads code from outside the
listed modules. Private imports, relative imports and import * remain blocked.
Function declarations still belong at the top level, outside blocks.

### Subroutines: `def` works, with rules

```
def area(w, h):
    return w * h

def draw_row(y, count):
    for i in range(count):
        draw_something(100 + i * 60, y)      # no return: the last expression is the value

area(3, 4)
```

**Functions here are plain procedures.** What is allowed:

```
def name(a, b=1):   parameters may have defaults; call with f(2, b=3)
return value       optional — without it, the LAST EXPRESSION is the value
global name        write to an outer variable; without it, assignment makes a local one
```

**Several values come back in a list, unpacked at the call site:**

```
def size(w, h):
    return [w * 2, h * 2]

x, y = size(3, 4)
```

**Order does not matter: a function may call one defined below it.** Names are resolved before
the script runs, so mutual recursion works. Default expressions are evaluated once when the
def statement executes. Before that statement, pass every parameter explicitly. A mutable
default is shared between calls in this run; it is not recreated on each call.

What is forbidden in functions here:

```
nested def         functions live only at the top level
*args / **kwargs   list the parameters by name
f without ()       a function is not a value: it cannot be passed or stored
decorators         none
closures           none
```

**`exit(value)` ends the WHOLE script**, even from inside a function. `return` leaves only the
current call. The difference matters.

⚠ **DEEP RECURSION DOES NOT WORK HERE, even for a linear algorithm.**
Calls go only around twenty levels deep, fewer if the body is heavy:
20 levels with a plain body, 15 with heavy nested arithmetic.
Each further level is heavier than the one before.

⚠ **Recursion is not the only depth.** Every block, call and nested expression adds a level:
a loop inside a function that is called from a loop inside another function is already
deep, with no recursion at all. Keep hot loops flat: compute what the inner call needs
before the loop, and do not nest search loops three functions deep.

When it stops, the message names the nesting depth. **Reduce the depth.**

**Write deep traversals as a loop with an explicit stack in a list.** Not elegant, but it
runs; the recursive version stops before it finishes:

```
stack = [root]
while stack:
    node = stack.pop()
    handle(node)
    for child in children(node):
        stack.append(child)
```

### No randomness: use a sine hash

⚠ **`hash()` will NOT do.** Here `hash(5)` is `5`, and `hash("a1")`, `hash("a2")` come out
adjacent too — in this environment the hash is deterministic and order-preserving, so
consecutive inputs give consecutive outputs. Used as noise it produces straight rows.

**Use the sine trick instead** — the classic shader one-liner, and `math` is right here:

```
for i in range(200):
    x = int(math.sin(i * 12.9898) * 43758.5453) % 800
    y = int(math.sin(i * 78.2330) * 12345.6789) % 600
```

```
hash(i) % 100        ->  [0, 1, 2, 3, 4, 5]       useless
sine hash            ->  [0, 79, 84, 97, 28, 88]  usable
```

Do not hand-roll a linear congruential generator either: it produces visible regular
patterns, and you will spend attempts tuning the multipliers.

### Functions are not values — not even the built-in ones

```
sorted(items, key=abs)     ERROR: abs is a function, not a value
sorted(items)              fine — plain sort works
map(abs, items)            map is blocked
```

There is nothing to pass a function into, because a function cannot be a value here. To sort
by a computed key, or to apply an operation to every element, write the loop:

```
result = []
for x in items:
    result.append(abs(x))
```

⚠ This is the single most common habit that is forbidden here, and the one that takes the
most rewriting. Plan for it before writing a script that sorts or transforms lists.

## TYPES ARE VALUES

```
type(x)                     returns a TYPE, not a string
type(x) == int              works
isinstance(x, int)          works
isinstance(x, (int, str))   works -- a tuple of types
str(int)                    "<class 'int'>"
int("5")                    same name, called: type and conversion are one thing
```

Types are ordinary values: compare them, print them, put them in a variable or a list.
You cannot define classes or access their internals. `isinstance` means exactly "the type
matches" for ordinary types; exception types also match their declared base types.

**Ordinary type names (exception types are listed above):**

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

**Package types come from their modules:** `isinstance(obj, somemodule.SomeType)`,
`from somemodule import SomeType`. Not imported -- not defined.

### The value of a script

The script's value is its **last expression** — the same convention as inside a function.
Write the value on its own line at the end:

```
png = picture.to_png()
picture.close()
png                      <- this is the result
```

`return` at the top level is an error: it belongs inside a function. To finish a script early,
use `exit(value)`.

### `print` — for watching a long run, not for debugging

```
print("step", i, "of", total)
print("a", "b", sep="-", end="")
```

Output appears live, while the script runs, and all of it also comes back with the result.
`print` takes only `sep` and `end`.

⚠ **PRINT SPARINGLY — a large total volume of output slows the whole run down.** It is the
total that matters, not the number of calls: a print inside a tight loop weighs on the run in
a way a print at the end of a phase does not.

Measured here: printing a short line on every iteration of a 20 000-step loop makes the run
more than twice as heavy as the same loop without it. Print at phase boundaries, not on
every step."""


# ⚠ РАЗДЕЛ WITH — всегда: `with` работает с объектами пакетов при любом флаге. Файлы в нём
# упомянуты только при `script_files` (метка {FILES_WITH}).
_WITH = """## WITH

`with obj as name:` closes `obj` when the block is left — at its end or by `break`,
`continue`, `return`, `exit(...)`. Several (`with a as x, b as y:`) close right to left. Works for package objects that have a closing method{FILES_WITH}. It catches no
errors: an error ends the run, and whatever is open gets closed for you."""


_FILES = """## FILES

The script can read and write files in its working folder. Relative paths start there.

```
with open("data.csv") as f:          read text (utf-8)
    for line in f:
        ...
with open("out.txt", "w") as f:      write text; "a" appends, "x" creates a new file only
    f.write("total: " + str(n) + "\\n")
with open("pic.png", "rb") as f:     bytes: "rb", "wb", "ab", "xb"
    data = f.read()
```

```
f.read()  f.read(n)  f.readline()  f.readlines()  for line in f
f.write(s)  f.writelines(list)  f.close()  f.name  f.mode  f.closed
open(path, mode="r", encoding="utf-8")      also encoding="utf-8-sig" for reading

os.listdir(path=".")    os.mkdir(path)    os.makedirs(path, exist_ok=False)
os.remove(path)         os.rename(src, dst)          os.getcwd()
os.path.exists  os.path.isfile  os.path.isdir  os.path.getsize
os.path.join  os.path.basename  os.path.dirname  os.path.splitext
```

`os` is already here, no import needed.

A missing file raises `FileNotFoundError`: catch it with `try/except` or check first
with `if os.path.exists(p):`. The error is the usual one: `FileNotFoundError: [Errno 2] No such
file or directory: 'data.csv'`. Some places can be read but not written, or not seen at all:
that is the folder's rule, not something to work around.

Package methods that accept files take a file opened in binary mode (`"rb"`, `"wb"`), and
use it only during that call.

Forbidden here: `pathlib`, `shutil`, `os.walk`, `glob`, `seek`/`tell`, modes with `+`,
encodings other than utf-8, `print(..., file=f)` — use `f.write(...)`."""


# 0.11.1: о пределе — то, что верно для любого размещённого запуска: время и память прогона
# ограничены. Рецепты — как обычные советы по эффективности и правила среды.
_ЦЕНА = """## KEEP RUNS LIGHT

As on any shared server, a run here has limited time and memory: an endless loop does not
hang anything, it is stopped. Ordinary scripts finish with plenty of room to spare.

**What makes a run heavy:**

**Deep nesting.** Work nested several levels deep grows much faster than the same work done
flat. A flat loop is far lighter than the same work nested five deep.

**Large data.** Size matters: a string of a million characters is not a string of ten.

**Stubborn repetition.** Doing the same thing over and over gets heavier as it goes.

**Taking from the front of a list.** `xs.pop(0)` and `xs.insert(0, x)` shift every element
after that place, so draining a long list from the front takes time proportional to the
square of its length. Walk it with an index, or take from the end with `xs.pop()`.

**An error ends the run, and the work done before it is lost.** Trying a method to see whether
it exists throws away everything up to that point. Read the available list instead of
probing.

⚠ **Do not micro-optimise.** What makes a run heavy is depth, size and stubborn repetition,
not the number of plain steps. Clear code with named intermediate values is lighter than one
clever deeply nested expression."""


_ОШИБКИ = """## ERRORS TELL YOU WHAT TO DO

When something is missing, the message says so plainly and usually suggests the way around
it: what to write instead of `lambda`, that the modules need no import, how to check a
condition instead of catching an error.

Read them: they are written to be acted on, not just to refuse."""


# Как показывать модуль, если про него нечего сказать сверх списка членов. Ключ — имя модуля
# из `_MODULES`; отсутствие ключа не ошибка: модуль всё равно попадёт в промпт со своими
# членами, просто без пояснения. Так новый модуль виден сразу, а описание к нему можно
# дописать потом.
_ПОЯСНЕНИЯ_МОДУЛЕЙ = {
    "math": "the full module",
    # ⚠ Раньше здесь стояло «behaves like Python's `re`» — преуменьшение того же рода, что было
    # с `math`: сказали меньше, чем есть. И это преуменьшение ПРО БЕЗОПАСНОСТЬ, а не про
    # полноту: атомарные группы и притяжательные кванторы — защита от катастрофического
    # бэктрекинга. Модель, прочитавшая «как `re`», их не напишет (в `re` их нет) и сделает
    # уязвимую регулярку там, где могла бы безопасную. А у нас движок со своей ВМ и растущим
    # тарифом за шаг: злая регулярка потратит весь запас, а не просто отработает медленно.
    #
    # Список ниже собран из парсера и ПРОВЕРЕН ЗАПУСКОМ, все 21 конструкция. Обещать в
    # промпте то, чего нет, хуже, чем промолчать: первое даёт потерянный прогон, второе —
    # просто менее эффективный код.
    "tre": ("regular expressions, used instead of `re`: everything `re` has, PLUS PCRE "
            "features (see below)"),
}

# Раздел про PCRE — рукописный, потому что это не список имён, а рассказ о возможностях.
# Ставится сразу после членов `tre`.
_PCRE = """**`tre` is stronger than `re`.** These all work and are worth using:

```
(?>...)          atomic group: no backtracking into it
a*+  a++  a?+    possessive quantifiers: match greedily, never give back
a{1,3}+          possessive counted repeat
(?(1)yes|no)     conditional: branch on whether group 1 matched
(?R)             recurse the whole pattern
(?1)  (?&name)   call group by number or by name
(?P>name)        same, `(?P...)` spelling
(?(DEFINE)...)   define subpatterns without matching them
\\K              reset match start: everything before it is not part of the result
(?i:...)         flags scoped to a group; (?-i:...) turns them off
```

⚠ **The first two lines are about SAFETY, not convenience.** Atomic groups and possessive
quantifiers are the standard defence against catastrophic backtracking. Here each further step
of a match is heavier than the one before, so a pattern that backtracks exponentially does
not merely run slow — it STOPS THE WHOLE RUN.

If a quantifier does not need to give characters back, make it possessive. If a group does not
need to be re-entered, make it atomic. `(?>\\w+)@` instead of `\\w+@` is no harder to write
and removes a whole class of failure."""

# Сколько имён в строке при перечислении. Читателю-модели удобнее плотные строки, но слишком
# длинные ломают перенос в чужих просмотрщиках.
_В_СТРОКЕ = 7


def _столбцами(имена, ширина=_В_СТРОКЕ):
    """Разложить имена по строкам. Сортировка — чтобы вывод был устойчивым между прогонами:
    иначе дифф промпта показывал бы перестановки вместо изменений."""
    имена = sorted(имена)
    строки = []
    for н in range(0, len(имена), ширина):
        строки.append("  " + "  ".join(имена[н:н + ширина]))
    return строки


def _встроенные_функции():
    """Имена из `builtins._REGISTRY` — того самого словаря, по которому язык решает,
    определено имя или нет."""
    from . import builtins as _b
    return sorted(_b._REGISTRY)


def _модули():
    """Модули из `builtins._MODULES` и их члены из диспетчеров.

    ⚠ Члены берутся у КАЖДОГО модуля по его собственному устройству, а не по общему
    интерфейсу: у `math` это `_DISPATCH` плюс `_CONSTS`, у `tre` — `_RE_DISPATCH`. Общего
    способа спросить «что у тебя есть» модули не имеют, и выдумывать его ради промпта не
    стоило: он появился бы только здесь и разошёлся бы с настоящей диспетчеризацией.

    Модуль, для которого способ неизвестен, всё равно попадает в промпт — с пустым списком
    членов и пометкой. Это лучше, чем промолчать: агент хотя бы узнает, что модуль есть, а
    мы увидим пометку в тексте и допишем разбор.
    """
    from . import builtins as _b
    from .values import DANGER_math as _math
    from .values import DANGER_regex as _re

    найденные = []
    for имя in sorted(_b._MODULES):
        if имя == "math":
            члены = sorted(set(_math._DISPATCH) | set(_math._CONSTS))
        elif имя == "tre":
            члены = sorted(_re._RE_DISPATCH)
        else:
            члены = []
        найденные.append((имя, члены))
    return найденные


# Встроенные, поведение которых НЕОЧЕВИДНО и потому названо отдельно. Имени в списке
# недостаточно: модель судит по питоновскому смыслу и промахивается.
#
# Всё проверено запуском, каждая строка:
#     eval("2+2")            → 4          исполняет код НА ЭТОМ ЖЕ ЯЗЫКЕ
#     eval("import os")      → отказ      запреты внутри те же, что снаружи
#     eval("open(...)")      → отказ      имени open не существует и внутри eval
#     x=1; exec("x = 5"); x  → 5          работает с теми же переменными
#     exec("def f(): ...")   → объявляет f   (было «ERROR» — неправда: def есть и внутри)
#     exit(7)                → 7          значение прогона; остаток скрипта не выполняется
#     quit(3)                → 3          то же самое
_НЕОЧЕВИДНЫЕ = """### `eval`, `exec` — under the same rules as the script

```
eval("2 + 2")              -> 4       evaluates code under the same rules as the script
eval("x * 2")              -> uses your variables
exec("x = 5")              -> assigns to your x
exec("def f(): return 7")  -> declares f; f() then gives 7
eval("import json")        -> ERROR   modules not listed here are not available inside eval either
eval("getattr(math, 'pi')") -> the same value as math.pi
```

They are NOT an escape hatch. Whatever is blocked outside is blocked inside.

### `exit(value)` — end the whole script early

`return` leaves only the current call; `exit(value)` ends the WHOLE script, even from inside a
function, and its argument becomes the script's value. Here it is the way to stop early.

```
exit(7)                       the script's value becomes 7; nothing after it runs
for i in range(10):
    if i == 3:
        exit(i)               the script's value is 3
exit()                        stops with the value None
quit(value)                   exactly the same as exit
```"""


def _статики():
    """Статические методы типов из `builtins._STATICS` — `str.maketrans` и подобные.

    Было: в промпте их не было вовсе, хотя они работают; так же, как у TyphonLight, они
    теперь перечислены машинно из того словаря, по которому язык их и вызывает."""
    from . import builtins as _b
    return ["%s.%s" % (тип, метод) for тип in _b._STATICS for метод in _b._STATICS[тип]]


def _раздел_встроенных():
    строки = ["## BUILT-IN FUNCTIONS", "", "Available immediately, no import:", "", "```"]
    строки.extend(_столбцами(_встроенные_функции()))
    строки.append("```")
    строки.append("")
    статики = _статики()
    if статики:
        строки.extend(["Plus these type-level helpers, called on the type itself:", "", "```"])
        строки.extend(_столбцами(статики, 4))
        строки.append("```")
        строки.append("")
    строки.append(_НЕОЧЕВИДНЫЕ)
    return "\n".join(строки)


def _раздел_модулей():
    модули = _модули()
    имена = [и for и, _ in модули]
    заголовок = "## ⚠ MODULES: %s — ALREADY HERE, NO IMPORT" % (
        " AND ".join("`%s`" % и for и in имена) if имена else "none")

    строки = [заголовок, ""]
    if not модули:
        # Модулей может не оказаться вовсе — например, в сборке, где их отключили. Текст
        # обязан оставаться правдой и в этом случае.
        строки.append("There are no modules in this build.")
        return "\n".join(строки)

    for имя, члены in модули:
        пояснение = _ПОЯСНЕНИЯ_МОДУЛЕЙ.get(имя)
        строки.append("**`%s`**%s:" % (имя, " — " + пояснение if пояснение else ""))
        строки.append("")
        строки.append("```")
        if члены:
            строки.extend(_столбцами(["%s.%s" % (имя, ч) for ч in члены], 5))
        else:
            строки.append("  (members not listed here — call them as documented)")
        строки.append("```")
        строки.append("")
    строки.append(_ВРЕЗКА_ПРО_МОДУЛИ)
    if any(и == "tre" for и, _ in модули):
        строки.append("")
        строки.append(_PCRE)
    return "\n".join(строки)


def файлы_в_параметрах(params):
    """`script_files` из параметров запуска: `TyphonHeavyRunParameters`, словарь тех же полей
    или None. Описание принимает ТЕ ЖЕ параметры, что запуск, и потому не может с ним
    разойтись: флаг прогона и флаг описания — одно поле одного объекта.
    """
    if params is None:
        return False
    if isinstance(params, dict):
        флаг = params.get("script_files", False)
    else:
        from .run_params import TyphonHeavyRunParameters
        if not isinstance(params, TyphonHeavyRunParameters):
            raise ValueError(
                "params — TyphonHeavyRunParameters, словарь тех же полей или None; получено %s"
                % type(params).__name__)
        флаг = params.script_files
    if not isinstance(флаг, bool):
        raise ValueError("script_files — True или False, получено %r" % (флаг,))
    return флаг


def del_в_параметрах(params):
    """`allow_del` из параметров запуска (0.10.0); по умолчанию — True, как у запуска.

    ⚠ Умолчание то же, что у `run`: описание без параметров говорит о прогоне без параметров,
    а у такого прогона `del` есть."""
    if params is None:
        return True
    if isinstance(params, dict):
        флаг = params.get("allow_del", True)
    else:
        from .run_params import TyphonHeavyRunParameters
        if not isinstance(params, TyphonHeavyRunParameters):
            raise ValueError(
                "params — TyphonHeavyRunParameters, словарь тех же полей или None; получено %s"
                % type(params).__name__)
        флаг = params.allow_del
    if not isinstance(флаг, bool):
        raise ValueError("allow_del — True или False, получено %r" % (флаг,))
    return флаг


# Строка `del` в «WHAT IS THERE» — при включённом флаге.
_СТРОКА_DEL = ("delete          del x, del xs[i], del xs[i:j], del d[k] -- far heavier\n"
               "                than an assignment. del removes the name only;\n"
               "                release package objects with their closing method or `with`\n")


def build(params=None):
    """Собрать промпт языка целиком.

    Порядок разделов не случаен: сначала что ЕСТЬ (включая модули — раньше, чем читатель
    успеет сделать вывод «модулей нет»), потом чего нет, потом цена и ошибки. Врезка про
    модули стоит сразу после их списка, а не в конце: в конце длинного текста она
    проскальзывает — это уже проверено на хвосте промпта фасада.

    `params` — параметры запуска (0.9.0). Из них берётся `script_files`: с ним строка «no
    open()» уходит, появляется раздел FILES, а WITH называет файлы. Без параметров — как
    прогон без флага.
    """
    файлы = файлы_в_параметрах(params)
    from .config import DECIMAL_MAX_DIGITS
    # ⚠ Число берётся из конфига, а не вписано в текст: оно может измениться, и тогда промпт
    # соврёт. Это ровно та ошибка, от которой сборка из белых списков и защищает.
    # Подстановка по метке, а не через `%`: в тексте есть `%` от оператора остатка и `*`
    # от кванторов, и форматная строка на них ломается.
    шапка = _ШАПКА_ШАБЛОН.replace("{DIGITS}", str(DECIMAL_MAX_DIGITS))
    # `del` (0.10.0) — строка есть, только если флаг включён; выключен — шапка как в 0.9.x.
    шапка = шапка.replace("{DEL}\n", _СТРОКА_DEL if del_в_параметрах(params) else "")

    from .exception_catalog import PARENTS
    чего_нет = _ЧЕГО_НЕТ.replace("{EXCEPTIONS}", ", ".join(PARENTS)).replace("{FILES}", "" if файлы else _СТРОКА_БЕЗ_ФАЙЛОВ)
    with_ = _WITH.replace("{FILES_WITH}", " and files from `open`" if файлы else "")
    части = [
        шапка,
        _раздел_встроенных(),
        _раздел_модулей(),
        with_,
    ]
    if файлы:
        части.append(_FILES)
    части += [
        чего_нет,
        _ЦЕНА,
        _ОШИБКИ,
    ]
    return "\n\n---\n\n".join(части)
