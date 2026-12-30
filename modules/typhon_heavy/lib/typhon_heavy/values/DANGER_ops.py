# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)

"""
Модуль операций — ГРАНИЦА БЕЗОПАСНОСТИ.

Это **единственное** место во всей библиотеке, где значения трогаются операторами Python
(`+`, `<`, `[]`, обход контейнеров и т.д.). Интерпретатор и встроенные функции НИКОГДА не
применяют операторы Python к значениям напрямую — только через функции отсюда. Поэтому весь
учёт стресса на опасность и все проверки типов сосредоточены в одном файле, который читается
глазами целиком и покрывается тестами по веткам на 100 %.

Значения Typhon — это НАТИВНЫЕ объекты Python (их не заворачивают). Допустимые типы:
    целое (int), дробное (float), Decimal, строка (str), байты (bytes), логическое (bool),
    «ничего» (None), список (list), словарь (TyphonDict), кортеж (tuple), множество (TyphonSet);
    плюс объектоподобные значения (ленивые последовательности, модули `tre` и `math`, шаблон и
    совпадение регулярки, значения-типы, тестовый пробник, хэндлы объектов пакетов).
Ничего другого внутри быть не может (frozenset, bytearray, комплексных нет — их сюда не пускает
граница convert.py, а сами операции их не создают).

Железное правило каждой операции: сначала считаем стресс на опасность по закону её тяжести и
потенциальной опасности, списываем его с серотонина (stress поднимет «серотонин исчерпан», если не
хватило — ДО операции), и только потом выполняем операцию.

Стресс на контейнеры — обходом с экспонентой по глубине (`stress_traverse`): за каждый
тронутый узел списывается depth_cost(уровень) — растёт экспоненциально с вложенностью.
Дедупликации общих ссылок НЕТ намеренно: что вложено, то и обходится в полную развёртку, за
всё платится. Цикл (`a.append(a)`) от этого не виснет и не рвёт стек — обход по кругу
списывает всё больше, серотонин исчерпывается на ~113-м уровне (ниже стены стека), и операция
завершается «серотонин исчерпан».
"""

from sys import maxsize
from ..errors import TyphonError, ErrorKind
from ..config import ITERATION_BITS, depth_cost
from ..serotonin import stress_square
from . import DANGER_decimal as dv
from .DANGER_decimal import Dec
from . import DANGER_dictionary as ddict
from . import DANGER_set as sv
from . import DANGER_lazy as _lazy
# Хэндл объекта пакета. Модуль без зависимостей, кольца нет. Проверка `type(v) is _ХЭНДЛ` —
# точка входа протокола объекта (0.10.0) в каждой операции: дальше — `DANGER_protocol`.
from .DANGER_handles import CustomObjectHandler as _ХЭНДЛ


def _протокол():
    from . import DANGER_protocol as п                # отложенно: протокол импортирует `calls`
    return п

# ───────────────────────── ошибки-помощники ─────────────────────────

def _err(kind, message):
    # Эти помощники обслуживают проверенные обычные операции; защитные пути ниже
    # создают немаркированный TyphonError напрямую.
    guest = {ErrorKind.TYPE: "TypeError", ErrorKind.VALUE: "ValueError",
             ErrorKind.INDEX: "IndexError", ErrorKind.KEY: "KeyError",
             ErrorKind.ZERO_DIVISION: "ZeroDivisionError"}.get(kind)
    return TyphonError(kind, message, guest_type=guest)


def _type_error(message):
    raise _err(ErrorKind.TYPE, message)


# ───────────────────────── модель типов ─────────────────────────

# Имя для типа, которого нет в перечне. Вынесено константой, чтобы тесты сверяли с ней, а не
# с литералом: тот уже однажды поменялся («неизвестный» → «неподдерживаемый» → это).
НЕИЗВЕСТНЫЙ_ТИП = "object"


def type_name(v):
    """Имя типа для ТЕКСТОВ ОШИБОК — так, как его назвал бы Python.

    ⚠ Раньше имена были русскими («целое», «строка», «неподдерживаемый тип») и подставлялись
    в десятки сообщений разом: `операция + не определена для типов целое и строка`. Одна эта
    функция делала русскими почти все ошибки операторов, среза, перебора и `len()` — то, что
    агент встречает первым.

    Теперь имена питоновские: `'int' object is not subscriptable`. Для объекта пакета —
    собственное имя его типа (`'AudioSegment'`): это подсказка — по имени типа видно, в чьё
    описание идти за тем, чем заменить срез.

    Для `type()` / `isinstance()` есть отдельная `builtins._public_type` — там своя схема.
    """
    from . import DANGER_exceptions as exceptions
    if isinstance(v, exceptions.ExceptionValue):
        return exceptions.type_name(v._type)
    if v is None:
        return "NoneType"
    if isinstance(v, bool):
        return "bool"
    if isinstance(v, int):
        return "int"
    if isinstance(v, float):
        return "float"
    if isinstance(v, Dec):
        return "Decimal"
    if isinstance(v, str):
        return "str"
    if isinstance(v, bytes):
        return "bytes"
    if isinstance(v, list):
        return "list"
    if isinstance(v, tuple):
        return "tuple"
    if isinstance(v, ddict.TyphonDict):
        return "dict"
    if isinstance(v, sv.TyphonSet):
        return "set"
    if isinstance(v, _lazy.LazySeq):
        return v.kind            # range / enumerate / zip / reversed / finditer
    from . import DANGER_handles as _handles
    if _handles.is_handle(v):
        return v._видимое        # объект пакета — видимое имя типа (у модуля — `module`)
    from . import DANGER_types as _types
    if isinstance(v, _types.TyphonType):
        return "type"
    from . import DANGER_regex as _re   # отложенно — иначе кольцо импорта (regex → ops)
    if isinstance(v, _re.ReModule):
        return "module"
    from . import DANGER_math as _math
    if _math.is_math_module(v):
        return "module"
    from . import DANGER_files as _files
    имя_файлового = _files.type_name(v)      # файл скрипта (`TextIOWrapper`…), модули `os`/`os.path`
    if имя_файлового is not None:
        return имя_файлового
    if isinstance(v, _re.Pattern):
        return "re.Pattern"
    if isinstance(v, _re.Match):
        return "re.Match"
    from . import DANGER_probe as _probe   # пробник для тестов; в работе выключен флагом
    if _probe.is_probe(v):
        return "probe"
    # ХВОСТ. Здесь НЕ падаем — и это осознанное отступление от общего правила «хвост обязан
    # падать», действующего в `_public_type` и `_deep_equal`.
    #
    # Причина в назначении функции: она кормит ТЕКСТЫ ОТКАЗОВ. Почти все её вызовы — из уже
    # правильно сработавших белых списков, которые честно отвергают значение по типу. Падение
    # здесь подменяло бы такой честный отказ TYPE на внутреннюю ошибку. Проверено прогоном:
    # падающий хвост поднял число internal с 6 до 111.
    #
    # Ловля собственной ошибки не потеряна, она перенесена туда, где ничего не портит:
    #   * `_public_type` (рефлексия) падает — там неверный ответ был бы ЛОЖЬЮ программе;
    #   * тест сверяет, что наборы типов в `type_name` и `_public_type` совпадают.
    return НЕИЗВЕСТНЫЙ_ТИП


def is_scalar(v):
    return v is None or isinstance(v, (bool, int, float, Dec, str, bytes))


def is_container(v):
    return isinstance(v, (list, tuple, ddict.TyphonDict, sv.TyphonSet))


_OBJECT_LIKE_TYPES = None       # заполняется однажды, при первом сравнении (см. is_object_like)


def _object_like_types():
    """Кортеж объектоподобных типов, собранный ОДИН раз.

    Импорты отложены не из лени, а вынужденно: `regex`, `math` и `probe` импортируют сам
    `ops`, и на уровне модуля вышло бы кольцо. Но делать эти импорты НА КАЖДЫЙ ВЫЗОВ, как
    было сначала, оказалось дорого: `is_object_like` зовётся дважды на каждое сравнение
    значений, и три обращения к `sys.modules` внутри неё замедлили ВСЯКИЙ перебор со
    сравнением втрое. Стресс при этом не менялся ни на единицу — поэтому ни один тест не
    заметил, а цена секунды горения упала втрое: `list.index` по 20 тысячам элементов шёл
    8.5 млн стресса в секунду, стал 3.0 млн. Замерено сравнением с деревом до правок."""
    global _OBJECT_LIKE_TYPES
    if _OBJECT_LIKE_TYPES is None:
        from . import DANGER_regex as _re
        from . import DANGER_math as _math
        from . import DANGER_probe as _probe
        from . import DANGER_handles as _handles
        from . import DANGER_types as _типы
        from . import DANGER_files as _files
        # Тип-значение сюда же: сравнивается ТОЖДЕСТВОМ, как и остальные объектоподобные.
        # Для типов это не приближение, а точное поведение — они одиночки, и двух объектов
        # с одним именем не бывает.
        from .DANGER_exceptions import ExceptionValue
        _OBJECT_LIKE_TYPES = (ExceptionValue, _lazy.LazySeq, _re.ReModule, _re.Pattern, _re.Match,
                              _math.MathModule, _probe.Probe, _типы.TyphonType,
                              _handles.CustomObjectHandler) + _files._ТИПЫ
                              # ⚠ Файл скрипта и модули `os` — объекты без содержательного
                              # равенства, как в Python: `f == f` истинно, два открытия одного
                              # пути — два разных объекта.   # ⚠ ОТСЮДА В РЕЕСТР НЕ ЛЕЗТЬ: равенство
                              # сравнивает КАПСУЛЫ, а не живость объекта. Мёртвый хэндл равен сам себе —
                              # так же, как в Python `f.close(); f == f` истинно. Проверка живости здесь
                              # сломала бы `x in [x]` для освобождённого и посадила бы поиск в реестре на
                              # самый горячий путь интерпретатора, где за скорость уже боролись.
    return _OBJECT_LIKE_TYPES


def is_object_like(v):
    """Объектоподобное значение: то, у которого нет содержательного равенства и которое
    сравнивается ТОЖДЕСТВОМ — как объект без `__eq__` в Python.

    Сюда входят ленивые последовательности, модули `tre` и `math`, скомпилированный шаблон,
    совпадение и тестовый пробник. Категория не новая: ленивые так сравнивались и раньше,
    просто отдельной строкой в `_deep_equal`. Здесь она названа один раз, чтобы остальные
    объектоподобные значения не остались за бортом — а они оставались: до этой правки
    `tre.compile('a')` НЕ БЫЛ РАВЕН САМОМУ СЕБЕ, потому что проваливался в хвост, где стояло
    `return False`. В Python `p == p` истинно для любого объекта.

    Проверка — одна `isinstance` по готовому кортежу типов: она лежит на горячем пути
    сравнения, и её цена видна на любом переборе."""
    return isinstance(v, _object_like_types())


def is_typhon_value(v):
    """Поверхностная проверка типа (не рекурсивная — рекурсивная и платная живёт в convert).
    Внутри библиотеки значения всегда валидны; это страховка от внутренней ошибки."""
    return is_scalar(v) or is_container(v)


def truthiness(serotonin, v, registry=None):
    """Истинность значения (для if/while/and/or — их выполняет интерпретатор на слое 5).

    `registry` — реестр экземпляров текущего прогона; нужен ровно одному значению, хэндлу,
    и только здесь. Это ЕДИНСТВЕННАЯ операция языка, которая имеет право спрашивать реестр:
    равенство и печать в него не лезут никогда (см. стражи на их строках).
    """
    serotonin.stress(1)
    from .DANGER_exceptions import ExceptionValue
    if isinstance(v, ExceptionValue):
        return True
    if v is None:
        return False
    if isinstance(v, bool):
        return v
    if isinstance(v, Dec):
        return v.is_special() or not v.is_zero()   # inf/NaN истинны; ноль ложь
    if isinstance(v, (int, float)):
        return v != 0
    if isinstance(v, str):
        return len(v) > 0
    if isinstance(v, bytes):
        return len(v) > 0
    if isinstance(v, (list, tuple)):
        return len(v) > 0
    if isinstance(v, ddict.TyphonDict):
        return ddict.length(v) > 0
    if isinstance(v, sv.TyphonSet):
        return sv.length(v) > 0
    if isinstance(v, _lazy.LazySeq):
        # range истинен, если непуст (без построения); enumerate/zip/reversed — как объекты-итераторы
        # в Python, всегда истинны
        return _lazy.range_nonempty(v) if v.kind == "range" else True
    from . import DANGER_regex as _re
    if _re.is_regex_value(v):       # модуль/шаблон/совпадение — объекты, всегда истинны (no-match = None)
        return True
    from . import DANGER_files as _files
    if _files.is_file_value(v):     # файл (и закрытый — как в Python) и модули `os` — истинны
        return True
    from . import DANGER_handles as _handles
    if _handles.is_handle(v):
        # ЖИВОЙ хэндл истинен, МЁРТВЫЙ — ошибка. Не ложь.
        #
        # Истина, а не отказ: паттерн «нет результата → none, объект истинен» уже канонизирован
        # в языке (no-match у regex — None), и `img = try_open(path); if img:` — ровно он же.
        # Отказ ломал бы идиому в УСПЕШНОМ случае, когда img оказался живым хэндлом.
        #
        # Ошибка, а не False, для освобождённого: `False` увёл бы скрипт в ветку else, и он не
        # узнал бы, что сам же этот объект и закрыл. Обращение к закрытому объекту — ошибка
        # использования, а не отрицательный ответ. Благодаря этому `is_valid` не нужен вовсе:
        # вопрос «жив ли объект» отвечается самой истинностью — дисциплина держится структурой.
        #
        # Реестра нет вовсе (registry=None) — значит хэндл не мог быть выдан этим прогоном:
        # он подделан или пришёл из чужого. Ответ тот же, недействителен.
        if registry is None or not registry.is_live(serotonin, registry.номер_своего(v)):
            raise TyphonError(ErrorKind.TYPE, "stale reference", None,
                              debug="недействительный хэндл (нет в реестре прогона)")
        # 0.10.0: как Python — `@typhon_bool`, иначе `@typhon_len` (0 — ложь), иначе истина.
        return _протокол().истинность(serotonin, v)
    raise TyphonError(ErrorKind.TYPE, "cannot determine truth value of this object")


# ───────────────────────── размерные помощники ─────────────────────────

def _bits(n):
    """Число двоичных разрядов целого по модулю, не меньше 1."""
    return max(1, int(n).bit_length())


# ── Пороги гейтов по величине. Вопрос ставится так: не «сколько тут
# работы», а НАСКОЛЬКО ВЕРОЯТНО, ЧТО ЭТОТ ШАГ — ЧАСТЬ ЧЕГО-ТО ЗЛОГО.
#
# _РАЗРЯДЫ_БИТ — разрядность числового операнда.
#   Честная арифметика живёт в машинном слове: 64 бита. Криптография и точные вычисления
#   доходят до 4096 бит — это уже редкость, но бывает. Число в миллион разрядов честной
#   программе не нужно НИКОГДА: столько разрядов появляется, только если кто-то строит
#   бомбу возведением в степень. Порог 13 бит (8192 разряда) стоит сразу за криптографией:
#   до него молчим, за ним каждый разряд подозрителен сам по себе.
_РАЗРЯДЫ_БИТ = 13

# _ЭЛЕМЕНТЫ_БИТ — число элементов последовательности.
#   Ориентир: полная колонка Excel — 1.05 млн, это «тяжёлое, но честное».
#   Порог 22 бита (4.2 млн) — с запасом над ним.
_ЭЛЕМЕНТЫ_БИТ = 22

# _ПОВТОР_БИТ — множитель повторения (`'ab' * n`).
#   Здесь опасность не в величине, а в НАМЕРЕНИИ: повторить строку миллион раз — это уже
#   не форматирование, а попытка раздуть память из ничего. Типично единицы-сотни,
#   тяжело-честно тысячи (отбивка, заполнитель).
#   Порог 17 бит (131072) — заметно выше честного, но далеко до гигабайтов.
_ПОВТОР_БИТ = 17


# Стоимость дробного операнда. НЕ мера длины: у `double` длины нет.
#
# `_size` меряет длину числа: для целого и `Decimal` это осмысленно (умножение длинных чисел
# правда стоит произведения разрядностей), а `double` — всегда одна инструкция процессора,
# независимо от значения. Опасность float-арифметики не в операндах, а только в числе
# повторений, и её ловят пол-в-единицу и стресс самого цикла.
#
# Поэтому — единица, минимальная мера. Умножение берёт произведение размеров, и уже 8
# (8 × 8 = 64) делало бы `float * float` дороже ручной длинной арифметики
# `Decimal('0.5') * Decimal('0.1')` с односимвольными мантиссами, а это абсурд.
_РАЗМЕР_FLOAT = 1


def _size(v):
    """«Размерная стоимость» числового операнда для законов стресса.

    Целое — по числу разрядов; `Decimal` — по числу значащих цифр. И то и другое настоящая
    мера длины: работа над ними правда растёт с размером.

    Дробное — фиксированная величина, НЕ мера длины (см. `_РАЗМЕР_FLOAT` выше)."""
    if isinstance(v, bool):
        return 1
    if isinstance(v, int):
        return _bits(v)
    if isinstance(v, Dec):
        return max(1, len(v.coeff))   # реальное число значащих цифр (≤ CAP), не 64
    return _РАЗМЕР_FLOAT


def _stress_scalar_compare(serotonin, a, b):
    """Стресс за сравнение двух скаляров по их размеру: строки — по длине, целые — по разрядам.
    Узловой depth_cost покрывает обход структуры, а это покрывает фактическую работу
    сравнения листа (memcmp строк, сравнение длинных целых)."""
    def _sz(x):
        if isinstance(x, str):
            return len(x)
        if isinstance(x, bytes):
            return len(x)
        if isinstance(x, bool):
            return 1
        if isinstance(x, int):
            return _bits(x)
        if isinstance(x, Dec):
            return max(1, len(x.coeff))
        return 1
    serotonin.stress(max(1, _sz(a), _sz(b)))


# ───────────────────────── стресс за обход контейнеров ─────────────────────────

def stress_traverse(serotonin, value, level=0):
    """Списать стресс за то, что мы «трогаем» значение целиком, на глубине `level`.

    За каждый тронутый узел — depth_cost(level) (>=1, экспонента по глубине). Списываем
    узел ДО спуска в детей, поэтому цикл/огромная глубина исчерпывают серотонин в процессе
    обхода (а не после) и не доходят до стены стека. Дедупликации нет — общие ссылки и
    повторы обходятся в полную развёртку.
    """
    serotonin.stress(depth_cost(level))
    if isinstance(value, (list, tuple)):
        deeper = level + 1
        for item in value:
            stress_traverse(serotonin, item, deeper)
    elif isinstance(value, ddict.TyphonDict):
        deeper = level + 1
        for k, val in ddict.iter_pairs(value):
            stress_traverse(serotonin, k, deeper)
            stress_traverse(serotonin, val, deeper)
    # скаляр — только списание узла выше


# ───────────────────────── создание контейнеров ─────────────────────────

def make_list(serotonin, elements):
    """Создать список из уже вычисленных элементов. Стресс: сам контейнер + обход каждого
    вставляемого значения (экспонента по глубине, без дедупликации)."""
    serotonin.stress(depth_cost(0))
    for el in elements:
        stress_traverse(serotonin, el, 1)
    return list(elements)


def make_tuple(serotonin, elements):
    serotonin.stress(depth_cost(0))
    for el in elements:
        stress_traverse(serotonin, el, 1)
    return tuple(elements)


# Типы, допустимые как ключ словаря и элемент множества. БЕЛЫЙ СПИСОК — перечислено то, что
# МОЖНО, а не то, что нельзя. Кортеж сюда не входит: он допустим условно, по содержимому,
# и разбирается отдельной веткой ниже.
#
# Почему именно белый. Раньше здесь стоял единственный в коде чёрный список: запрещались
# поимённо список, словарь и множество, а всё остальное проходило. Такая форма пропускает
# не только сегодняшнее неизвестное, но и ЛЮБОЙ будущий тип: добавит кто-нибудь тип в
# values/ — и он молча станет хэшируемым, хотя своего хэша у него нет. Белый список
# отвергает незнакомое сам собой, и дописывать в него надо осознанно.
def _скаляры_ключа():
    """Белый список типов, допустимых ключом словаря и элементом множества.

    ⚠ ТИП внесён сюда осознанно, а не «раз он значение, пусть будет».

    Требование к ключу — устойчивый хэш и устойчивое равенство. У типов и то, и другое есть по
    построению: они одиночки, хэш считается по имени, равенство сводится к тождеству. Ключ
    `{int: "целое"}` не может «поменяться» между вставкой и поиском.

    Это отличает их от, скажем, хэндла объекта пакета: тот тоже сравнивается тождеством, но за
    ним стоит живой объект, и ключ, переживший освобождение, указывал бы в пустоту.
    """
    from . import DANGER_types as _типы
    return (bool, int, float, str, bytes, Dec, type(None), _типы.TyphonType)


_KEY_SCALARS = _скаляры_ключа()


def check_dict_key(serotonin, key, level=0):
    """Проверить, что значение допустимо как ключ словаря, и списать стресс за его хэширование.

    Допустимы только скаляры и кортежи (рекурсивно из допустимых ключей). Список, словарь и множество
    ключами быть не могут — ошибка TYPE (как питоновская «unhashable type»). Это единственная точка
    валидации ключа: все пути вставки (литерал, методы словаря, fromkeys, convert, ДОБАВЛЕНИЕ В
    МНОЖЕСТВО) идут через неё — поэтому множество запрещено и элементом другого множества.

    Проверка идёт БЕЛЫМ СПИСКОМ: неизвестный тип отвергается по умолчанию. Это согласует
    хэшируемость с её последствиями — `hash()` такого значения и раньше давал честный отказ,
    а ключом оно проходило."""
    serotonin.stress(depth_cost(level))           # charge the descent before touching a nested key
    if isinstance(key, tuple):
        # кортеж допустим, если все его элементы — допустимые ключи (рекурсивно)
        for sub in key:
            check_dict_key(serotonin, sub, level + 1)
    elif not isinstance(key, _KEY_SCALARS):
        _type_error("unhashable type: '%s'" % type_name(key))
    elif isinstance(key, Dec) and key.is_snan():
        # sNaN у Python не хэшируется — ни ключом, ни элементом множества.
        _type_error("Cannot hash a signaling NaN value")    # с заглавной — буква в букву как у Python
    # стресс за хэширование ключа — обход ключа (экспонента по глубине)
    stress_traverse(serotonin, key, 0)


def _err_value(message):
    raise _err(ErrorKind.VALUE, message)


def unpack_mapping(serotonin, value):
    """Пары словаря для **value. Методы произвольного значения не вызываются."""
    serotonin.stress(1)
    if not isinstance(value, ddict.TyphonDict):
        _type_error("argument after ** must be a dict, not '%s'" % type_name(value))
    return ddict.iter_pairs(value)


def make_dict(serotonin, pairs):
    """Создать словарь из пар (ключ, значение). Ключи проверяются и хэшируются под стресс,
    значения обходятся под стресс. Порядок вставки сохраняется (как в Python 3.7+)."""
    serotonin.stress(depth_cost(0))
    result = ddict.new(serotonin)
    for key, value in pairs:
        check_dict_key(serotonin, key)
        stress_traverse(serotonin, value, 1)
        ddict.__safe__set__(result, key, value)
    return result


def make_set(serotonin, elements):
    """Создать множество из элементов с дедупликацией. Каждый элемент проверяется на допустимость
    и хэшируется под стресс (через sv.add → check_dict_key), дубликаты схлопываются. Порядок
    добавления сохраняется (как у нашего словаря)."""
    serotonin.stress(depth_cost(0))
    result = sv.new(serotonin)
    for el in elements:
        sv.add(result, el)                       # add: check_dict_key (допустимость + hash-стресс) + дедуп
    return result


# ───────────────────────── числовая арифметика ─────────────────────────

def _num_kind(v):
    if isinstance(v, bool):
        return "int"       # логическое в арифметике ведёт себя как целое (0/1)
    if isinstance(v, int):
        return "int"
    if isinstance(v, float):
        return "float"
    if isinstance(v, Dec):
        return "decimal"
    return None


def _int_to_float(x):
    # Перевод целого в дробное для смешанной арифметики. Если целое не помещается в дробное —
    # чистая ошибка (как и при делении), а не молчаливый inf и не сырое OverflowError.
    try:
        return float(x)
    except OverflowError:
        _err_value("int too large to convert to float")


def float_и_decimal(opname, ka, kb):
    """Отказ «float с Decimal» теми же словами, что у Python: имена в порядке операндов,
    `decimal.Decimal` полным именем, у степени — `** or pow()`.

    ⚠ Раньше порядок был всегда «'float' and 'Decimal'», а у `**` не было «or pow()» —
    текст расходился с питоновским в двух местах из трёх."""
    имя = {"float": "float", "decimal": "decimal.Decimal"}
    if opname == "**":
        opname = "** or pow()"
    _type_error("unsupported operand type(s) for %s: '%s' and '%s'" % (opname, имя[ka], имя[kb]))


def _coerce(serotonin, a, b, opname):
    """Привести два числа к общему типу.
    int↔float → float; int↔Decimal → Decimal; float↔Decimal → ОШИБКА. Списывает стресс за
    приведение большого целого. Возвращает (kind, x, y). Не-число — ошибка типа."""
    ka, kb = _num_kind(a), _num_kind(b)
    if ka is None or kb is None:
        # `"%d items" % 5` — питоновское форматирование строкой. Здесь его нет, и модель
        # напишет его не задумываясь: это одна из самых въевшихся привычек. Отличаем по
        # тому, что СЛЕВА строка или байты и операция — процент; всё остальное (`5 % "a"`)
        # неверно и в Python тоже, значит обычная ошибка типов.
        if opname == "%" and isinstance(a, (str, bytes)):
            from ..errors import ErrorKind as _Вид
            from ..errors import TyphonError as _Ошибка
            from ..lang.parser import ПРИПИСКА as _Приписка
            raise _Ошибка(
                _Вид.PYTHON_MISMATCH,
                "%-formatting for strings is blocked here. Use an f-string -- `f\"{x} items\"` "
                "-- or the `format` method: `\"{} items\".format(x)`. " + _Приписка,
                None, mismatch="percent-format")
        _type_error("unsupported operand type(s) for %s: '%s' and '%s'"
                    % (opname, type_name(a), type_name(b)))
    # логическое -> целое
    if isinstance(a, bool):
        a = int(a)
    if isinstance(b, bool):
        b = int(b)
    if ka == kb:
        return ka, a, b
    pair = {ka, kb}
    if pair == {"float", "decimal"}:
        float_и_decimal(opname, ka, kb)
    if pair == {"int", "float"}:
        ai = a if ka == "int" else b
        serotonin.stress(1)
        serotonin.stress_magnitude(ai, _РАЗРЯДЫ_БИТ)
        serotonin.stress(_bits(ai))
        return "float", _int_to_float(a) if ka == "int" else a, \
                        _int_to_float(b) if kb == "int" else b
    # {int, decimal}: int → Dec с КВАДРАТИЧНЫМ зарядом (смена основания 2→10 квадратична).
    # dv.from_int списывает 1 + бит(n)² сам. Это и закрывает дыру линейного заряда int→Decimal.
    x = dv.from_int(serotonin, a) if ka == "int" else a
    y = dv.from_int(serotonin, b) if kb == "int" else b
    return "decimal", x, y


def _stress_binary(serotonin, kind, a, b):
    """Линейный стресс: 1 + размер большего операнда (для +, −, сравнений, битовых)."""
    # Пол и размер — разные страхи. Гейт на ОБА операнда: длинное число может
    # прийти любым из них, а `max` вычислился бы уже после того, как оба размера посчитаны.
    serotonin.stress(1)                              # пол: плата за сам шаг
    serotonin.stress_magnitude(a if isinstance(a, int) else 0, _РАЗРЯДЫ_БИТ)
    serotonin.stress_magnitude(b if isinstance(b, int) else 0, _РАЗРЯДЫ_БИТ)
    serotonin.stress(max(_size(a), _size(b)))        # размер большего


def _stress_mul(serotonin, a, b):
    """Стресс умножения/деления нацело: произведение размеров (реальная тяжесть).

    Здесь живёт классический прямоугольник: перемножение двух длинных чисел —
    это работа, пропорциональная произведению их разрядностей, и она случится ДО того, как
    мы успеем испугаться, если не гейтить заранее."""
    serotonin.stress(1)                              # пол: плата за сам шаг
    serotonin.stress_magnitude(a if isinstance(a, int) else 0, _РАЗРЯДЫ_БИТ)
    serotonin.stress_magnitude(b if isinstance(b, int) else 0, _РАЗРЯДЫ_БИТ)
    serotonin.stress(_size(a))                       # «списать ширину»
    # безопасно: оба множителя ограничены гейтами по разрядности выше и оплачены по отдельности
    serotonin.stress(_size(a) * _size(b))            # доплата до произведения размеров


def add(serotonin, a, b):
    # строки
    if isinstance(a, str) and isinstance(b, str):
        serotonin.stress(1)
        serotonin.stress_magnitude(len(a), _ЭЛЕМЕНТЫ_БИТ)
        serotonin.stress_magnitude(len(b), _ЭЛЕМЕНТЫ_БИТ)
        serotonin.stress(len(a))
        serotonin.stress(len(b))
        return a + b
    # байты
    if isinstance(a, bytes) and isinstance(b, bytes):
        serotonin.stress(1)
        serotonin.stress_magnitude(len(a), _ЭЛЕМЕНТЫ_БИТ)
        serotonin.stress_magnitude(len(b), _ЭЛЕМЕНТЫ_БИТ)
        serotonin.stress(len(a))
        serotonin.stress(len(b))
        return a + b
    # списки / кортежи — конкатенация
    if isinstance(a, list) and isinstance(b, list):
        stress_traverse(serotonin, a, 0)
        stress_traverse(serotonin, b, 0)
        return a + b
    if isinstance(a, tuple) and isinstance(b, tuple):
        stress_traverse(serotonin, a, 0)
        stress_traverse(serotonin, b, 0)
        return a + b
    # числа
    kind, x, y = _coerce(serotonin, a, b, "+")
    if kind == "decimal":
        return x + y
    _stress_binary(serotonin, kind, x, y)
    return x + y


def sub(serotonin, a, b):
    if isinstance(a, sv.TyphonSet) or isinstance(b, sv.TyphonSet):
        _need_both_sets(a, b, "-"); return _set_difference(serotonin, a, b)
    kind, x, y = _coerce(serotonin, a, b, "-")
    if kind == "decimal":
        return x - y
    _stress_binary(serotonin, kind, x, y)
    return x - y


def _repeat_seq(serotonin, seq, n, level_traverse):
    """Повтор последовательности (строка/список/кортеж) n раз. Оценка размера ДО построения."""
    if isinstance(n, bool):
        n = int(n)
    if not isinstance(n, int):
        _type_error("can't multiply sequence by non-int")
    # Множитель обязан быть представим в машинном слове: `10**20 * ''` роняет питоновское
    # повторение `OverflowError` даже на ПУСТОЙ последовательности — до всякой работы, на
    # переводе множителя в индексный тип. Наружу выходила внутренняя ошибка.
    # Границу берём ту же, что у аргументов методов (см. `_need_int` в DANGER_methods).
    if n < -(2 ** 31) or n > 2 ** 31 - 1:
        _err_value("cannot fit 'int' into an index-sized integer")
    if n <= 0:
        serotonin.stress(1)
        return type(seq)()
    if isinstance(seq, (str, bytes)):
        # Повторение строки/байтов: длина результата — произведение. Гейт на ОБА множителя.
        serotonin.stress(1)                          # пол: плата за сам шаг
        serotonin.stress_magnitude(len(seq), _ЭЛЕМЕНТЫ_БИТ)
        serotonin.stress_magnitude(n, _ПОВТОР_БИТ)   # множитель приходит ОТ СКРИПТА
        serotonin.stress(len(seq))                   # «списать ширину»
        # безопасно: длина и множитель ограничены гейтами выше и оплачены по отдельности
        serotonin.stress(len(seq) * n)               # доплата до длины результата
        return seq * n
    # список/кортеж: стресс = n обходов содержимого (без дедупликации)
    serotonin.stress(1)
    for _ in range(n):
        stress_traverse(serotonin, seq, 0)
    return seq * n


def mul(serotonin, a, b):
    # строка/байты * целое  /  целое * строка/байты
    if isinstance(a, (str, bytes)) and _num_kind(b) == "int":
        return _repeat_seq(serotonin, a, b, 0)
    if isinstance(b, (str, bytes)) and _num_kind(a) == "int":
        return _repeat_seq(serotonin, b, a, 0)
    # список/кортеж * целое
    if isinstance(a, (list, tuple)) and _num_kind(b) == "int":
        return _repeat_seq(serotonin, a, b, 0)
    if isinstance(b, (list, tuple)) and _num_kind(a) == "int":
        return _repeat_seq(serotonin, b, a, 0)
    # числа
    kind, x, y = _coerce(serotonin, a, b, "*")
    if kind == "decimal":
        return x * y
    # Пол НАД условием: ветка целых платит только через `_stress_mul`, и своей платы у
    # неё не было (каждый слой платит сам).
    serotonin.stress(1)                              # пол: плата за сам шаг
    if kind == "int":
        _stress_mul(serotonin, x, y)
    else:
        serotonin.stress(1)                          # пол: плата за сам шаг
        serotonin.stress_magnitude(x if isinstance(x, int) else 0, _РАЗРЯДЫ_БИТ)
        serotonin.stress_magnitude(y if isinstance(y, int) else 0, _РАЗРЯДЫ_БИТ)
        serotonin.stress(_size(x))                   # «списать ширину»
        # безопасно: оба множителя ограничены гейтами по разрядности выше и оплачены по отдельности
        serotonin.stress(_size(x) * _size(y))        # доплата до произведения размеров
    return x * y


def truediv(serotonin, a, b):
    kind, x, y = _coerce(serotonin, a, b, "/")
    if kind == "decimal":
        return x / y
    if _is_zero(y):
        raise _err(ErrorKind.ZERO_DIVISION, "division by zero")
    _stress_binary(serotonin, kind, x, y)
    if kind == "int":
        # истинное деление целых -> дробное. Делим напрямую (Python округляет корректно и
        # не переполняется на промежуточном float, в отличие от float(x)/float(y)). Если же
        # сам РЕЗУЛЬТАТ не помещается в дробное — чистая ошибка, а не сырое OverflowError.
        try:
            return x / y
        except OverflowError:
            _err_value("integer division result too large for a float")
    return x / y


def floordiv(serotonin, a, b):
    kind, x, y = _coerce(serotonin, a, b, "//")
    if kind == "decimal":
        return x // y
    if _is_zero(y):
        raise _err(ErrorKind.ZERO_DIVISION, "division by zero")
    _stress_mul(serotonin, x, y)
    return x // y


def mod(serotonin, a, b):
    # 0.11.1: `'%d items' % n` — форматирование строки, как в Python. Байты — по-прежнему
    # отказ с рецептом (`_coerce`).
    if type(a) is str:
        from . import DANGER_percent as _процент
        return _процент.percent_format(serotonin, a, b)
    kind, x, y = _coerce(serotonin, a, b, "%")
    if kind == "decimal":
        return x % y
    if _is_zero(y):
        raise _err(ErrorKind.ZERO_DIVISION, "integer division or modulo by zero")
    _stress_mul(serotonin, x, y)
    return x % y


def _is_zero(v):
    return v == 0


def power(serotonin, a, b):
    """Возведение в степень. Размер результата оценивается ЗАРАНЕЕ и стресс списывается по
    квадрату этого размера ДО вычисления — поэтому `10**100000` умирает на оценке."""
    ka, kb = _num_kind(a), _num_kind(b)
    if ka is None or kb is None:
        _type_error("unsupported operand type(s) for ** or pow(): '%s' and '%s'"
                    % (type_name(a), type_name(b)))
    bi = int(a) if isinstance(a, bool) else a
    ei = int(b) if isinstance(b, bool) else b
    # целое в неотрицательную целую степень -> большое целое, оцениваем размер заранее
    if isinstance(bi, int) and isinstance(ei, int) and ei >= 0:
        if bi in (-1, 0, 1) or ei == 0:
            serotonin.stress(4)
            return bi ** ei
        est_bits = _bits(bi) * ei            # ~разрядов в результате (бигнум при огромном показателе)
        stress_square(serotonin, est_bits)         # квадрат размера результата, через гейт (est_bits² не считаем вслепую)
        return bi ** ei
    # иначе результат дробный/Decimal/конечный — фиксированная база
    kind, x, y = _coerce(serotonin, a, b, "**")
    if kind == "decimal":
        return x ** y
    serotonin.stress(8)
    try:
        return x ** y
    except (OverflowError, ValueError, ZeroDivisionError):
        _type_error("invalid result of exponentiation")


def _mod_inverse(serotonin, a, m):
    """Модулярно-обратное a по модулю m через расширенный Евклид (для pow с отрицательной степенью).
    Числа не превышают |m| — безопасно. Всю арифметику ведём через mul/mod/floordiv/sub: они берут
    стресс 1 + size×size (реальная тяжесть деления/умножения), а не линейно. gcd(a,m)!=1 → обратного нет."""
    am = -m if m < 0 else m
    old_r, r = mod(serotonin, a, am), am
    old_s, s = 1, 0
    while r != 0:                                # сравнение с 0 — дешёвый контроль, без стресса
        serotonin.stress(1)                      # самозаряд слоя per-итерацию (не полагаемся на mul/mod/sub)
        q = floordiv(serotonin, old_r, r)
        old_r, r = r, sub(serotonin, old_r, mul(serotonin, q, r))
        old_s, s = s, sub(serotonin, old_s, mul(serotonin, q, s))
    if old_r != 1:
        _err_value("base is not invertible for the given modulus")
    return mod(serotonin, old_s, m)


def power_mod(serotonin, a, b, m):
    """Модулярное возведение в степень pow(a, b, m) БЕЗОПАСНО: square-and-multiply, всё по модулю m,
    числа никогда не превышают размер m. Наивное (a**b)%m материализовало бы гигантское число — здесь
    его нет. Умножение/остаток шага идут через mul/mod (стресс 1 + size×size — реальная тяжесть, а не
    линейная), а за сдвиг/проверку бита показателя берём отдельный линейный стресс по разрядам e (e
    убывает). Поэтому даже астрономический показатель стоит ~log(показателя), как и должно.
    Все три — целые (bool как 0/1); m != 0; b < 0 → модулярно-обратное основания (как Python 3.8+).
    Знак результата — по модулю m (питоновская семантика %), сверяется с настоящим pow в тестах."""
    x = _require_int(a, "pow")
    e = _require_int(b, "pow")
    md = _require_int(m, "pow")
    if md == 0:
        _err_value("pow() 3rd argument cannot be 0")
    if e < 0:
        x = _mod_inverse(serotonin, x, md)
        e = -e
    base = mod(serotonin, x, md)                      # x % md — под стресс size×size
    result = mod(serotonin, 1, md)                    # 1 % md (|m|==1 → 0, иначе 1) — дёшево
    while e > 0:
        serotonin.stress(1)
        serotonin.stress_magnitude(e, _РАЗРЯДЫ_БИТ)
        serotonin.stress(_bits(e))                # сдвиг и проверка бита показателя — линейно по разрядам e
        if e & 1:
            result = mod(serotonin, mul(serotonin, result, base), md)
        e >>= 1
        if e > 0:
            base = mod(serotonin, mul(serotonin, base, base), md)
    return result


def lshift(serotonin, a, b):
    x, y = _require_int(a, "<<"), _require_int(b, "<<")
    if y < 0:
        _err_value("negative shift count")
    result_bits = _bits(x) + y               # ~разрядов в результате (бигнум при огромном сдвиге y)
    stress_square(serotonin, result_bits)          # квадрат размера результата, через гейт (result_bits² не считаем вслепую)
    return x << y


def rshift(serotonin, a, b):
    x, y = _require_int(a, ">>"), _require_int(b, ">>")
    if y < 0:
        _err_value("negative shift count")
    serotonin.stress(1)
    serotonin.stress_magnitude(x, _РАЗРЯДЫ_БИТ)
    serotonin.stress(_bits(x))
    return x >> y


def bit_and(serotonin, a, b):
    if isinstance(a, sv.TyphonSet) or isinstance(b, sv.TyphonSet):
        _need_both_sets(a, b, "&"); return _set_intersection(serotonin, a, b)
    x, y = _require_int(a, "&"), _require_int(b, "&")
    _stress_binary(serotonin, "int", x, y)
    return x & y


def _update_pair(serotonin, pair, index):
    serotonin.stress(1)
    if isinstance(pair, (list, tuple, str, bytes)):
        size = len(pair)
        if size == 2:
            return pair
    else:
        # A pair may itself be an iterator. Consume it once, retaining at most two values.
        size = 0
        items = []
        for element in iter_stream(serotonin, pair):
            serotonin.stress_magnitude(size, ITERATION_BITS)
            if size < 2:
                items.append(element)
            size += 1
        if size == 2:
            return items
    raise _err(ErrorKind.VALUE, "dictionary update sequence element #%d has length %d; 2 is required"
               % (index, size))


def update_dict(serotonin, target, source):
    """Insert through the guest dictionary in order, committing one valid pair at a time."""
    serotonin.stress(1)
    if source is target:
        return
    if isinstance(source, ddict.TyphonDict):
        pairs = ddict.iter_pairs(source)
    else:
        pairs = iter_stream(serotonin, source)
    for index, pair in enumerate(pairs):
        serotonin.stress_magnitude(index, ITERATION_BITS)
        key, value = _update_pair(serotonin, pair, index)
        check_dict_key(serotonin, key)
        stress_traverse(serotonin, value, 1)
        ddict.__safe__set__(target, key, value)


def in_place_or(serotonin, left, right):
    serotonin.stress(1)
    if isinstance(left, ddict.TyphonDict):
        update_dict(serotonin, left, right)
        return left
    return binary(serotonin, "|", left, right, augmented=True)


def bit_or(serotonin, a, b):
    if isinstance(a, ddict.TyphonDict) or isinstance(b, ddict.TyphonDict):
        serotonin.stress(1)
        if not (isinstance(a, ddict.TyphonDict) and isinstance(b, ddict.TyphonDict)):
            _type_error("unsupported operand type(s) for |: '%s' and '%s'" % (type_name(a), type_name(b)))
        result = ddict.shallow_copy(a)
        update_dict(serotonin, result, b)
        return result
    if isinstance(a, sv.TyphonSet) or isinstance(b, sv.TyphonSet):
        _need_both_sets(a, b, "|"); return _set_union(serotonin, a, b)
    x, y = _require_int(a, "|"), _require_int(b, "|")
    _stress_binary(serotonin, "int", x, y)
    return x | y


def bit_xor(serotonin, a, b):
    if isinstance(a, sv.TyphonSet) or isinstance(b, sv.TyphonSet):
        _need_both_sets(a, b, "^"); return _set_symdiff(serotonin, a, b)
    x, y = _require_int(a, "^"), _require_int(b, "^")
    _stress_binary(serotonin, "int", x, y)
    return x ^ y


def binary(serotonin, op, a, b, *, augmented=False, position=None):
    """Бинарный оператор языка по его знаку. Точка входа протокола объекта (0.10.0): объект
    пакета с любой стороны — `DANGER_protocol.бинарный` (левый, отражённый, отказ); иначе —
    функция операции. Через неё идут выражения, составное присваивание и `sum`."""
    operation = _БИНАРНЫЕ.get(op)
    if operation is None:
        kind = "augmented operator" if augmented else "operator"
        raise TyphonError(ErrorKind.INTERNAL, "internal error: unknown %s %r" % (kind, op), position)
    if type(a) is _ХЭНДЛ or type(b) is _ХЭНДЛ:
        return _протокол().бинарный(serotonin, op, a, b)
    return operation(serotonin, a, b)


def _require_int(v, op):
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, int):
        return v
    _type_error("unsupported operand type for %s: '%s'" % (op, type_name(v)))


def matmul(serotonin, a, b):
    """У базовых значений языка операция не определена."""
    serotonin.stress(1)
    _type_error("unsupported operand type(s) for @: '%s' and '%s'" %
                (type_name(a), type_name(b)))


# Знак → операция. Тот же набор, что у разбора; `binary` выше берёт отсюда.
_БИНАРНЫЕ = {
    "@": matmul,
    "+": add, "-": sub, "*": mul, "/": truediv, "//": floordiv, "%": mod, "**": power,
    "<<": lshift, ">>": rshift, "&": bit_and, "|": bit_or, "^": bit_xor,
}


# унарные

def neg(serotonin, a):
    if _num_kind(a) is None:
        if type(a) is _ХЭНДЛ:
            return _протокол().унарный(serotonin, "-", a)
        _type_error("bad operand type for unary -: '%s'" % type_name(a))
    if isinstance(a, Dec):
        return -a
    x = int(a) if isinstance(a, bool) else a
    serotonin.stress(1)
    # Гейт только на ЦЕЛОЕ: у дробного разрядность постоянна (машинное слово), длинным
    # числом оно стать не может, и мерить там нечего. Первая версия ставила гейт всегда и
    # роняла `-1.5` внутренней ошибкой.
    serotonin.stress_magnitude(x if isinstance(x, int) else 0, _РАЗРЯДЫ_БИТ)
    serotonin.stress(_size(x))
    return -x


def pos(serotonin, a):
    if _num_kind(a) is None:
        if type(a) is _ХЭНДЛ:
            return _протокол().унарный(serotonin, "+", a)
        _type_error("bad operand type for unary +: '%s'" % type_name(a))
    if isinstance(a, Dec):
        return +a
    x = int(a) if isinstance(a, bool) else a
    serotonin.stress(1)
    # Гейт только на ЦЕЛОЕ: у дробного разрядность постоянна (машинное слово), длинным
    # числом оно стать не может, и мерить там нечего. Первая версия ставила гейт всегда и
    # роняла `-1.5` внутренней ошибкой.
    serotonin.stress_magnitude(x if isinstance(x, int) else 0, _РАЗРЯДЫ_БИТ)
    serotonin.stress(_size(x))
    return +x


def invert(serotonin, a):
    if type(a) is _ХЭНДЛ:
        return _протокол().унарный(serotonin, "~", a)
    x = _require_int(a, "~")
    serotonin.stress(1)
    serotonin.stress_magnitude(x, _РАЗРЯДЫ_БИТ)
    serotonin.stress(_bits(x))
    return ~x


def not_(serotonin, a, registry=None):
    serotonin.stress(1)
    return not truthiness(serotonin, a, registry)   # реестр протянут: `not h` — тот же логический контекст


# ───────────────────────── сравнения ─────────────────────────

def _deep_equal(serotonin, a, b, level=0):
    serotonin.stress(depth_cost(level))
    # контейнеры сравниваем поэлементно (не питоновским == — иначе мимо стресса и по циклам)
    if isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            return False
        deeper = level + 1
        for x, y in zip(a, b):
            if not _deep_equal(serotonin, x, y, deeper):
                return False
        return True
    if isinstance(a, tuple) and isinstance(b, tuple):
        if len(a) != len(b):
            return False
        deeper = level + 1
        for x, y in zip(a, b):
            if not _deep_equal(serotonin, x, y, deeper):
                return False
        return True
    if isinstance(a, ddict.TyphonDict) and isinstance(b, ddict.TyphonDict):
        if ddict.length(a) != ddict.length(b):
            return False
        deeper = level + 1
        for k, av in ddict.iter_pairs(a):
            found, bv = ddict.lookup(b, k)
            if not found:
                return False
            if not _deep_equal(serotonin, av, bv, deeper):
                return False
        return True
    if isinstance(a, sv.TyphonSet) and isinstance(b, sv.TyphonSet):
        if sv.length(a) != sv.length(b):
            return False
        for x in sv.iter_items(a):
            if not sv.contains(b, x):          # порядконезависимо: каждый элемент a есть в b
                return False
        return True                            # длины равны + дубликатов нет → множества равны
    if is_container(a) or is_container(b):
        return False   # контейнер с не-таким-контейнером / со скаляром — не равны
    # скаляры: числовое/строковое равенство по семантике Python (1 == 1.0 -> True)
    if isinstance(a, str) or isinstance(b, str):
        if isinstance(a, str) and isinstance(b, str):
            _stress_scalar_compare(serotonin, a, b)
            return a == b
        return False
    if isinstance(a, bytes) or isinstance(b, bytes):
        if isinstance(a, bytes) and isinstance(b, bytes):
            _stress_scalar_compare(serotonin, a, b)
            return a == b
        return False
    if a is None or b is None:
        return a is b
    # числа (включая bool как 0/1)
    if _num_kind(a) is not None and _num_kind(b) is not None:
        _stress_scalar_compare(serotonin, a, b)
        # СЕМАНТИКА sNaN (расхождение с буквой ТЗ, п. 7.7, согласовано с архитектором):
        # реальный Python в дефолтном контексте трапит InvalidOperation, когда сигнальный NaN
        # участвует в == или !=. Оракул — этот самый Python, поэтому воспроизводим трап:
        # sNaN в ==/!= → TyphonError(VALUE). ТИХИЙ NaN при этом сравнивается «молча»
        # (Dec.__eq__/_dec_equal вернёт False/True без ошибки) — тоже как в Python.
        if isinstance(a, Dec) or isinstance(b, Dec):
            return a == b   # Dec: настоящий оператор — сам списывает self._serotonin; sNaN → TyphonError
        return a == b
    if is_object_like(a) or is_object_like(b):
        # Объектоподобные (ленивые, модули, шаблон, совпадение, пробник, хэндл) — по
        # тождеству, как объект без __eq__ в Python: сам себе равен, другому такому же — нет.
        #
        # Для ХЭНДЛА это не разрешение, а обязанность. Без него хэндл проваливался бы в
        # хвост и оказывался не равен САМОМУ СЕБЕ — а на тождестве держатся `x in [x]` и
        # `list.index`, то есть скрипт не смог бы найти собственный объект в собственном
        # списке. Сравнение хэндла с чем угодно ДРУГИМ остаётся ложью само собой: пара
        # разных типов сюда доходит только если хотя бы одно объектоподобно, и `a is b`
        # для разных объектов ложно.
        #
        # Проверка стоит ЗДЕСЬ, а не выше по функции, сознательно: она лежала бы на горячем
        # пути всякого сравнения скаляров, а объектоподобное значение всё равно не ловится
        # ни одной веткой выше (оно не контейнер, не строка, не байты, не «ничего» и не
        # число), так что до этого места доходит гарантированно. Разница по времени видна на
        # любом переборе со сравнением.
        #
        # ⚠ 0.10.0: объект пакета с пометкой `@typhon_compare("==")` — через протокол. Сначала
        # тождество (тот же объект — равен, фасад не зовётся), как в Python.
        if type(a) is _ХЭНДЛ or type(b) is _ХЭНДЛ:
            return _протокол().равны(serotonin, a, b)
        return a is b
    # ХВОСТ. Досюда доходит только пара, в которой хотя бы одно значение не опознано НИ ОДНОЙ
    # веткой выше — то есть тип, которого в языке быть не должно. Законные разнотипные
    # сравнения (`1 == "a"`, `[] == {}`, `None == 1`) сюда НЕ попадают: их разбирают ветки
    # выше и честно отвечают False.
    #
    # Раньше здесь стояло `return False`, и это была тихая ложь: значение оказывалось не равно
    # САМОМУ СЕБЕ, а `x in [x]` давало False. Попасть сюда можно только по нашей ошибке —
    # добавили тип в values/ и забыли и это место, и is_object_like. Молчать нельзя.
    raise TyphonError(ErrorKind.TYPE, "internal error: cannot compare '%s' and '%s'"
                ""
                % (type_name(a), type_name(b)))


def equal(serotonin, a, b):
    return _deep_equal(serotonin, a, b, 0)


def not_equal(serotonin, a, b):
    if type(a) is _ХЭНДЛ or type(b) is _ХЭНДЛ:
        # Своя пометка `!=` у объекта пакета — её; нет — отрицание `==`, как в Python.
        return _протокол().не_равны(serotonin, a, b)
    return not _deep_equal(serotonin, a, b, 0)


def _compare(serotonin, a, b, level=0):
    """Упорядочивающее сравнение: вернуть -1/0/1 или поднять ошибку типа.
    Платит стресс по узлам (как обход)."""
    serotonin.stress(depth_cost(level))
    # числа (int/float/decimal, bool как число); float↔decimal запрещён
    na, nb = _num_kind(a), _num_kind(b)
    if na is not None and nb is not None:
        if {na, nb} == {"float", "decimal"}:
            raise TyphonError(ErrorKind.TYPE, "comparison between 'float' and 'Decimal' is restricted")
        x = int(a) if isinstance(a, bool) else a
        y = int(b) if isinstance(b, bool) else b
        if isinstance(x, Dec) or isinstance(y, Dec):
            # сравнение с участием Decimal — только через безопасный оператор (он сам заряжает
            # стресс, в т.ч. по показателю); NaN по порядку → TyphonError(VALUE), как и раньше.
            return dv.__safe__cmp3__(x, y)
        _stress_scalar_compare(serotonin, x, y)
        if x < y:
            return -1
        if x > y:
            return 1
        return 0
    if isinstance(a, str) and isinstance(b, str):
        serotonin.stress(1)
        serotonin.stress_magnitude(len(a), _ЭЛЕМЕНТЫ_БИТ)
        serotonin.stress_magnitude(len(b), _ЭЛЕМЕНТЫ_БИТ)
        serotonin.stress(min(len(a), len(b)))
        if a < b:
            return -1
        if a > b:
            return 1
        return 0
    if isinstance(a, bytes) and isinstance(b, bytes):
        serotonin.stress(1)
        serotonin.stress_magnitude(len(a), _ЭЛЕМЕНТЫ_БИТ)
        serotonin.stress_magnitude(len(b), _ЭЛЕМЕНТЫ_БИТ)
        serotonin.stress(min(len(a), len(b)))
        if a < b:
            return -1
        if a > b:
            return 1
        return 0
    if isinstance(a, list) and isinstance(b, list):
        return _compare_seq(serotonin, a, b, level)
    if isinstance(a, tuple) and isinstance(b, tuple):
        return _compare_seq(serotonin, a, b, level)
    if type(a) is _ХЭНДЛ or type(b) is _ХЭНДЛ:
        # Трёхзначное сравнение (сортировка, сравнение списков) — только через `<`, как у
        # сортировки Python: a < b → -1, b < a → 1, иначе равны.
        п = _протокол()
        if п.порядок(serotonin, "<", a, b):
            return -1
        if п.порядок(serotonin, "<", b, a):
            return 1
        return 0
    _type_error("ordering not supported between instances of '%s' and '%s'" % (type_name(a), type_name(b)))


def _compare_seq(serotonin, a, b, level):
    deeper = level + 1
    for x, y in zip(a, b):
        serotonin.stress(1)                          # самозаряд слоя per-элемент (не полагаемся на _compare)
        c = _compare(serotonin, x, y, deeper)
        if c != 0:
            return c
    # общий префикс равен — короче считается меньше
    if len(a) < len(b):
        return -1
    if len(a) > len(b):
        return 1
    return 0


def _both_sets(a, b):
    return isinstance(a, sv.TyphonSet) and isinstance(b, sv.TyphonSet)


def _set_subset(serotonin, a, b):
    """a ⊆ b: каждый элемент a есть в b. Порядконезависимо, через членство (перебор m·n)."""
    for x in sv.iter_items(a):
        if not sv.contains(b, x):
            return False
    return True


def _need_both_sets(a, b, opname):
    """Алгебра множеств требует ОБА операнда — множества (как в Python: {1} | [1] → ошибка типа)."""
    if not (isinstance(a, sv.TyphonSet) and isinstance(b, sv.TyphonSet)):
        _type_error("unsupported operand type(s) for %s: '%s' and '%s'"
                    % (opname, type_name(a), type_name(b)))


def _set_union(serotonin, a, b):
    out = sv.new(serotonin)                              # все элементы a, затем новые из b (add дедупит)
    for x in sv.iter_items(a):
        sv.add(out, x)
    for y in sv.iter_items(b):
        sv.add(out, y)
    return out


def _set_intersection(serotonin, a, b):
    out = sv.new(serotonin)                              # элементы a, которые есть и в b
    for x in sv.iter_items(a):
        if sv.contains(b, x):
            sv.add(out, x)
    return out


def _set_difference(serotonin, a, b):
    out = sv.new(serotonin)                              # элементы a, которых нет в b
    for x in sv.iter_items(a):
        if not sv.contains(b, x):
            sv.add(out, x)
    return out


def _set_symdiff(serotonin, a, b):
    out = sv.new(serotonin)                              # в одном из двух, но не в обоих
    for x in sv.iter_items(a):
        if not sv.contains(b, x):
            sv.add(out, x)
    for y in sv.iter_items(b):
        if not sv.contains(a, y):
            sv.add(out, y)
    return out


# Сравнения множеств — ЧАСТИЧНЫЙ порядок (подмножество), не полный: несравнимая пара даёт False в обе
# стороны. Поэтому модель _compare (−1/0/1) к ним неприменима — перехватываем ДО неё. Множество с
# НЕ-множеством падает в _compare, где ветки для set нет → ошибка типа (как несравнимые типы в Python).
def _порядок_объекта(serotonin, оп, a, b):
    """`<` и т. п. с объектом пакета: левый `оп`, затем отражённый у правого (как Python), а
    не через трёхзначное сравнение — иначе `a > b` звал бы `__lt__` вместо `__gt__`."""
    return _протокол().порядок(serotonin, оп, a, b)


def lt(serotonin, a, b):
    if type(a) is _ХЭНДЛ or type(b) is _ХЭНДЛ:
        return _порядок_объекта(serotonin, "<", a, b)
    if _both_sets(a, b):                                       # строгое подмножество: a ⊂ b
        return sv.length(a) < sv.length(b) and _set_subset(serotonin, a, b)
    return _compare(serotonin, a, b) < 0


def le(serotonin, a, b):
    if type(a) is _ХЭНДЛ or type(b) is _ХЭНДЛ:
        return _порядок_объекта(serotonin, "<=", a, b)
    if _both_sets(a, b):                                       # подмножество (нестрогое): a ⊆ b
        return _set_subset(serotonin, a, b)
    return _compare(serotonin, a, b) <= 0


def gt(serotonin, a, b):
    if type(a) is _ХЭНДЛ or type(b) is _ХЭНДЛ:
        return _порядок_объекта(serotonin, ">", a, b)
    if _both_sets(a, b):                                       # строгое надмножество: a ⊃ b
        return sv.length(b) < sv.length(a) and _set_subset(serotonin, b, a)
    return _compare(serotonin, a, b) > 0


def ge(serotonin, a, b):
    if type(a) is _ХЭНДЛ or type(b) is _ХЭНДЛ:
        return _порядок_объекта(serotonin, ">=", a, b)
    if _both_sets(a, b):                                       # надмножество (нестрогое): a ⊇ b
        return _set_subset(serotonin, b, a)
    return _compare(serotonin, a, b) >= 0


# ───────────────────────── is ─────────────────────────

def is_(serotonin, a, b):
    """`is`: скаляры — по типу И значению; контейнеры — по тождеству (как Python `is`)."""
    serotonin.stress(1)
    if is_container(a) or is_container(b):
        return a is b
    # скаляры
    if a is None or b is None:
        return a is b
    if type(a) is not type(b):
        return False
    if isinstance(a, Dec):
        return a == b   # оба Dec — настоящий оператор (сам списывает self._serotonin)
    _stress_scalar_compare(serotonin, a, b)
    return a == b


# ───────────────────────── членство (in) ─────────────────────────

def contains(serotonin, item, container):
    if isinstance(container, str):
        if not isinstance(item, str):
            _type_error("'in <string>' requires string as left operand, not %s" % type_name(item))
        serotonin.stress(1)
        serotonin.stress_magnitude(len(container), _ЭЛЕМЕНТЫ_БИТ)
        serotonin.stress(len(container))
        return item in container
    if isinstance(container, bytes):
        serotonin.stress(1)
        serotonin.stress_magnitude(len(container), _ЭЛЕМЕНТЫ_БИТ)
        serotonin.stress(len(container))
        if isinstance(item, bytes):
            return item in container                  # подпоследовательность байтов
        if isinstance(item, int):                     # bool тоже int (True=1/False=0), как в Python
            if not (0 <= item <= 255):
                _err_value("byte must be in range(0, 256)")
            return item in container                  # членство одного байта-числа
        _type_error("a bytes-like object is required, not '%s'" % type_name(item))
    if isinstance(container, (list, tuple)):
        serotonin.stress(1)
        for el in container:
            if _deep_equal(serotonin, item, el, 0):
                return True
        return False
    if isinstance(container, ddict.TyphonDict):
        check_dict_key(serotonin, item)
        return ddict.__safe__contains__(container, item)
    if isinstance(container, sv.TyphonSet):
        check_dict_key(serotonin, item)              # неподходящий элемент → ошибка (как unhashable в Python)
        return sv.contains(container, item)
    if isinstance(container, _lazy.LazySeq):
        serotonin.stress(1)
        for el in iter_elements(serotonin, container):   # материализуем ленивое и ищем (огромное умрёт по серотонину)
            if _deep_equal(serotonin, item, el, 0):
                return True
        return False
    if type(container) is _ХЭНДЛ:
        return _протокол().содержит(serotonin, item, container)
    _type_error("argument of type '%s' is not iterable" % type_name(container))


# ───────────────────────── индексация и срезы ─────────────────────────

def _norm_index(i, length):
    if isinstance(i, bool) or not isinstance(i, int):
        _type_error("indices must be integers or slices, not %s" % type_name(i))
    if i < 0:
        i += length
    if i < 0 or i >= length:
        raise _err(ErrorKind.INDEX, "index out of range")
    return i


def get_item(serotonin, container, key):
    if isinstance(container, (list, tuple)):
        serotonin.stress(1)
        idx = _norm_index(key, len(container))
        return container[idx]
    if isinstance(container, str):
        serotonin.stress(1)
        idx = _norm_index(key, len(container))
        return container[idx]
    if isinstance(container, bytes):
        serotonin.stress(1)
        idx = _norm_index(key, len(container))
        return container[idx]                          # bytes[i] — это число (int 0..255)
    if isinstance(container, ddict.TyphonDict):
        check_dict_key(serotonin, key)
        return ddict.__safe__get__(container, key)
    from . import DANGER_regex as _re
    if isinstance(container, _re.Match):
        return _re.match_get_item(serotonin, container, key)   # m[n] / m["имя"] = m.group(...)
    if type(container) is _ХЭНДЛ:
        return _протокол().элемент(serotonin, container, key)
    _type_error("'%s' object is not subscriptable" % type_name(container))


def set_item(serotonin, container, key, value):
    if isinstance(container, list):
        idx = _norm_index(key, len(container))
        stress_traverse(serotonin, value, 0)   # стресс за вставляемое значение
        container[idx] = value
        return
    if isinstance(container, ddict.TyphonDict):
        check_dict_key(serotonin, key)
        stress_traverse(serotonin, value, 0)
        ddict.__safe__set__(container, key, value)
        return
    if type(container) is _ХЭНДЛ:
        _протокол().записать(serotonin, container, key, value)
        return
    if isinstance(container, (tuple, str, bytes)):
        _type_error("'%s' object does not support item assignment" % type_name(container))
    _type_error("'%s' object does not support item assignment" % type_name(container))


def _срез_для_объекта(start, stop, step):
    """Срез индекса объекта пакета — питоновский `slice` (0.10.0). Границы — целые или None;
    шаг 0 решает фасад (длину и смысл знает он). Живёт только внутри скобок индекса."""
    for val in (start, stop, step):
        if val is not None and (isinstance(val, bool) or not isinstance(val, int)):
            _type_error("slice indices must be integers or None")
    return slice(start, stop, step)


def _builtin_slice(serotonin, start, stop, step):
    serotonin.stress(1)
    if isinstance(step, int) and step == 0:
        _err_value("slice step cannot be zero")
    for bound in (step, start, stop):
        if bound is not None:
            if not isinstance(bound, int):
                _type_error("slice indices must be integers or None")
            serotonin.stress_magnitude(int(bound), _ЭЛЕМЕНТЫ_БИТ)
    return slice(start, stop, step)


def get_slice(serotonin, seq, start, stop, step):
    serotonin.stress(1)
    if type(seq) is _ХЭНДЛ:
        return _протокол().элемент(serotonin, seq, _срез_для_объекта(start, stop, step))
    if not isinstance(seq, (list, tuple, str, bytes)):
        _type_error("'%s' object is not subscriptable" % type_name(seq))
    sl = _builtin_slice(serotonin, start, stop, step)
    length = len(range(*sl.indices(len(seq))))
    serotonin.stress_magnitude(length, _ЭЛЕМЕНТЫ_БИТ)
    serotonin.stress(length)
    return seq[sl]


def set_slice(serotonin, seq, start, stop, step, value):
    """Snapshot the replacement, then pay for writeback before touching the destination."""
    serotonin.stress(1)
    if type(seq) is _ХЭНДЛ:
        _протокол().записать(serotonin, seq, _срез_для_объекта(start, stop, step), value)
        return
    if not isinstance(seq, list):
        _type_error("'%s' object does not support item assignment" % type_name(seq))
    sl = _builtin_slice(serotonin, start, stop, step)
    replacement = iter_elements(serotonin, value)
    for item in replacement:
        stress_traverse(serotonin, item, 1)
    positions = range(*sl.indices(len(seq)))
    removed = len(positions)
    added = len(replacement)
    if positions.step != 1 and added != removed:
        _err_value("attempt to assign sequence of size %d to extended slice of size %d" % (added, removed))
    serotonin.stress_magnitude(len(seq) - removed + added, _ЭЛЕМЕНТЫ_БИТ)
    serotonin.stress(removed)  # displaced references and the native recycle buffer
    serotonin.stress(added)
    if removed != added:
        # A reversed pair of bounds with step one inserts at start.
        serotonin.stress(len(seq) - positions.start - removed)
    seq[sl] = replacement



# ───────────────────────── del (0.10.0, флаг `allow_del`) ─────────────────────────
#
# ⚠ ЦЕНА `del` — пол 100 за КАЖДУЮ цель плюс размер работы. Решение пользователя: «del должен
# быть дорогой». Пол — не за работу (удалить имя дёшево), а за то, что удаление меняет
# состояние, на которое опирается остальной скрипт; цикл из миллиона `del` должен стоить
# заметно, а не как миллион присваиваний.
#
# Размер — сдвиг хвоста: удаление из середины списка двигает всё, что правее. Разбор списка
# на миллион по одному с начала квадратичен по работе — и теперь по стрессу: он выгорает.
ЦЕНА_DEL = 100

_НЕ_УДАЛЯЕТСЯ = "'%s' object doesn't support item deletion"     # буква в букву как у Python


def del_item(serotonin, container, key):
    """`del container[key]` — индекс списка или ключ словаря."""
    serotonin.stress(ЦЕНА_DEL)                                   # пол: удаление
    if isinstance(container, list):
        idx = _norm_index(key, len(container))
        # Хвост `[idx, len)` сдвигается на одну позицию. Длина хвоста — длина диапазона, без
        # арифметики в нашем коде: величина ограничена длиной настоящего списка.
        serotonin.stress_magnitude(len(container), _ЭЛЕМЕНТЫ_БИТ)
        serotonin.stress(len(range(idx, len(container))))
        del container[idx]
        return
    if isinstance(container, ddict.TyphonDict):
        check_dict_key(serotonin, key)
        найдено, _ = ddict.pop(container, key)                     # сдвиг хвоста платит словарь
        if not найдено:
            raise _err(ErrorKind.KEY, "key not found")
        return
    if type(container) is _ХЭНДЛ:                                # `@typhon_delitem`
        _протокол().удалить(serotonin, container, key)
        return
    _type_error(_НЕ_УДАЛЯЕТСЯ % type_name(container))


def del_slice(serotonin, container, start, stop, step):
    """`del container[start:stop:step]` — только список, как в Python (кортеж, строка, байты
    неизменяемы). Цена: пол, длина вырезаемого и сдвиг хвоста от первой удаляемой позиции."""
    serotonin.stress(ЦЕНА_DEL)
    if type(container) is _ХЭНДЛ:
        _протокол().удалить(serotonin, container, _срез_для_объекта(start, stop, step))
        return
    if not isinstance(container, list):
        _type_error(_НЕ_УДАЛЯЕТСЯ % type_name(container))
    sl = _builtin_slice(serotonin, start, stop, step)
    позиции = range(*sl.indices(len(container)))
    serotonin.stress_magnitude(len(container), _ЭЛЕМЕНТЫ_БИТ)
    serotonin.stress(len(позиции))                                 # вырезаемое
    if len(позиции):
        # Сдвиг хвоста — от НИЖНЕЙ удаляемой позиции. `min()` по диапазону перебрал бы его
        # целиком; индекс диапазона — O(1).
        нижняя = позиции[-1] if позиции.step < 0 else позиции[0]
        serotonin.stress(len(range(нижняя, len(container))))         # сдвиг хвоста
    del container[sl]


def delete_member(serotonin, value, name, registry=None, type_registry=None):
    """`del value.name`. У значений языка удаляемых членов нет — текст как у записи."""
    serotonin.stress(ЦЕНА_DEL)
    from .DANGER_member_names import check
    check(name)
    if type(value) is _ХЭНДЛ:                                    # `@typhon_delattr`
        _протокол().удалить_атрибут(serotonin, value, name)
        return
    raise TyphonError(ErrorKind.TYPE, "'%s' object attribute '%s' is read-only" % (type_name(value), name))


# ───────────────────────── доступ к методам («точка») ─────────────────────────

def resolve_method(serotonin, value, name, registry=None, type_registry=None):
    """Разрешить обращение `value.name` как вызов метода по белому списку.

    Сама диспетчеризация «точки» — это операция, поэтому списывает стресс (>=1). Бан имён,
    начинающихся или заканчивающихся подчёркиванием — ДО всякого белого списка. Затем поиск
    в реестре методов по типу значения. Возвращает callable, который интерпретатор вызовет
    как method(serotonin, args, kwargs): связывание имён по спецификации метода — внутри обёртки.
    Чего нет в списке — чистая ошибка.
    """
    serotonin.stress(1)
    from .DANGER_member_names import check
    check(name)
    from . import DANGER_handles as _handles
    if _handles.is_handle(value):
        # ХЭНДЛ. Вся механика границы живёт в DANGER_calls: развернуть цель, проверить
        # белый список, развернуть аргументы, замерить, вызвать, проверить платёж,
        # завернуть возврат. Здесь только диспетчеризация — решение принимается там.
        #
        # Возвращается callable с той же сигнатурой (serotonin, args, kwargs), что и у
        # методов встроенных типов: эвалюатор не должен знать, чей это метод.
        from . import DANGER_calls as _calls
        def _вызов_фасада(sero, args, kwargs, _v=value, _n=name):
            return _calls.вызвать_метод(sero, registry, type_registry, _v, _n, args, kwargs)
        return _вызов_фасада
    from . import DANGER_methods as methods   # отложенный импорт, чтобы не было кольца импорта
    method = methods.lookup(value, name, registry)
    if method is None:
        _нет_у_decimal(value, name)
        raise TyphonError(ErrorKind.TYPE, "'%s' object has no attribute '%s'" % (type_name(value), name), guest_type="AttributeError")
    return method


# Открытые члены питоновского `decimal.Decimal` (одинаковы в 3.11–3.13). Нужны только чтобы
# отличить «у Python есть, здесь нет» от опечатки.
_ЧЛЕНЫ_DECIMAL_PYTHON = frozenset((
    "adjusted", "as_integer_ratio", "as_tuple", "canonical", "compare", "compare_signal",
    "compare_total", "compare_total_mag", "conjugate", "copy_abs", "copy_negate", "copy_sign",
    "exp", "fma", "from_float", "imag", "is_canonical", "is_finite", "is_infinite", "is_nan",
    "is_normal", "is_qnan", "is_signed", "is_snan", "is_subnormal", "is_zero", "ln", "log10",
    "logb", "logical_and", "logical_invert", "logical_or", "logical_xor", "max", "max_mag", "min",
    "min_mag", "next_minus", "next_plus", "next_toward", "normalize", "number_class", "quantize",
    "radix", "real", "remainder_near", "rotate", "same_quantum", "scaleb", "shift", "sqrt",
    "to_eng_string", "to_integral", "to_integral_exact", "to_integral_value",
))


def _нет_у_decimal(value, name):
    """Член Decimal, который у Python есть, а здесь нет: `d.sqrt()`, `d.quantize(...)`.

    ⚠ Раньше ответ был питоновский — «'Decimal' object has no attribute 'sqrt'». Это
    неправда о Python: у него атрибут есть. Агент, прочитавший такой текст, ищет опечатку
    или решает, что дело в версии. Правило архитектора: либо как у Python, либо явный
    отказ, — здесь отказ, с тем, что есть взамен."""
    if not isinstance(value, Dec) or name not in _ЧЛЕНЫ_DECIMAL_PYTHON:
        return
    raise TyphonError(
        ErrorKind.PYTHON_MISMATCH,
        "`Decimal.%s` is not available here. Decimal here has the operators, `round(x, n)`, "
        "`int(x)`, `float(x)` and the methods is_finite, is_infinite, is_nan, is_qnan, "
        "is_signed, is_snan, is_zero; `math` functions accept a Decimal but return a float"
        % name, None, mismatch="decimal-method",
        debug="у питоновского Decimal член %s есть, у нашего — нет" % name)


def resolve_member_read(serotonin, value, name, registry=None, type_registry=None):
    """Разрешить `value.name` как ЧТЕНИЕ члена по белому списку (зеркало resolve_method).
    Диспетчеризация — операция, берёт стресс (>=1). Имена с подчёркиванием забанены ДО списка.
    Возвращает связанный геттер (serotonin) -> результат; чего нет в списке чтения — чистая ошибка."""
    serotonin.stress(1)
    from .DANGER_member_names import check
    check(name)
    from . import DANGER_handles as _handles
    if _handles.is_handle(value):
        from . import DANGER_calls as _calls
        def _чтение_свойства(sero, _v=value, _n=name):
            return _calls.прочитать_свойство(sero, registry, type_registry, _v, _n)
        return _чтение_свойства
    from . import DANGER_methods as methods
    getter = methods.member_read_lookup(value, name)
    if getter is None:
        if methods.lookup(value, name) is not None:
            _член_как_значение(value, name)
        _нет_у_decimal(value, name)                 # `d.real`, `d.sqrt` без вызова
        raise TyphonError(ErrorKind.TYPE, "'%s' object has no attribute '%s'" % (type_name(value), name), guest_type="AttributeError")
    return getter


def read_member(serotonin, value, name, registry=None, type_registry=None):
    """Прочитать объявленный член с оплатой поиска и геттера."""
    getter = resolve_member_read(serotonin, value, name, registry, type_registry)
    return getter(serotonin)


def _член_как_значение(value, name):
    """Метод или функция модуля, взятые БЕЗ вызова: `s = math.sqrt`, `key=xs.count`.

    ⚠ Раньше здесь был текст «'module' object has no attribute 'sqrt'» — неправда: атрибут
    есть, а ошибка в том, что функцию нельзя положить в переменную. Автор, прочитавший «нет
    атрибута», искал опечатку там, где её нет. Собственные и встроенные функции отвечали так
    уже давно (`x = len`) — теперь так же члены, с тем же признаком."""
    from . import DANGER_math as _math
    from . import DANGER_regex as _re
    if _math.is_math_module(value):
        полное = "math.%s" % name
    elif isinstance(value, _re.ReModule):
        полное = "tre.%s" % name
    else:
        from . import DANGER_files as _files
        полное = _files.полное_имя_члена(value, name)     # `os.listdir`, `os.path.join`
    if полное is not None:
        текст = ("`%s` is a function, not a value: it can only be called, `%s(...)`. "
                 "Functions are not values here, so they cannot be passed as arguments "
                 "either" % (полное, полное))
    else:
        текст = ("`.%s` is a method of %s, not a value: it can only be called, `x.%s(...)`. "
                 "Methods are not values here, so they cannot be passed as arguments "
                 "either" % (name, type_name(value), name))
    raise TyphonError(ErrorKind.PYTHON_MISMATCH, текст, None, mismatch="func-as-value")


def resolve_member_write(serotonin, value, name, registry=None, type_registry=None):
    """Разрешить `value.name = ...` как ЗАПИСЬ члена по белому списку (зеркало).
    Берёт стресс (>=1), банит подчёркивания. Возвращает связанный сеттер (serotonin, new) -> None;
    чего нет в списке записи — чистая ошибка."""
    serotonin.stress(1)
    from .DANGER_member_names import check
    check(name)
    from . import DANGER_handles as _handles
    if _handles.is_handle(value):
        from . import DANGER_calls as _calls
        def _запись_свойства(sero, новое, _v=value, _n=name):
            return _calls.записать_свойство(sero, registry, type_registry, _v, _n, новое)
        return _запись_свойства
    from . import DANGER_methods as methods
    setter = methods.member_write_lookup(value, name)
    if setter is None:
        raise TyphonError(ErrorKind.TYPE, "'%s' object attribute '%s' is read-only" % (type_name(value), name))
    return setter


# ───────────────────────── операции в поддержку интерпретатора ─────────────────────────

def in_place_add(serotonin, a, b):
    """List += keeps the receiver, including any prefix obtained before an iteration error."""
    # A facade on the right gets its reflected operator before list iteration.
    if isinstance(a, list) and type(b) is not _ХЭНДЛ:
        serotonin.stress(1)
        if isinstance(b, (list, tuple)):
            stress_traverse(serotonin, b, 0)
            a.extend(b)
        else:
            for index, item in enumerate(iter_stream(serotonin, b)):
                serotonin.stress_magnitude(index, ITERATION_BITS)
                stress_traverse(serotonin, item, 1)
                a.append(item)
        return a
    return binary(serotonin, "+", a, b, augmented=True)


def in_place_mul(serotonin, a, b):
    """`a *= b`. Список — повторить содержимое НА МЕСТЕ b раз (тот же объект); иначе — обычное
    новое значение (= mul). Стресс за список — как в _repeat_seq (1 + b обходов содержимого)."""
    if isinstance(a, list) and type(b) is not _ХЭНДЛ:
        serotonin.stress(1)
        if not isinstance(b, int):
            _type_error("can't multiply sequence by non-int of type '%s'" % type_name(b))
        b = int(b)
        serotonin.stress_magnitude(b, _ПОВТОР_БИТ)
        if b > maxsize or b < -maxsize - 1:
            raise TyphonError(ErrorKind.VALUE, "cannot fit 'int' into an index-sized integer",
                              guest_type="OverflowError")
        if b <= 0:
            serotonin.stress(len(a))
            a.clear()
            return a
        if not a:
            return a
        serotonin.stress(b)
        for _ in range(b):
            stress_traverse(serotonin, a, 0)
        a *= b
        return a
    return binary(serotonin, "*", a, b, augmented=True)


# ─────────────────────────────────────────────────────────────────────────────
# ЧТО ПЕРЕЧИСЛЯЕМО — один источник правды.
#
# ⚠ Кортеж перечисляемых типов вынесен из `iter_elements` наружу, чтобы `enumerate`, `zip` и
# `reversed` могли спросить «умеешь ли ты в принципе», НЕ материализуя источник. Раньше они
# не спрашивали вовсе: конструирование проходило, а отказ приходил при обходе — иногда сильно
# позже, если объект передали дальше.
#
# Пугаться положено ДО действия. И практически: скрипт написал `enumerate(не то)` в
# одной строке, а упал в цикле через двадцать — ищи причину.
#
# Список собирается лениво, как `_object_like_types`: три обращения к `sys.modules` на каждый
# вызов заметны на горячем пути, а типы после загрузки не меняются.
_ПЕРЕЧИСЛЯЕМЫЕ = None


def _перечисляемые_типы():
    global _ПЕРЕЧИСЛЯЕМЫЕ
    if _ПЕРЕЧИСЛЯЕМЫЕ is None:
        _ПЕРЕЧИСЛЯЕМЫЕ = (str, bytes, list, tuple,
                          ddict.TyphonDict, sv.TyphonSet, _lazy.LazySeq)
    return _ПЕРЕЧИСЛЯЕМЫЕ


def is_iterable(value):
    """Перечисляемо ли значение — БЕЗ материализации.

    ⚠ Дёшево и фиксированно по цене: смотрим тип, содержимое не трогаем. Сделать проверку
    пропорциональной длине значило бы превратить `enumerate(миллион)` в обход — то есть убить
    смысл ленивой последовательности ровно тем, что должно было её защитить.

    Списывает вызывающий: у него есть контекст, за что платит, а у предиката его нет.
    """
    if type(value) is _ХЭНДЛ:
        return _протокол().перебираемый(value)        # по пометке типа, без вызова фасада
    return isinstance(value, _перечисляемые_типы())


def ensure_iterable(serotonin, value, где, номер=None):
    """Проверить перечисляемость при конструировании. Не перечисляемо — отказ.

    `где` — имя встройки для текста ошибки, `номер` — какой по счёту аргумент (у `zip` их
    может быть много, и без номера непонятно, в каком ошибка).

    Списание фиксированное: один удар сердца за сам факт проверки. Пол в единицу: страшно не
    значение, страшно что попросили.
    """
    serotonin.stress(1)
    if is_iterable(value):
        return value
    if номер is None:
        _type_error("%s: '%s' object is not iterable"
                    % (где, type_name(value)))
    _type_error("%s: argument %d: '%s' object is not iterable"
                % (где, номер, type_name(value)))


def _snapshot_stream(serotonin, stream):
    """Materialize an unknown-length guest stream without using a host length hint."""
    serotonin.stress(1)
    result = []
    for item in stream:
        serotonin.stress_magnitude(len(result), ITERATION_BITS)
        result.append(item)
    return result


def iter_elements(serotonin, value):
    """Снимок элементов значения для перебора (for, распаковка кортежем/звёздочкой).

    По типам: список/кортеж → элементы по порядку; строка → символы (каждый — строка длины 1);
    байты → числа 0..255; словарь → ключи в порядке вставки; множество → элементы в порядке
    добавления; ленивые → материализованный поток; прочее → чистая ошибка.

    Стресс 1 + len: по единице за каждый выданный элемент/ключ/символ. За СОДЕРЖИМОЕ элементов
    тут не берём — на этом уровне их нутро не трогаем, только раздаём ссылки; в глубину платится
    отдельным перебором, когда туда зайдут.
    ОБСУЖДАЛОСЬ: для единообразия с make_list / stress_traverse можно было бы брать глубокий
    stress_traverse (консервативно, с двойным счётом по общим ссылкам); выбран платёж по уровню
    как точнее и без лазейки. Если решим иначе — стресс менять здесь."""
    if isinstance(value, str):
        serotonin.stress(1)
        serotonin.stress_magnitude(len(value), _ЭЛЕМЕНТЫ_БИТ)
        serotonin.stress(len(value))
        return list(value)
    if isinstance(value, bytes):
        serotonin.stress(1)
        serotonin.stress_magnitude(len(value), _ЭЛЕМЕНТЫ_БИТ)
        serotonin.stress(len(value))
        return list(value)                             # list(bytes) → список чисел int 0..255
    if isinstance(value, (list, tuple)):
        serotonin.stress(1)
        serotonin.stress_magnitude(len(value), _ЭЛЕМЕНТЫ_БИТ)
        serotonin.stress(len(value))
        return list(value)
    if isinstance(value, ddict.TyphonDict):
        return ddict.iter_keys(value)
    if isinstance(value, sv.TyphonSet):
        return sv.iter_items(value)
    if isinstance(value, _lazy.LazySeq):
        return _snapshot_stream(serotonin, value.stream(serotonin))     # материализуем поток (нужен снимок: распаковка, list(), sum()…)
    from . import DANGER_files as _files
    if type(value) is _ХЭНДЛ:
        # Объект пакета: снимок — весь перебор (поток платит за каждый шаг).
        serotonin.stress(1)
        return _snapshot_stream(serotonin, _протокол().перебор(serotonin, value))
    строки = _files.all_lines(serotonin, value)  # файл скрипта: строки до конца, каждая оплачена чтением
    if строки is not None:
        return строки
    _type_error("'%s' object is not iterable" % type_name(value))


def iter_stream(serotonin, value):
    """Поток элементов для перебора (for, включения). Жадные типы (строка/список/кортеж/словарь) —
    тот же снимок с тем же СУММАРНЫМ стрессом, что у iter_elements, отдаём по одному; ленивые
    (range/enumerate/zip/reversed) — настоящий поток, стресс поэлементно в момент выдачи. Поэтому
    огромная ленивая последовательность дренит серотонин В ХОДЕ обхода, а не на снимке.

    `*value` в вызове или литерале собирает элементы из этого потока. Распаковке в цели
    присваивания и материализаторам (list/tuple/dict/sum/min/max/sorted/any/all) нужен снимок."""
    serotonin.stress(1)                          # самозаряд слоя (≥1 на вход; поэлементный — в потоке)
    if isinstance(value, _lazy.LazySeq):
        return value.stream(serotonin)
    from . import DANGER_files as _files
    поток = _files.iter_lines(serotonin, value)  # `for line in f` — лениво, строка за строкой
    if поток is not None:
        return поток
    if type(value) is _ХЭНДЛ:
        return _протокол().перебор(serotonin, value)   # каждый `for` — `@typhon_iter` заново
    return iter(iter_elements(serotonin, value))
