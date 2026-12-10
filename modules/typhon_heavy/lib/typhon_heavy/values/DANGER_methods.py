# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)

"""
Белый список методов («точка»).

Обращение `value.name(...)` разрешается ТОЛЬКО так: имена с ведущим подчёркиванием забанены
ещё в ops.resolve_method (до этого файла), а здесь — закрытый список разрешённых методов по
типу значения. Чего нет в списке — чистая ошибка. Никакого доступа к настоящим питоновским
атрибутам объекта нет в принципе: мы не делаем getattr, а ищем имя в нашей таблице и вызываем
нашу реализацию.

Каждая реализация имеет вид f(serotonin, value, *args) и сама списывает стресс на опасность по
размеру работы. Аргументы — уже вычисленные значения Typhon. Это представительный набор
самых ходовых методов; полные встроенные ФУНКЦИИ (len, str, int, range и т.д.) — это слой 6.
"""


from . import DANGER_argbind as _ab
from . import DANGER_ops as ops
from . import DANGER_dictionary as ddict
from . import DANGER_set as sv
from . import DANGER_codec as codec
from ..errors import TyphonError, ErrorKind
from ..config import depth_cost

# ── Порог гейта по длине. Вопрос ставится так: не «сколько тут работы»,
# а насколько вероятно, что этот шаг — часть чего-то злого.
#
# Typhon исполняет недоверенные скрипты над небольшими данными; тяжёлые алгоритмы тут не
# живут и это заявлено в документации. Типичный крупный объём — полная колонка Excel,
# около миллиона элементов. Порог 22 бита (4.2 млн) стоит с запасом над ним: до него
# гейт молчит, за ним каждый элемент дорожает.
#
# Один порог на все длины в этом файле — сознательно: грубая прикидка с округлением в
# сторону опасности, без раздельных порогов для строки, байтов и списка.
_ДЛИНА_БИТ = 22

# _ШИРИНА_БИТ — ширина выравнивания (`center`, `ljust`, `rjust`, `zfill`).
#   Выравнивание на миллион позиций — это не форматирование, а раздувание строки из
#   ничего. Типичная ширина — десятки, редко сотни (ширина терминала, колонка отчёта).
#   Порог 17 бит (131072) с большим запасом над этим и далёк от раздувания в гигабайты.
_ШИРИНА_БИТ = 17

# _ПОВТОР_БИТ — множитель повторения (число замен, число табуляций).
#   Тот же характер: миллион замен в одной строке — это уже не обработка текста.
#   Типично единицы-сотни, редко тысячи. Порог 17 бит — с запасом над этим.
_ПОВТОР_БИТ = 17




def _type_error(message):
    raise TyphonError(ErrorKind.TYPE, message, guest_type='TypeError')


def _value_error(message):
    raise TyphonError(ErrorKind.VALUE, message, guest_type='ValueError')


def _as_sequence(serotonin, значение):
    """Аргумент-источник для join и extend: ЛЮБОЕ перечисляемое, как в Python.

    `','.join('abc')` даёт 'a,b,c', а `[1].extend(range(3))` дополняет список. Раньше брались
    только список и кортеж, хотя строка перечисляема во всём остальном (`list("ab")`,
    `for c in "ab"`, `set("ab")`) — асимметрия внутри самого языка, а не решение.

    Список и кортеж отдаются КАК ЕСТЬ, без обращения к `iter_elements`. Это не оптимизация,
    а сохранение цены: вызывающий и так платит за содержимое (`1 + суммарная длина` у join,
    обход элементов у extend), а `iter_elements` списал бы длину ВТОРОЙ раз. Для прочих
    источников перебор идёт общим механизмом (тем же, что у `for`) и оплачивается им же.
    """
    if isinstance(значение, (list, tuple)):
        return значение
    return ops.iter_elements(serotonin, значение)


def _need_args(name, args, count):
    if len(args) != count:
        _type_error("%s() takes %d argument(s) (%d given)" % (name, count, len(args)))


def _need_str(name, v):
    if not isinstance(v, str):
        _type_error("%s() argument must be str, not %s" % (name, ops.type_name(v)))
    return v


# Границы машинного слова. Питоновские методы принимают индексы и размеры как `ssize_t`
# (а `expandtabs` — как `int`), и число, не влезающее в машинное слово, роняет их
# `OverflowError` — у нас это выходило наружу внутренней ошибкой интерпретатора.
#
# Берём УЗКУЮ границу (32 бита со знаком): она покрывает и `ssize_t`, и `int`, а всё, что
# между ними, для индекса в коллекцию всё равно абсурдно — двухмиллиардный индекс в списке
# из трёх элементов не бывает осмысленным. Округляем в сторону отказа, а не в сторону
# «попробуем и посмотрим».
_МАШИННЫЙ_МИН = -(2 ** 31)
_МАШИННЫЙ_МАКС = 2 ** 31 - 1


def _need_int(name, v):
    """Целый аргумент метода: правильный тип И представимое значение.

    Проверка представимости стоит ЗДЕСЬ, в общей двери, а не в девятнадцати вызывающих:
    иначе следующий метод, забывший её, добавит ту же дыру. Найдено сканером внутренних
    ошибок: `[1,2].insert(10**20, 5)`, `'abc'.expandtabs(10**20)`, `'abc'.split(None, 10**20)`
    и ещё сорок с лишним вызовов давали `internal` вместо честного отказа.

    Само по себе большое число тут ни при чём: `[1,2].insert(10**6, 5)` работает — Python
    схлопывает индекс к длине. Ломается именно НЕПРЕДСТАВИМОСТЬ в машинном слове."""
    if isinstance(v, bool) or not isinstance(v, int):
        _type_error("%s() argument must be int, not %s" % (name, ops.type_name(v)))
    if v < _МАШИННЫЙ_МИН or v > _МАШИННЫЙ_МАКС:
        _value_error("%s(): integer is too %s to convert to a machine index"
                     % (name, "large" if v > 0 else "small"))
    return v


# ───────────────────────── методы строк ─────────────────────────
# Все строковые методы линейны по длине строки.

def _s_upper(serotonin, s, *a):
    _need_args("upper", a, 0)
    serotonin.stress(1)
    serotonin.stress_magnitude(len(s), _ДЛИНА_БИТ)
    serotonin.stress(len(s))
    return s.upper()

def _s_lower(serotonin, s, *a):
    _need_args("lower", a, 0)
    serotonin.stress(1)
    serotonin.stress_magnitude(len(s), _ДЛИНА_БИТ)
    serotonin.stress(len(s))
    return s.lower()

# Семейство strip/split: арность проверяется ЯВНО, лишний аргумент — TypeError, как в
# Python (`'abc'.lstrip('a', 'b')`). `split` учитывает maxsplit: `'a,b,c'.split(',', 1)`
# даёт ['a','b,c'].

def _sep_or_none(name, v, нужен_тип, имя_типа):
    """Разделитель: значение нужного типа ИЛИ «ничего» — как в Python.

    `'a b'.split(None)` есть точный эквивалент `split()`, и это распространённая идиома:
    разделитель часто приходит переменной, которая может быть пустой. Раньше `None`
    отвергался, хотя вызов без аргумента работал — то есть отвергалась запись, а не смысл."""
    if v is None:
        return None
    if not isinstance(v, нужен_тип):
        _type_error("%s() argument must be %s or None, not %s"
                    % (name, имя_типа, ops.type_name(v)))
    return v


def _s_strip(serotonin, s, *a):
    if len(a) > 1:
        _type_error("strip expected at most 1 argument, got %d" % len(a))
    serotonin.stress(1)
    serotonin.stress_magnitude(len(s), _ДЛИНА_БИТ)
    serotonin.stress(len(s))
    return s.strip(_sep_or_none("strip", a[0], str, "str")) if a else s.strip()

def _s_lstrip(serotonin, s, *a):
    if len(a) > 1:
        _type_error("lstrip expected at most 1 argument, got %d" % len(a))
    serotonin.stress(1)
    serotonin.stress_magnitude(len(s), _ДЛИНА_БИТ)
    serotonin.stress(len(s))
    return s.lstrip(_sep_or_none("lstrip", a[0], str, "str")) if a else s.lstrip()

def _s_rstrip(serotonin, s, *a):
    if len(a) > 1:
        _type_error("rstrip expected at most 1 argument, got %d" % len(a))
    serotonin.stress(1)
    serotonin.stress_magnitude(len(s), _ДЛИНА_БИТ)
    serotonin.stress(len(s))
    return s.rstrip(_sep_or_none("rstrip", a[0], str, "str")) if a else s.rstrip()

def _s_split(serotonin, s, *a):
    if len(a) > 2:
        _type_error("split() takes at most 2 arguments (%d given)" % len(a))
    serotonin.stress(1)
    serotonin.stress_magnitude(len(s), _ДЛИНА_БИТ)
    serotonin.stress(len(s))
    if not a:
        return s.split()
    sep = _sep_or_none("split", a[0], str, "str")
    if sep == "":
        _value_error("empty separator")
    if len(a) == 2:                         # maxsplit — как у rsplit и bytes.split
        return s.split(sep, _need_int("split", a[1]))
    return s.split(sep)

def _s_join(serotonin, s, *a):
    _need_args("join", a, 1)
    seq = _as_sequence(serotonin, a[0])       # любое перечисляемое
    # Боимся НА КАЖДОЙ КАПЛЕ, а не после. Раньше `total` копился в цикле и
    # списывался один раз в конце — то есть между каплями не было ни одной проверки, и
    # длинная последовательность успевала целиком собрать свою величину до первого страха.
    serotonin.stress(1)                                  # пол: плата за сам шаг
    for item in seq:
        if not isinstance(item, str):
            _type_error("sequence item: expected str instance, %s found" % ops.type_name(item))
        serotonin.stress_magnitude(len(item), _ДЛИНА_БИТ)
        serotonin.stress(len(item))                      # длина куска
        serotonin.stress(len(s))                        # и разделителя между кусками
    return s.join(seq)

def _s_replace(serotonin, s, *a):
    if len(a) not in (2, 3):
        _type_error("replace() takes 2 or 3 arguments")
    old = _need_str("replace", a[0]); new = _need_str("replace", a[1])
    # результат не длиннее, чем s с заменой каждого вхождения на new — оценим сверху
    # Замена: результат может вырасти в len(new) раз. Гейт на ОБА множителя ДО умножения.
    serotonin.stress(1)                                  # пол: плата за сам шаг
    serotonin.stress_magnitude(len(s), _ДЛИНА_БИТ)
    serotonin.stress_magnitude(len(new), _ДЛИНА_БИТ)
    serotonin.stress(len(s))                            # «списать ширину»
    # безопасно: оба множителя (len(s) и len(new)) ограничены гейтами выше и оплачены по отдельности
    serotonin.stress(len(new) * (len(s) + 1))           # доплата до размера результата
    if len(a) == 3:
        return s.replace(old, new, _need_int("replace", a[2]))
    return s.replace(old, new)

def _affix_arg(serotonin, name, значение, нужен_тип, имя_типа):
    """Аргумент startswith/endswith: одно значение ИЛИ кортеж вариантов (как в Python).

    Кортеж не принимался вовсе, хотя это обычная форма записи `s.startswith(('a', 'b'))`.
    Каждый вариант оплачивается отдельно — перебор кортежа есть работа, и она не бесплатна."""
    if isinstance(значение, tuple):
        варианты = []
        for вариант in значение:
            if not isinstance(вариант, нужен_тип):
                _type_error("tuple for %s must only contain %s, not %s"
                            % (name, имя_типа, ops.type_name(вариант)))
            serotonin.stress(1)
            serotonin.stress_magnitude(len(вариант), _ДЛИНА_БИТ)
            serotonin.stress(len(вариант))
            варианты.append(вариант)
        return tuple(варианты)
    if not isinstance(значение, нужен_тип):
        _type_error("%s first arg must be %s or a tuple of %s, not %s"
                    % (name, имя_типа, имя_типа, ops.type_name(значение)))
    serotonin.stress(1)
    serotonin.stress_magnitude(len(значение), _ДЛИНА_БИТ)
    serotonin.stress(len(значение))
    return значение


def _s_startswith(serotonin, s, *a):
    if not (1 <= len(a) <= 3):
        _type_error("startswith() takes from 1 to 3 arguments (%d given)" % len(a))
    приставка = _affix_arg(serotonin, "startswith", a[0], str, "str")
    return s.startswith(приставка, *_bounds(serotonin, "startswith", a[1:]))

def _s_endswith(serotonin, s, *a):
    if not (1 <= len(a) <= 3):
        _type_error("endswith() takes from 1 to 3 arguments (%d given)" % len(a))
    окончание = _affix_arg(serotonin, "endswith", a[0], str, "str")
    return s.endswith(окончание, *_bounds(serotonin, "endswith", a[1:]))

def _s_find(serotonin, s, *a):
    sub, границы = _find_family(serotonin, "find", a)
    serotonin.stress(1)
    serotonin.stress_magnitude(len(s), _ДЛИНА_БИТ)
    serotonin.stress(len(s))
    return s.find(sub, *границы)

def _s_count(serotonin, s, *a):
    sub, границы = _find_family(serotonin, "count", a)
    serotonin.stress(1)
    serotonin.stress_magnitude(len(s), _ДЛИНА_БИТ)
    serotonin.stress(len(s))
    return s.count(sub, *границы)

def _s_isdigit(serotonin, s, *a):
    _need_args("isdigit", a, 0)
    serotonin.stress(1)
    serotonin.stress_magnitude(len(s), _ДЛИНА_БИТ)
    serotonin.stress(len(s))
    return s.isdigit()

def _s_isalpha(serotonin, s, *a):
    _need_args("isalpha", a, 0)
    serotonin.stress(1)
    serotonin.stress_magnitude(len(s), _ДЛИНА_БИТ)
    serotonin.stress(len(s))
    return s.isalpha()

def _s_isspace(serotonin, s, *a):
    _need_args("isspace", a, 0)
    serotonin.stress(1)
    serotonin.stress_magnitude(len(s), _ДЛИНА_БИТ)
    serotonin.stress(len(s))
    return s.isspace()


def _s_encode(serotonin, s, *a):
    """str.encode(кодировка[, ошибки]) → bytes. По умолчанию utf-8/strict. Через общий кодек:
    предоплата по верхней оценке ДО кодирования живёт там."""
    if len(a) > 2:
        _type_error("encode() takes at most 2 arguments")
    encoding = a[0] if len(a) >= 1 else "utf-8"
    errors = a[1] if len(a) >= 2 else "strict"
    return codec.encode(serotonin, s, encoding, errors)


# ───────────────────────── методы списков ─────────────────────────

def _l_append(serotonin, lst, *a):
    serotonin.stress(1)                       # самозаряд слоя
    _need_args("append", a, 1)
    ops.stress_traverse(serotonin, a[0], 0)   # стресс за вставляемое значение
    lst.append(a[0]); return None

def _сдвиг_хвоста(serotonin, lst, i):
    """Сдвиг хвоста списка с позиции `i` (уже приведённой к `[0, len]`): каждый сдвигаемый
    элемент — единица, ДО сдвига.

    ⚠ 0.10.0. До этого `pop(i)`, `insert(i, x)` и `remove(x)` сдвигали хвост бесплатно:
    `while a: a.pop(0)` на 300 тысячах — 14 с работы за 14 млн серотонина (линейно при
    квадратичной работе), на 3 млн — двадцать минут, и упиралось это в таймаут, а не в
    серотонин. Словарь и множество так уже платили; список был исключением. Цена та же, что
    у `del a[i]` (`DANGER_ops.del_item`). Честная очередь на 100 тысяч через `pop(0)` теперь
    выгорает — это объявлено в описании языка вместе с рецептом (идти по списку индексом).
    Хвост — длина диапазона, без арифметики в нашем коде: она ограничена длиной списка."""
    serotonin.stress_magnitude(len(lst), _ДЛИНА_БИТ)              # гейт по величине
    serotonin.stress(len(range(i, len(lst))))                    # сдвигаемые элементы

def _l_pop(serotonin, lst, *a):
    if len(a) > 1:
        _type_error("pop expected at most 1 argument")
    serotonin.stress(1)
    if not lst:
        raise TyphonError(ErrorKind.INDEX, "pop from empty list", guest_type='IndexError')
    if a:
        i = _need_int("pop", a[0])
        if i < 0:
            i += len(lst)
        if i < 0 or i >= len(lst):
            raise TyphonError(ErrorKind.INDEX, "index out of range", guest_type='IndexError')
        _сдвиг_хвоста(serotonin, lst, i)          # вынутый и хвост за ним — как у `del a[i]`
        return lst.pop(i)
    return lst.pop()                              # с конца: сдвигать нечего

def _l_insert(serotonin, lst, *a):
    _need_args("insert", a, 2)
    serotonin.stress(1)                           # пол: тебя попросили
    i = _need_int("insert", a[0])
    # Позиция — как у Python: отрицательная от конца, за пределами — к краю.
    if i < 0:
        i = max(0, i + len(lst))
    i = min(i, len(lst))
    ops.stress_traverse(serotonin, a[1], 0)
    _сдвиг_хвоста(serotonin, lst, i)
    lst.insert(i, a[1]); return None

def _l_extend(serotonin, lst, *a):
    serotonin.stress(1)                       # самозаряд слоя
    _need_args("extend", a, 1)
    other = _as_sequence(serotonin, a[0])     # любое перечисляемое
    for el in other:
        ops.stress_traverse(serotonin, el, 0)
    lst.extend(other); return None

def _seq_index_range(serotonin, name, a, длина):
    """Разобрать `искомое[, начало[, конец]]` и привести границы к срезу.

    Начало и конец принимает и `str.index`, а список с кортежем их не принимали — асимметрия
    внутри самого языка, а не решение. Отрицательные границы считаются от конца, как в Python."""
    serotonin.stress(1)
    if not (1 <= len(a) <= 3):
        _type_error("%s() takes from 1 to 3 arguments (%d given)" % (name, len(a)))
    начало = _need_int(name, a[1]) if len(a) >= 2 else 0
    конец = _need_int(name, a[2]) if len(a) >= 3 else длина
    if начало < 0:
        начало = max(0, длина + начало)
    if конец < 0:
        конец = max(0, длина + конец)
    return a[0], min(начало, длина), min(конец, длина)


def _l_index(serotonin, lst, *a):
    искомое, начало, конец = _seq_index_range(serotonin, "index", a, len(lst))
    for i in range(начало, конец):
        if ops._deep_equal(serotonin, искомое, lst[i], 0):
            return i
    _value_error("x not in list")

def _l_count(serotonin, lst, *a):
    _need_args("count", a, 1)
    serotonin.stress(1)
    n = 0
    for el in lst:
        if ops._deep_equal(serotonin, a[0], el, 0):
            n += 1
    return n

def _l_remove(serotonin, lst, *a):
    _need_args("remove", a, 1)
    serotonin.stress(1)
    for i, el in enumerate(lst):
        if ops._deep_equal(serotonin, a[0], el, 0):
            _сдвиг_хвоста(serotonin, lst, i)      # найденный и хвост за ним
            lst.pop(i); return None
    _value_error("x not in list")

def _l_reverse(serotonin, lst, *a):
    _need_args("reverse", a, 0)
    serotonin.stress(1)
    serotonin.stress_magnitude(len(lst), _ДЛИНА_БИТ)
    serotonin.stress(len(lst))
    lst.reverse()
    return None

def _l_clear(serotonin, lst, *a):
    _need_args("clear", a, 0); serotonin.stress(1); lst.clear(); return None

def _l_copy(serotonin, lst, *a):
    _need_args("copy", a, 0); ops.stress_traverse(serotonin, lst, 0); return list(lst)

def _l_sort(serotonin, lst, reverse=False, *, registry=None):
    serotonin.stress(1)
    serotonin.stress_magnitude(len(lst), _ДЛИНА_БИТ)
    serotonin.stress(len(lst))
    descending = ops.truthiness(serotonin, reverse, registry)
    lst[:] = _merge_sort(serotonin, lst, reverse=descending)
    return None


# Короткие серии доращиваются до этой длины двоичными вставками, как у Timsort: слияния
# выходят сбалансированными, и сравнений почти столько же, сколько у него. Число постоянное,
# а не вычисляемое от n, — цена не должна зависеть ни от чего, кроме самих данных.
_MINRUN = 32


def _merge_sort(serotonin, items, *, reverse=False):
    """Устойчивая сортировка естественным слиянием; вернуть новый список.

    Своя, а не питоновский Timsort: число сравнений у Timsort меняется от версии Python к
    версии (в 3.13 оно другое, чем в 3.11/3.12), и вместе с ним менялся расход. Здесь число
    сравнений задаёт только сам алгоритм, поэтому тот же список стоит одинаково везде.

    Сначала список режется на готовые серии: неубывающие и строго убывающие (их
    разворачиваем — строгость сохраняет порядок равных), как у Timsort. Потом серии
    сливаются попарно, проход за проходом. Серия короче `_MINRUN` доращивается двоичными
    вставками. Упорядоченный и обратно упорядоченный вход стоят
    n−1 сравнение и ни одного прохода; в худшем случае сравнений не больше n·⌈log₂n⌉.

    Плата — до работы: каждое сравнение оплачивает `ops._compare` до сравнения; каждый проход
    платит за сборку нового списка из n элементов до неё (как копия списка); каждая серия,
    вставка и каждое слияние — единицу за оборот. Уже упорядоченные соседние серии склеиваются после одного сравнения.

    Порядок равных сохраняется: правый элемент берётся вперёд левого, только если он строго
    меньше. Первое сравнение — второго элемента с первым, как у Timsort, поэтому на списке
    несравнимых значений ошибка называет ту же пару типов. При ошибке исходный список не
    тронут: результат собирается в новом списке."""
    n = len(items)
    serotonin.stress(1)
    serotonin.stress_magnitude(n, _ДЛИНА_БИТ)
    serotonin.stress(n)
    src = list(items)
    if reverse:
        serotonin.stress(n)
        src.reverse()
    runs = []                                        # границы серий: [начало, конец)
    i = 0
    while i < n:
        serotonin.stress(1)                          # оборот серии
        j = i + 1
        if j < n and ops._compare(serotonin, src[j], src[j - 1], 0) < 0:
            j += 1
            while j < n and ops._compare(serotonin, src[j], src[j - 1], 0) < 0:
                j += 1
            serotonin.stress(j - i)
            left, right = i, j - 1
            while left < right:
                src[left], src[right] = src[right], src[left]
                left += 1
                right -= 1
        else:
            if j < n:
                j += 1
            while j < n and ops._compare(serotonin, src[j], src[j - 1], 0) >= 0:
                j += 1
        предел = min(i + _MINRUN, n)
        while j < предел:                            # короткую серию дорастить вставками
            serotonin.stress(1)                      # оборот вставки
            x = src[j]
            lo, hi = i, j
            while lo < hi:                           # двоичный поиск места, устойчиво
                m = (lo + hi) // 2
                if ops._compare(serotonin, x, src[m], 0) < 0:
                    hi = m
                else:
                    lo = m + 1
            # Move only the insertion span, even near the start of a large list.
            serotonin.stress(j - lo)
            src[lo + 1:j + 1] = src[lo:j]
            src[lo] = x
            j += 1
        runs.append((i, j))
        i = j
    while len(runs) > 1:
        serotonin.stress(1)                          # оборот прохода
        serotonin.stress(n)                          # перекладка всех n элементов за проход
        dst = []
        merged = []
        for k in range(0, len(runs), 2):
            serotonin.stress(1)                      # оборот слияния
            lo, mid = runs[k]
            if k + 1 == len(runs):                   # серия без пары
                merged.append((len(dst), len(dst) + mid - lo))
                dst.extend(src[lo:mid])
                continue
            hi = runs[k + 1][1]
            начало = len(dst)
            if ops._compare(serotonin, src[mid], src[mid - 1], 0) >= 0:
                dst.extend(src[lo:hi])               # серии уже по порядку
            else:
                a, b = lo, mid
                while a < mid and b < hi:
                    if ops._compare(serotonin, src[b], src[a], 0) < 0:
                        dst.append(src[b])
                        b += 1
                    else:
                        dst.append(src[a])
                        a += 1
                dst.extend(src[a:mid])
                dst.extend(src[b:hi])
            merged.append((начало, len(dst)))
        src = dst
        runs = merged
    if reverse:
        serotonin.stress(n)
        src.reverse()
    return src


# ───────────────────────── методы кортежей ─────────────────────────

def _t_count(serotonin, tup, *a):
    _need_args("count", a, 1)
    serotonin.stress(1)
    n = 0
    for el in tup:
        if ops._deep_equal(serotonin, a[0], el, 0):
            n += 1
    return n

def _t_index(serotonin, tup, *a):
    искомое, начало, конец = _seq_index_range(serotonin, "index", a, len(tup))
    for i in range(начало, конец):
        if ops._deep_equal(serotonin, искомое, tup[i], 0):
            return i
    _value_error("tuple.index(x): x not in tuple")


# ───────────────────────── методы словарей ─────────────────────────

def _d_keys(serotonin, d, *a):
    _need_args("keys", a, 0); ops.stress_traverse(serotonin, d, 0); return ddict.iter_keys(d)

def _d_values(serotonin, d, *a):
    _need_args("values", a, 0); ops.stress_traverse(serotonin, d, 0); return ddict.iter_values(d)

def _d_items(serotonin, d, *a):
    serotonin.stress(1)                       # самозаряд слоя
    _need_args("items", a, 0)
    ops.stress_traverse(serotonin, d, 0)
    return [(k, v) for k, v in ddict.iter_pairs(d)]

def _d_get(serotonin, d, *a):
    if len(a) not in (1, 2):
        _type_error("get() takes 1 or 2 arguments")
    ops.check_dict_key(serotonin, a[0])
    found, value = ddict.lookup(d, a[0])
    if found:
        return value
    return a[1] if len(a) == 2 else None

def _d_pop(serotonin, d, *a):
    if len(a) not in (1, 2):
        _type_error("pop() takes 1 or 2 arguments")
    ops.check_dict_key(serotonin, a[0])
    found, value = ddict.pop(d, a[0])
    if found:
        return value
    if len(a) == 2:
        return a[1]
    raise TyphonError(ErrorKind.KEY, "key not found", guest_type='KeyError')

def _d_update(serotonin, d, *a):
    serotonin.stress(1)                       # самозаряд слоя
    if not a:
        return None                           # без аргументов — пустое обновление, как в Python
    _need_args("update", a, 1)
    ops.update_dict(serotonin, d, a[0])
    return None

def _d_clear(serotonin, d, *a):
    _need_args("clear", a, 0); serotonin.stress(1); ddict.clear(d); return None

def _d_copy(serotonin, d, *a):
    _need_args("copy", a, 0); ops.stress_traverse(serotonin, d, 0); return ddict.shallow_copy(d)

def _d_setdefault(serotonin, d, *a):
    if len(a) not in (1, 2):
        _type_error("setdefault() takes 1 or 2 arguments")
    ops.check_dict_key(serotonin, a[0])
    default = a[1] if len(a) == 2 else None
    found, value = ddict.lookup(d, a[0])
    if found:
        return value
    ops.stress_traverse(serotonin, default, 1)
    ddict.__safe__set__(d, a[0], default)
    return default


# ───────────────────────── реестр ─────────────────────────

# ── Остальные строковые методы как в Python. Все линейны по длине строки,
#    заряд ∝ длине/результату (пол 1). Выравнивание/zfill заряжают ∝ ШИРИНЕ — гигантская ширина выгорает.
#    format/format_map (машинка f-строк) и translate (таблица-словарь) — ниже отдельным куском.

def _bounds(serotonin, name, a):
    """Границы `start`/`end` из хвоста аргументов: `(...)[, start[, end]]`.

    Границы принимает ВСЁ семейство поиска — `find`, `index`, `rfind`, `rindex`, `count`,
    `startswith`, `endswith`, — и у строк, и у байтов. Раньше их принимали только три метода
    из четырнадцати (`str.index`, `str.rfind`, `str.rindex`), отчего у соседних методов
    одного семейства были разные сигнатуры. Замысла в этом не было — асимметрия внутри
    самого языка."""
    serotonin.stress(1)                       # самозаряд слоя
    return tuple(_need_int(name, x) for x in a)


def _find_family(serotonin, name, a):
    """Аргументы семейства find/index: sub[, start[, end]]. start/end — целые."""
    serotonin.stress(1)                       # самозаряд слоя
    if not (1 <= len(a) <= 3):
        _type_error("%s() takes from 1 to 3 arguments" % name)
    sub = _need_str(name, a[0])
    extra = tuple(_need_int(name, x) for x in a[1:])
    return sub, extra


def _s_index(serotonin, s, *a):
    sub, extra = _find_family(serotonin, "index", a)
    serotonin.stress(1)
    serotonin.stress_magnitude(len(s), _ДЛИНА_БИТ)
    serotonin.stress(len(s))
    try:
        return s.index(sub, *extra)
    except ValueError:
        _value_error("substring not found")


def _s_rfind(serotonin, s, *a):
    sub, extra = _find_family(serotonin, "rfind", a)
    serotonin.stress(1)
    serotonin.stress_magnitude(len(s), _ДЛИНА_БИТ)
    serotonin.stress(len(s))
    return s.rfind(sub, *extra)


def _s_rindex(serotonin, s, *a):
    sub, extra = _find_family(serotonin, "rindex", a)
    serotonin.stress(1)
    serotonin.stress_magnitude(len(s), _ДЛИНА_БИТ)
    serotonin.stress(len(s))
    try:
        return s.rindex(sub, *extra)
    except ValueError:
        _value_error("substring not found")


def _s_rsplit(serotonin, s, *a):
    if len(a) > 2:
        _type_error("rsplit() takes at most 2 arguments")
    serotonin.stress(1)
    serotonin.stress_magnitude(len(s), _ДЛИНА_БИТ)
    serotonin.stress(len(s))
    if not a:
        return s.rsplit()
    sep = _sep_or_none("rsplit", a[0], str, "str")
    if sep == "":
        _value_error("empty separator")
    if len(a) == 2:
        return s.rsplit(sep, _need_int("rsplit", a[1]))
    return s.rsplit(sep)


def _s_splitlines(serotonin, s, *a):
    if len(a) > 1:
        _type_error("splitlines() takes at most 1 argument")
    serotonin.stress(1)
    serotonin.stress_magnitude(len(s), _ДЛИНА_БИТ)
    serotonin.stress(len(s))
    if a:
        if not isinstance(a[0], int):                 # bool — подкласс int — тоже флаг
            _type_error("splitlines() argument must be int or bool")
        return s.splitlines(bool(a[0]))
    return s.splitlines()


def _s_partition(serotonin, s, *a):
    _need_args("partition", a, 1)
    sep = _need_str("partition", a[0])
    if sep == "":
        _value_error("empty separator")
    serotonin.stress(1)
    serotonin.stress_magnitude(len(s), _ДЛИНА_БИТ)
    serotonin.stress(len(s))
    return s.partition(sep)                            # 3-кортеж


def _s_rpartition(serotonin, s, *a):
    _need_args("rpartition", a, 1)
    sep = _need_str("rpartition", a[0])
    if sep == "":
        _value_error("empty separator")
    serotonin.stress(1)
    serotonin.stress_magnitude(len(s), _ДЛИНА_БИТ)
    serotonin.stress(len(s))
    return s.rpartition(sep)


def _s_isalnum(serotonin, s, *a):
    _need_args("isalnum", a, 0)
    serotonin.stress(1)
    serotonin.stress_magnitude(len(s), _ДЛИНА_БИТ)
    serotonin.stress(len(s))
    return s.isalnum()


def _s_isnumeric(serotonin, s, *a):
    _need_args("isnumeric", a, 0)
    serotonin.stress(1)
    serotonin.stress_magnitude(len(s), _ДЛИНА_БИТ)
    serotonin.stress(len(s))
    return s.isnumeric()


def _s_isdecimal(serotonin, s, *a):
    _need_args("isdecimal", a, 0)
    serotonin.stress(1)
    serotonin.stress_magnitude(len(s), _ДЛИНА_БИТ)
    serotonin.stress(len(s))
    return s.isdecimal()


def _s_islower(serotonin, s, *a):
    _need_args("islower", a, 0)
    serotonin.stress(1)
    serotonin.stress_magnitude(len(s), _ДЛИНА_БИТ)
    serotonin.stress(len(s))
    return s.islower()


def _s_isupper(serotonin, s, *a):
    _need_args("isupper", a, 0)
    serotonin.stress(1)
    serotonin.stress_magnitude(len(s), _ДЛИНА_БИТ)
    serotonin.stress(len(s))
    return s.isupper()


def _s_istitle(serotonin, s, *a):
    _need_args("istitle", a, 0)
    serotonin.stress(1)
    serotonin.stress_magnitude(len(s), _ДЛИНА_БИТ)
    serotonin.stress(len(s))
    return s.istitle()


def _s_isascii(serotonin, s, *a):
    _need_args("isascii", a, 0)
    serotonin.stress(1)
    serotonin.stress_magnitude(len(s), _ДЛИНА_БИТ)
    serotonin.stress(len(s))
    return s.isascii()


def _s_isidentifier(serotonin, s, *a):
    _need_args("isidentifier", a, 0)
    serotonin.stress(1)
    serotonin.stress_magnitude(len(s), _ДЛИНА_БИТ)
    serotonin.stress(len(s))
    return s.isidentifier()


def _s_isprintable(serotonin, s, *a):
    _need_args("isprintable", a, 0)
    serotonin.stress(1)
    serotonin.stress_magnitude(len(s), _ДЛИНА_БИТ)
    serotonin.stress(len(s))
    return s.isprintable()


def _s_title(serotonin, s, *a):
    _need_args("title", a, 0)
    serotonin.stress(1)
    serotonin.stress_magnitude(len(s), _ДЛИНА_БИТ)
    serotonin.stress(len(s))
    return s.title()


def _s_capitalize(serotonin, s, *a):
    _need_args("capitalize", a, 0)
    serotonin.stress(1)
    serotonin.stress_magnitude(len(s), _ДЛИНА_БИТ)
    serotonin.stress(len(s))
    return s.capitalize()


def _s_swapcase(serotonin, s, *a):
    _need_args("swapcase", a, 0)
    serotonin.stress(1)
    serotonin.stress_magnitude(len(s), _ДЛИНА_БИТ)
    serotonin.stress(len(s))
    return s.swapcase()


def _s_casefold(serotonin, s, *a):
    _need_args("casefold", a, 0)
    serotonin.stress(1)
    serotonin.stress_magnitude(len(s), _ДЛИНА_БИТ)
    serotonin.stress(len(s))
    return s.casefold()


def _s_zfill(serotonin, s, *a):
    _need_args("zfill", a, 1)
    w = _need_int("zfill", a[0])
    serotonin.stress(1)
    serotonin.stress_magnitude(w, _ШИРИНА_БИТ)           # ширина приходит ОТ СКРИПТА
    serotonin.stress_magnitude(len(s), _ДЛИНА_БИТ)
    serotonin.stress(max(w, len(s)))                    # длина результата              # результат — max(ширина, длина): гигантская ширина выгорает
    return s.zfill(w)


def _pad_args(name, a):
    if not (1 <= len(a) <= 2):
        _type_error("%s() takes 1 or 2 arguments" % name)
    w = _need_int(name, a[0])
    fill = " "
    if len(a) == 2:
        fill = _need_str(name, a[1])
        if len(fill) != 1:
            _type_error("%s(): the fill character must be exactly one character long" % name)
    return w, fill


def _s_ljust(serotonin, s, *a):
    w, fill = _pad_args("ljust", a); serotonin.stress(1)
    serotonin.stress_magnitude(w, _ШИРИНА_БИТ)           # ширина приходит ОТ СКРИПТА
    serotonin.stress_magnitude(len(s), _ДЛИНА_БИТ)
    serotonin.stress(max(w, len(s)))  # длина результата
    return s.ljust(w, fill)


def _s_rjust(serotonin, s, *a):
    w, fill = _pad_args("rjust", a); serotonin.stress(1)
    serotonin.stress_magnitude(w, _ШИРИНА_БИТ)           # ширина приходит ОТ СКРИПТА
    serotonin.stress_magnitude(len(s), _ДЛИНА_БИТ)
    serotonin.stress(max(w, len(s)))  # длина результата
    return s.rjust(w, fill)


def _s_center(serotonin, s, *a):
    w, fill = _pad_args("center", a); serotonin.stress(1)
    serotonin.stress_magnitude(w, _ШИРИНА_БИТ)           # ширина приходит ОТ СКРИПТА
    serotonin.stress_magnitude(len(s), _ДЛИНА_БИТ)
    serotonin.stress(max(w, len(s)))  # длина результата
    return s.center(w, fill)


def _s_removeprefix(serotonin, s, *a):
    _need_args("removeprefix", a, 1); p = _need_str("removeprefix", a[0])
    serotonin.stress(1)
    serotonin.stress_magnitude(len(s), _ДЛИНА_БИТ)
    serotonin.stress(len(s))
    return s.removeprefix(p)


def _s_removesuffix(serotonin, s, *a):
    _need_args("removesuffix", a, 1); suf = _need_str("removesuffix", a[0])
    serotonin.stress(1)
    serotonin.stress_magnitude(len(s), _ДЛИНА_БИТ)
    serotonin.stress(len(s))
    return s.removesuffix(suf)


def _s_expandtabs(serotonin, s, *a):
    if len(a) > 1:
        _type_error("expandtabs() takes at most 1 argument")
    tabsize = _need_int("expandtabs", a[0]) if a else 8
    ntabs = s.count("\t")
    serotonin.stress(1)                                  # пол: плата за сам шаг
    serotonin.stress_magnitude(len(s), _ДЛИНА_БИТ)
    serotonin.stress_magnitude(ntabs, _ПОВТОР_БИТ)
    serotonin.stress_magnitude(tabsize, _ШИРИНА_БИТ)     # размер табуляции ОТ СКРИПТА
    serotonin.stress(len(s))                            # исходная длина
    serotonin.stress(ntabs)                              # «списать ширину»
    # безопасно: оба множителя (ntabs и tabsize) ограничены гейтами выше и оплачены по отдельности
    serotonin.stress(ntabs * max(tabsize, 0))            # доплата за раскрытие табуляций   # каждый таб → до tabsize пробелов
    return s.expandtabs(tabsize)


def _s_translate(serotonin, s, *a):
    _need_args("translate", a, 1)
    table = a[0]
    if not isinstance(table, ddict.TyphonDict):
        _type_error("translate() argument must be a dict")
    pairs = ddict.iter_pairs(table)                       # ∝ размеру таблицы
    max_repl = 1                                          # каждый символ раздувается максимум до max_repl
    for _k, v in pairs:
        if isinstance(v, str) and len(v) > max_repl:
            max_repl = len(v)
    serotonin.stress(1)                                  # пол: плата за сам шаг
    serotonin.stress_magnitude(len(s), _ДЛИНА_БИТ)
    serotonin.stress_magnitude(max_repl, _ПОВТОР_БИТ)    # длина самой длинной замены
    serotonin.stress(len(s))                             # «списать ширину»
    # безопасно: оба множителя (len(s) и max_repl) ограничены гейтами выше и оплачены по отдельности
    serotonin.stress(len(s) * max_repl)                  # доплата до размера результата
    serotonin.stress(len(pairs))                         # таблица замен  # огромная замена выгорает до построения строки
    pydict = {}
    for k, v in pairs:
        pydict[k] = v
    try:
        return s.translate(pydict)
    except (TypeError, ValueError):
        _type_error("character mapping must return integer, None or str")


_FORMAT_MAX_DEPTH = 128       # страховочный потолок от стены стека Python (1000). Серотонин (depth_cost)
                              # выгорает на ~104–113 уровне ЗАДОЛГО до него — потолок чисто нижний слой
                              # защиты, если кто-то в будущем ослабит depth_cost. В норме недостижим.


def _match_brace(serotonin, s, start):
    """Индекс закрывающей '}', парной к '{' в позиции start (по глубине; вложенные {} учитываются).
    Внутри поля экранирований {{/}} нет — каждая скобка структурная."""
    serotonin.stress(1)                       # самозаряд слоя (∝-скан оплачен 1+len шаблона выше)
    depth = 0
    for k in range(start, len(s)):
        ch = s[k]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return k
    return -1


def _split_field(serotonin, field):
    """Поле -> (имя_с_путём, преобразование, указатель). Первый '!' или ':' ВНЕ скобок [...] отделяет
    имя; затем !s/!r/!a; затем :указатель (может содержать вложенные {...})."""
    serotonin.stress(1)          # самозаряд ∝ длине поля
    serotonin.stress_magnitude(len(field), _ДЛИНА_БИТ)
    serotonin.stress(len(field))
    bdepth = 0
    cut = len(field)
    cutch = None
    for k in range(len(field)):
        ch = field[k]
        if ch == "[":
            bdepth += 1
        elif ch == "]":
            if bdepth > 0:
                bdepth -= 1
        elif bdepth == 0 and (ch == "!" or ch == ":"):
            cut = k; cutch = ch; break
    name_path = field[:cut]
    conv = None
    spec = ""
    if cutch == ":":
        spec = field[cut + 1:]
    elif cutch == "!":
        rest = field[cut + 1:]
        if not rest:
            _value_error("end of string while looking for conversion specifier")
        conv = rest[0]
        if conv not in ("s", "r", "a"):
            _type_error("Unknown conversion specifier %r" % conv)
        tail = rest[1:]
        if tail:
            if tail[0] != ":":
                _value_error("expected ':' after conversion specifier !%s" % conv)
            spec = tail[1:]
    return name_path, conv, spec


def _resolve_base(serotonin, base, args, kwargs, numbering, auto):
    """Базовый аргумент поля: '' → авто-нумерация, цифры → позиционно, иначе → именованный ключ."""
    if base == "":
        if numbering[0] == "manual":
            _value_error("cannot switch from automatic field numbering to manual field specification")
        numbering[0] = "auto"
        idx = auto[0]; auto[0] += 1
        if idx >= len(args):
            raise TyphonError(ErrorKind.INDEX, "Replacement index out of range for positional args tuple", None, guest_type='IndexError')
        return args[idx]
    if base.isdigit():
        if numbering[0] == "auto":
            _value_error("cannot switch from automatic field numbering to manual field specification")
        numbering[0] = "manual"
        idx = int(base)
        if idx >= len(args):
            raise TyphonError(ErrorKind.INDEX, "Replacement index %d out of range for positional args tuple" % idx, None, guest_type='IndexError')
        return args[idx]
    if base not in kwargs:
        raise TyphonError(ErrorKind.KEY, "missing named field %r" % base, None, guest_type='KeyError')
    return kwargs[base]


def _resolve_field(serotonin, name_path, args, kwargs, numbering, auto):
    """Базовый аргумент + путь: .атрибут (через member-read, баннит служебные _-имена → дандер-дыры нет)
    и [ключ] (через индексацию движка). Каждый шаг — операция, списывает."""
    n = len(name_path)
    k = 0
    while k < n and name_path[k] != "." and name_path[k] != "[":
        k += 1
    value = _resolve_base(serotonin, name_path[:k], args, kwargs, numbering, auto)
    while k < n:
        serotonin.stress(1)                                # шаг по пути — операция, списывает сама
        if name_path[k] == ".":
            k += 1
            start = k
            while k < n and name_path[k] != "." and name_path[k] != "[":
                k += 1
            attr = name_path[start:k]
            if attr == "":
                _value_error("Empty attribute in format string")
            getter = ops.resolve_member_read(serotonin, value, attr)   # белый список, без дандеров
            value = getter(serotonin)
        elif name_path[k] == "[":
            end = name_path.find("]", k + 1)
            if end < 0:
                _value_error("Missing ']' in format string")
            raw = name_path[k + 1:end]
            key = int(raw) if raw.isdigit() else raw       # как в Python: только цифры → индекс, иначе ключ
            value = ops.get_item(serotonin, value, key)
            k = end + 1
        else:
            _value_error("Only '.' or '[' may follow ']' in format field specifier")
    return value


def _format_one_field(serotonin, render, field, args, kwargs, numbering, auto, depth):
    """Одно поле {имя_путь!conv:spec}: резолв значения (+путь), сборка вложенного указателя тем же
    движком, затем общий финишёр render.render_field (как у f-строк)."""
    serotonin.stress(1)                                    # поле — операция, списывает до резолва/сборки
    name_path, conv, spec = _split_field(serotonin, field)
    value = _resolve_field(serotonin, name_path, args, kwargs, numbering, auto)
    if "{" in spec:                                        # вложенный указатель {:{w}} — собрать рекурсивно
        spec = _format_template(serotonin, spec, args, kwargs, depth + 1, numbering, auto)
    return render.render_field(serotonin, value, conv, spec)


def _format_template(serotonin, template, args, kwargs, depth, numbering, auto):
    """Движок str.format/format_map. Поддержано как в Python: {} / {N} / {имя}, пути полей {0.x}/{a[k]},
    !s/!r/!a, указатель формата, ВЛОЖЕННЫЕ указатели {:{w}} любой глубины, {{ }}. Глубину вложенности
    ограничивает не искусственный лимит, а экспоненциальный depth_cost (выгорает ~до 113-го уровня,
    ниже стены стека) + страховочный _FORMAT_MAX_DEPTH. Авто-нумерация (numbering/auto) общая по всей
    вложенности — поэтому передаётся в рекурсию."""
    serotonin.stress(depth_cost(depth))                    # экспоненциальный заряд за глубину — ДО любой работы
    if depth > _FORMAT_MAX_DEPTH:
        raise TyphonError(ErrorKind.VALUE, "Max string recursion exceeded")
    serotonin.stress(1)                    # разбор + литеральные куски (≤ длины)
    serotonin.stress_magnitude(len(template), _ДЛИНА_БИТ)
    serotonin.stress(len(template))
    from . import DANGER_render as render
    out = []
    i = 0
    L = len(template)
    while i < L:
        c = template[i]
        if c == "{":
            if i + 1 < L and template[i + 1] == "{":
                out.append("{"); i += 2; continue
            j = _match_brace(serotonin, template, i)                  # закрывающая } ПОЛЯ с учётом вложенных {}
            if j < 0:
                _value_error("Single '{' encountered in format string")
            field = template[i + 1:j]
            out.append(_format_one_field(serotonin, render, field, args, kwargs, numbering, auto, depth))
            i = j + 1
        elif c == "}":
            if i + 1 < L and template[i + 1] == "}":
                out.append("}"); i += 2; continue
            _value_error("Single '}' encountered in format string")
        else:
            out.append(c); i += 1
    return "".join(out)


def _s_format(serotonin, s, args, kwargs):
    # сырая передача (args, kwargs): format принимает именованные поля (см. _RAW_METHODS в lookup)
    return _format_template(serotonin, s, list(args), dict(kwargs), 0, [None], [0])


def _s_format_map(serotonin, s, *a):
    serotonin.stress(1)                       # самозаряд слоя
    _need_args("format_map", a, 1)
    mapping = a[0]
    if not isinstance(mapping, ddict.TyphonDict):
        _type_error("format_map() argument must be a mapping")
    kw = {}
    for k, v in ddict.iter_pairs(mapping):                 # ∝ размеру отображения
        kw[k] = v
    return _format_template(serotonin, s, [], kw, 0, [None], [0])


# ════════════════════════════ ИНВАРИАНТ ОТКРЫТИЯ (см. тест-сторож) ════════════════════════════
# Всё, что попадает в эти таблицы методов, — ГОСТЕДОСТУПНО (чужой код это зовёт). Каждая операция
# ОБЯЗАНА списывать серотонин САМА: ≥1 на входе, ДО работы и ДО выделения памяти, пропорционально
# объёму (длина/результат/ширина); сам расчёт стоимости — не дыра. НЕ полагайся на заряд диспетчера
# или эвалюатора — будущая правка может его убрать, и операция станет бесплатной дырой под DoS.
# МАШИННЫЙ СТОРОЖ: tests/correctness/test_guardrail.py зовёт каждую операцию на голодном Serotonin(1)
# и требует выгорания. Добавил сюда метод → добавь ему сэмпл в стороже (иначе тест упадёт). Завёл
# НОВУЮ таблицу/поверхность → ОБЯЗАТЕЛЬНО добавь её ветку в сторож: сам он новую таблицу не обнаружит.
# ═══════════════════════════════════════════════════════════════════════════════════════════════
# ───────────────────────── методы байтов ─────────────────────────
# Линейны по длине. Аргументы — bytes; у find/rfind/index/rindex/count — bytes ИЛИ число-байт 0..255.

def _need_bytes(name, v):
    if not isinstance(v, bytes):
        _type_error("%s() argument must be bytes, not %s" % (name, ops.type_name(v)))
    return v


def _bytes_sub(name, v):
    """Аргумент поиска у байтов: bytes (подпоследовательность) ИЛИ число-байт 0..255."""
    if isinstance(v, bytes):
        return v
    if isinstance(v, int) and not isinstance(v, bool):
        if not (0 <= v <= 255):
            _value_error("%s(): byte must be in range(0, 256)" % name)
        return v
    _type_error("%s() argument must be bytes or int in range(0, 256), not %s" % (name, ops.type_name(v)))


def _by_decode(serotonin, b, *a):
    if len(a) > 2:
        _type_error("decode() takes at most 2 arguments")
    encoding = a[0] if len(a) >= 1 else "utf-8"
    errors = a[1] if len(a) >= 2 else "strict"
    return codec.decode(serotonin, b, encoding, errors)

def _by_hex(serotonin, b, *a):
    # Разделитель принимался Python и не принимался нами; замысла в отказе не было.
    if len(a) > 1:
        _type_error("hex() takes at most 1 argument (%d given)" % len(a))
    serotonin.stress(1)                                  # пол: плата за сам шаг
    serotonin.stress_magnitude(len(b), _ДЛИНА_БИТ)
    serotonin.stress(len(b))                             # величина
    serotonin.stress(len(b))                             # ещё раз: результат вдвое длиннее
    if a:
        # Проверен был ТИП, но не ДЛИНА: `b'abc'.hex('')` и `b'abc'.hex('__')` роняли
        # питоновский `hex` внутрь, и наружу выходила внутренняя ошибка. Python требует
        # ровно один символ.
        sep = _need_str("hex", a[0])
        if len(sep) != 1:
            _value_error("sep must be length 1.")
        return b.hex(sep)
    return b.hex()

def _by_upper(serotonin, b, *a):
    _need_args("upper", a, 0)
    serotonin.stress(1)
    serotonin.stress_magnitude(len(b), _ДЛИНА_БИТ)
    serotonin.stress(len(b))
    return b.upper()

def _by_lower(serotonin, b, *a):
    _need_args("lower", a, 0)
    serotonin.stress(1)
    serotonin.stress_magnitude(len(b), _ДЛИНА_БИТ)
    serotonin.stress(len(b))
    return b.lower()

def _by_strip(serotonin, b, *a):
    if len(a) > 1:
        _type_error("strip expected at most 1 argument, got %d" % len(a))
    serotonin.stress(1)
    serotonin.stress_magnitude(len(b), _ДЛИНА_БИТ)
    serotonin.stress(len(b))
    return b.strip(_sep_or_none("strip", a[0], bytes, "bytes")) if a else b.strip()

def _by_lstrip(serotonin, b, *a):
    if len(a) > 1:
        _type_error("lstrip expected at most 1 argument, got %d" % len(a))
    serotonin.stress(1)
    serotonin.stress_magnitude(len(b), _ДЛИНА_БИТ)
    serotonin.stress(len(b))
    return b.lstrip(_sep_or_none("lstrip", a[0], bytes, "bytes")) if a else b.lstrip()

def _by_rstrip(serotonin, b, *a):
    if len(a) > 1:
        _type_error("rstrip expected at most 1 argument, got %d" % len(a))
    serotonin.stress(1)
    serotonin.stress_magnitude(len(b), _ДЛИНА_БИТ)
    serotonin.stress(len(b))
    return b.rstrip(_sep_or_none("rstrip", a[0], bytes, "bytes")) if a else b.rstrip()

def _by_split(serotonin, b, *a):
    if len(a) > 2:
        _type_error("split() takes at most 2 arguments")
    serotonin.stress(1)
    serotonin.stress_magnitude(len(b), _ДЛИНА_БИТ)
    serotonin.stress(len(b))
    if not a:
        return b.split()
    sep = _sep_or_none("split", a[0], bytes, "bytes")
    if sep == b"":
        _value_error("empty separator")
    if len(a) == 2:
        return b.split(sep, _need_int("split", a[1]))
    return b.split(sep)

def _by_rsplit(serotonin, b, *a):
    if len(a) > 2:
        _type_error("rsplit() takes at most 2 arguments")
    serotonin.stress(1)
    serotonin.stress_magnitude(len(b), _ДЛИНА_БИТ)
    serotonin.stress(len(b))
    if not a:
        return b.rsplit()
    sep = _sep_or_none("rsplit", a[0], bytes, "bytes")
    if sep == b"":
        _value_error("empty separator")
    if len(a) == 2:
        return b.rsplit(sep, _need_int("rsplit", a[1]))
    return b.rsplit(sep)

def _by_join(serotonin, b, *a):
    _need_args("join", a, 1)
    seq = _as_sequence(serotonin, a[0])       # любое перечисляемое
    # Боимся НА КАЖДОЙ КАПЛЕ, а не после. Раньше `total` копился в цикле и
    # списывался один раз в конце — то есть между каплями не было ни одной проверки, и
    # длинная последовательность успевала целиком собрать свою величину до первого страха.
    serotonin.stress(1)                                  # пол: плата за сам шаг
    for item in seq:
        if not isinstance(item, bytes):
            _type_error("sequence item: expected a bytes-like object, %s found" % ops.type_name(item))
        serotonin.stress_magnitude(len(item), _ДЛИНА_БИТ)
        serotonin.stress(len(item))                      # длина куска
        serotonin.stress(len(b))                        # и разделителя между кусками
    return b.join(seq)

def _by_replace(serotonin, b, *a):
    if len(a) not in (2, 3):
        _type_error("replace() takes 2 or 3 arguments")
    old = _need_bytes("replace", a[0]); new = _need_bytes("replace", a[1])
    # Замена: результат может вырасти в len(new) раз. Гейт на ОБА множителя ДО умножения.
    serotonin.stress(1)                                  # пол: плата за сам шаг
    serotonin.stress_magnitude(len(b), _ДЛИНА_БИТ)
    serotonin.stress_magnitude(len(new), _ДЛИНА_БИТ)
    serotonin.stress(len(b))                            # «списать ширину»
    # безопасно: оба множителя (len(b) и len(new)) ограничены гейтами выше и оплачены по отдельности
    serotonin.stress(len(new) * (len(b) + 1))           # доплата до размера результата   # оценка результата сверху
    if len(a) == 3:
        return b.replace(old, new, _need_int("replace", a[2]))
    return b.replace(old, new)

def _by_startswith(serotonin, b, *a):
    if not (1 <= len(a) <= 3):
        _type_error("startswith() takes from 1 to 3 arguments (%d given)" % len(a))
    приставка = _affix_arg(serotonin, "startswith", a[0], bytes, "bytes")
    return b.startswith(приставка, *_bounds(serotonin, "startswith", a[1:]))

def _by_endswith(serotonin, b, *a):
    if not (1 <= len(a) <= 3):
        _type_error("endswith() takes from 1 to 3 arguments (%d given)" % len(a))
    окончание = _affix_arg(serotonin, "endswith", a[0], bytes, "bytes")
    return b.endswith(окончание, *_bounds(serotonin, "endswith", a[1:]))

def _bytes_find_args(serotonin, name, a):
    """Аргументы семейства поиска у байтов: sub[, start[, end]] — как у строк."""
    serotonin.stress(1)
    if not (1 <= len(a) <= 3):
        _type_error("%s() takes from 1 to 3 arguments (%d given)" % (name, len(a)))
    return _bytes_sub(name, a[0]), _bounds(serotonin, name, a[1:])


def _by_find(serotonin, b, *a):
    sub, границы = _bytes_find_args(serotonin, "find", a)
    serotonin.stress(1)
    serotonin.stress_magnitude(len(b), _ДЛИНА_БИТ)
    serotonin.stress(len(b))
    return b.find(sub, *границы)

def _by_rfind(serotonin, b, *a):
    sub, границы = _bytes_find_args(serotonin, "rfind", a)
    serotonin.stress(1)
    serotonin.stress_magnitude(len(b), _ДЛИНА_БИТ)
    serotonin.stress(len(b))
    return b.rfind(sub, *границы)

def _by_index(serotonin, b, *a):
    sub, границы = _bytes_find_args(serotonin, "index", a)
    serotonin.stress(1)
    serotonin.stress_magnitude(len(b), _ДЛИНА_БИТ)
    serotonin.stress(len(b))
    try:
        return b.index(sub, *границы)
    except ValueError:
        _value_error("subsection not found")

def _by_rindex(serotonin, b, *a):
    sub, границы = _bytes_find_args(serotonin, "rindex", a)
    serotonin.stress(1)
    serotonin.stress_magnitude(len(b), _ДЛИНА_БИТ)
    serotonin.stress(len(b))
    try:
        return b.rindex(sub, *границы)
    except ValueError:
        _value_error("subsection not found")

def _by_count(serotonin, b, *a):
    sub, границы = _bytes_find_args(serotonin, "count", a)
    serotonin.stress(1)
    serotonin.stress_magnitude(len(b), _ДЛИНА_БИТ)
    serotonin.stress(len(b))
    return b.count(sub, *границы)


# ── предикаты, регистровые, выравнивание, partition/splitlines, remove*, expandtabs, translate ──
# bytes-предикаты у Python: isalpha/isdigit/isspace/isalnum/isupper/islower/istitle/isascii.
# (isnumeric/isdecimal/isidentifier/isprintable/casefold — только у строк, у байтов их нет.)

def _by_isalpha(serotonin, b, *a):
    _need_args("isalpha", a, 0)
    serotonin.stress(1)
    serotonin.stress_magnitude(len(b), _ДЛИНА_БИТ)
    serotonin.stress(len(b))
    return b.isalpha()
def _by_isdigit(serotonin, b, *a):
    _need_args("isdigit", a, 0)
    serotonin.stress(1)
    serotonin.stress_magnitude(len(b), _ДЛИНА_БИТ)
    serotonin.stress(len(b))
    return b.isdigit()
def _by_isspace(serotonin, b, *a):
    _need_args("isspace", a, 0)
    serotonin.stress(1)
    serotonin.stress_magnitude(len(b), _ДЛИНА_БИТ)
    serotonin.stress(len(b))
    return b.isspace()
def _by_isalnum(serotonin, b, *a):
    _need_args("isalnum", a, 0)
    serotonin.stress(1)
    serotonin.stress_magnitude(len(b), _ДЛИНА_БИТ)
    serotonin.stress(len(b))
    return b.isalnum()
def _by_isupper(serotonin, b, *a):
    _need_args("isupper", a, 0)
    serotonin.stress(1)
    serotonin.stress_magnitude(len(b), _ДЛИНА_БИТ)
    serotonin.stress(len(b))
    return b.isupper()
def _by_islower(serotonin, b, *a):
    _need_args("islower", a, 0)
    serotonin.stress(1)
    serotonin.stress_magnitude(len(b), _ДЛИНА_БИТ)
    serotonin.stress(len(b))
    return b.islower()
def _by_istitle(serotonin, b, *a):
    _need_args("istitle", a, 0)
    serotonin.stress(1)
    serotonin.stress_magnitude(len(b), _ДЛИНА_БИТ)
    serotonin.stress(len(b))
    return b.istitle()
def _by_isascii(serotonin, b, *a):
    _need_args("isascii", a, 0)
    serotonin.stress(1)
    serotonin.stress_magnitude(len(b), _ДЛИНА_БИТ)
    serotonin.stress(len(b))
    return b.isascii()

def _by_title(serotonin, b, *a):
    _need_args("title", a, 0)
    serotonin.stress(1)
    serotonin.stress_magnitude(len(b), _ДЛИНА_БИТ)
    serotonin.stress(len(b))
    return b.title()
def _by_capitalize(serotonin, b, *a):
    _need_args("capitalize", a, 0)
    serotonin.stress(1)
    serotonin.stress_magnitude(len(b), _ДЛИНА_БИТ)
    serotonin.stress(len(b))
    return b.capitalize()
def _by_swapcase(serotonin, b, *a):
    _need_args("swapcase", a, 0)
    serotonin.stress(1)
    serotonin.stress_magnitude(len(b), _ДЛИНА_БИТ)
    serotonin.stress(len(b))
    return b.swapcase()

def _by_zfill(serotonin, b, *a):
    _need_args("zfill", a, 1); w = _need_int("zfill", a[0])
    serotonin.stress(1)
    serotonin.stress_magnitude(w, _ШИРИНА_БИТ)           # ширина приходит ОТ СКРИПТА
    serotonin.stress_magnitude(len(b), _ДЛИНА_БИТ)
    serotonin.stress(max(w, len(b)))                    # длина результата             # гигантская ширина выгорает до построения
    return b.zfill(w)

def _pad_args_bytes(name, a):
    if not (1 <= len(a) <= 2):
        _type_error("%s() takes 1 or 2 arguments" % name)
    w = _need_int(name, a[0])
    fill = b" "
    if len(a) == 2:
        fill = a[1]
        if not isinstance(fill, bytes) or len(fill) != 1:
            _type_error("%s(): the fill character must be exactly one byte long" % name)
    return w, fill

def _by_ljust(serotonin, b, *a):
    w, fill = _pad_args_bytes("ljust", a); serotonin.stress(1)
    serotonin.stress_magnitude(w, _ШИРИНА_БИТ)           # ширина приходит ОТ СКРИПТА
    serotonin.stress_magnitude(len(b), _ДЛИНА_БИТ)
    serotonin.stress(max(w, len(b)))  # длина результата
    return b.ljust(w, fill)
def _by_rjust(serotonin, b, *a):
    w, fill = _pad_args_bytes("rjust", a); serotonin.stress(1)
    serotonin.stress_magnitude(w, _ШИРИНА_БИТ)           # ширина приходит ОТ СКРИПТА
    serotonin.stress_magnitude(len(b), _ДЛИНА_БИТ)
    serotonin.stress(max(w, len(b)))  # длина результата
    return b.rjust(w, fill)
def _by_center(serotonin, b, *a):
    w, fill = _pad_args_bytes("center", a); serotonin.stress(1)
    serotonin.stress_magnitude(w, _ШИРИНА_БИТ)           # ширина приходит ОТ СКРИПТА
    serotonin.stress_magnitude(len(b), _ДЛИНА_БИТ)
    serotonin.stress(max(w, len(b)))  # длина результата
    return b.center(w, fill)

def _by_partition(serotonin, b, *a):
    _need_args("partition", a, 1); sep = _need_bytes("partition", a[0])
    if sep == b"":
        _value_error("empty separator")
    serotonin.stress(1)
    serotonin.stress_magnitude(len(b), _ДЛИНА_БИТ)
    serotonin.stress(len(b))
    return b.partition(sep)
def _by_rpartition(serotonin, b, *a):
    _need_args("rpartition", a, 1); sep = _need_bytes("rpartition", a[0])
    if sep == b"":
        _value_error("empty separator")
    serotonin.stress(1)
    serotonin.stress_magnitude(len(b), _ДЛИНА_БИТ)
    serotonin.stress(len(b))
    return b.rpartition(sep)

def _by_splitlines(serotonin, b, *a):
    if len(a) > 1:
        _type_error("splitlines() takes at most 1 argument")
    serotonin.stress(1)
    serotonin.stress_magnitude(len(b), _ДЛИНА_БИТ)
    serotonin.stress(len(b))
    if a:
        if not isinstance(a[0], int):                # bool — подкласс int — тоже флаг
            _type_error("splitlines() argument must be int or bool")
        return b.splitlines(bool(a[0]))
    return b.splitlines()

def _by_removeprefix(serotonin, b, *a):
    _need_args("removeprefix", a, 1); p = _need_bytes("removeprefix", a[0])
    serotonin.stress(1)
    serotonin.stress_magnitude(len(b), _ДЛИНА_БИТ)
    serotonin.stress(len(b))
    return b.removeprefix(p)
def _by_removesuffix(serotonin, b, *a):
    _need_args("removesuffix", a, 1); suf = _need_bytes("removesuffix", a[0])
    serotonin.stress(1)
    serotonin.stress_magnitude(len(b), _ДЛИНА_БИТ)
    serotonin.stress(len(b))
    return b.removesuffix(suf)

def _by_expandtabs(serotonin, b, *a):
    if len(a) > 1:
        _type_error("expandtabs() takes at most 1 argument")
    tabsize = _need_int("expandtabs", a[0]) if a else 8
    ntabs = b.count(b"\t")
    serotonin.stress(1)                                  # пол: плата за сам шаг
    serotonin.stress_magnitude(len(b), _ДЛИНА_БИТ)
    serotonin.stress_magnitude(ntabs, _ПОВТОР_БИТ)
    serotonin.stress_magnitude(tabsize, _ШИРИНА_БИТ)     # размер табуляции ОТ СКРИПТА
    serotonin.stress(len(b))                            # исходная длина
    serotonin.stress(ntabs)                              # «списать ширину»
    # безопасно: оба множителя (ntabs и tabsize) ограничены гейтами выше и оплачены по отдельности
    serotonin.stress(ntabs * max(tabsize, 0))            # доплата за раскрытие табуляций   # каждый таб → до tabsize пробелов
    return b.expandtabs(tabsize)

def _by_translate(serotonin, b, *a):
    """bytes.translate(таблица[, удаляемые]). Таблица — bytes длины 256 или None; удаляемые — bytes.
    (У байтов это НЕ словарь, в отличие от str.translate.)"""
    if not (1 <= len(a) <= 2):
        _type_error("translate() takes 1 or 2 arguments")
    table = a[0]
    if table is not None and (not isinstance(table, bytes) or len(table) != 256):
        _type_error("translation table must be 256 characters long")
    delete = b""
    if len(a) == 2:
        delete = _need_bytes("translate", a[1])
    serotonin.stress(1)                                  # пол: плата за сам шаг
    serotonin.stress_magnitude(len(b), _ДЛИНА_БИТ)
    serotonin.stress_magnitude(len(delete), _ДЛИНА_БИТ)
    serotonin.stress(len(b))                             # величина
    serotonin.stress(len(delete))                        # таблица удаления
    return b.translate(table, delete)


_BYTES_METHODS = {
    "decode": _by_decode, "hex": _by_hex,
    "upper": _by_upper, "lower": _by_lower,
    "strip": _by_strip, "lstrip": _by_lstrip, "rstrip": _by_rstrip,
    "split": _by_split, "rsplit": _by_rsplit, "join": _by_join,
    "replace": _by_replace,
    "startswith": _by_startswith, "endswith": _by_endswith,
    "find": _by_find, "rfind": _by_rfind, "index": _by_index, "rindex": _by_rindex,
    "count": _by_count,
    # Б5б:
    "isalpha": _by_isalpha, "isdigit": _by_isdigit, "isspace": _by_isspace, "isalnum": _by_isalnum,
    "isupper": _by_isupper, "islower": _by_islower, "istitle": _by_istitle, "isascii": _by_isascii,
    "title": _by_title, "capitalize": _by_capitalize, "swapcase": _by_swapcase,
    "zfill": _by_zfill, "ljust": _by_ljust, "rjust": _by_rjust, "center": _by_center,
    "partition": _by_partition, "rpartition": _by_rpartition, "splitlines": _by_splitlines,
    "removeprefix": _by_removeprefix, "removesuffix": _by_removesuffix, "expandtabs": _by_expandtabs,
    "translate": _by_translate,
}


# ───────────────────────── методы множества ─────────────────────────
# Тонкость Python: методы-алгебра (union/intersection/...), issubset/issuperset/isdisjoint, update
# принимают ЛЮБОЕ перебираемое (не только множество), в отличие от операторов | & - ^ (там оба —
# множества). Мутирующие методы возвращают None (как в Python).

def _as_set(serotonin, arg):
    """Привести аргумент-перебираемое к множеству (множество — как есть, иначе собрать с дедупом)."""
    if isinstance(arg, sv.TyphonSet):
        return arg
    return ops.make_set(serotonin, ops.iter_elements(serotonin, arg))


def _set_add(serotonin, s, *a):
    _need_args("add", a, 1); sv.add(s, a[0]); return None

def _set_discard(serotonin, s, *a):
    _need_args("discard", a, 1)
    # Та же проверка, что у соседнего remove (см. ниже): недопустимый элемент — ошибка даже
    # на пути поиска, как в Python. Здесь она была забыта, отчего `{1,2}.add([3])` давал
    # отказ, а `{1,2}.discard([1])` тихо возвращал «ничего» — разное обхождение с одним и
    # тем же аргументом внутри одного типа.
    ops.check_dict_key(serotonin, a[0])
    sv.discard(s, a[0]); return None

def _set_remove(serotonin, s, *a):
    _need_args("remove", a, 1)
    ops.check_dict_key(serotonin, a[0])                  # как в Python: недопустимый элемент → ошибка даже тут
    if not sv.discard(s, a[0]):
        raise TyphonError(ErrorKind.KEY, "element not in set", guest_type='KeyError')
    return None

def _set_pop(serotonin, s, *a):
    _need_args("pop", a, 0)
    if sv.length(s) == 0:
        raise TyphonError(ErrorKind.KEY, "pop from empty set", guest_type='KeyError')
    return sv.pop_first(s)

def _set_clear(serotonin, s, *a):
    _need_args("clear", a, 0); sv.clear(s); return None

def _set_copy(serotonin, s, *a):
    _need_args("copy", a, 0); return sv.copy(s)

def _set_union(serotonin, s, *others):
    out = sv.copy(s)
    for other in others:
        for el in ops.iter_elements(serotonin, other):
            sv.add(out, el)
    return out

def _set_intersection(serotonin, s, *others):
    sets = [_as_set(serotonin, o) for o in others]
    out = sv.new(serotonin)
    for el in sv.iter_items(s):
        if all(sv.contains(o, el) for o in sets):
            sv.add(out, el)
    return out

def _set_difference(serotonin, s, *others):
    out = sv.copy(s)
    for other in others:
        for el in ops.iter_elements(serotonin, other):
            sv.discard(out, el)
    return out

def _set_symmetric_difference(serotonin, s, *a):
    _need_args("symmetric_difference", a, 1)
    other = _as_set(serotonin, a[0])
    out = sv.new(serotonin)
    for el in sv.iter_items(s):
        if not sv.contains(other, el):
            sv.add(out, el)
    for el in sv.iter_items(other):
        if not sv.contains(s, el):
            sv.add(out, el)
    return out

def _set_update(serotonin, s, *others):
    for other in others:
        for el in ops.iter_elements(serotonin, other):
            sv.add(s, el)
    return None

def _set_difference_update(serotonin, s, *others):
    for other in others:
        for el in ops.iter_elements(serotonin, other):
            sv.discard(s, el)
    return None

def _set_intersection_update(serotonin, s, *others):
    sets = [_as_set(serotonin, o) for o in others]
    keep = [el for el in sv.iter_items(s) if all(sv.contains(o, el) for o in sets)]
    sv.clear(s)
    for el in keep:
        sv.add(s, el)
    return None

def _set_symmetric_difference_update(serotonin, s, *a):
    _need_args("symmetric_difference_update", a, 1)
    res = _set_symmetric_difference(serotonin, s, a[0])
    sv.clear(s)
    for el in sv.iter_items(res):
        sv.add(s, el)
    return None

def _set_issubset(serotonin, s, *a):
    _need_args("issubset", a, 1)
    other = _as_set(serotonin, a[0])
    for el in sv.iter_items(s):
        if not sv.contains(other, el):
            return False
    return True

def _set_issuperset(serotonin, s, *a):
    _need_args("issuperset", a, 1)
    other = _as_set(serotonin, a[0])
    for el in sv.iter_items(other):
        if not sv.contains(s, el):
            return False
    return True

def _set_isdisjoint(serotonin, s, *a):
    _need_args("isdisjoint", a, 1)
    other = _as_set(serotonin, a[0])
    for el in sv.iter_items(s):
        if sv.contains(other, el):
            return False
    return True


_SET_METHODS = {
    "add": _set_add, "discard": _set_discard, "remove": _set_remove, "pop": _set_pop,
    "clear": _set_clear, "copy": _set_copy,
    "union": _set_union, "intersection": _set_intersection, "difference": _set_difference,
    "symmetric_difference": _set_symmetric_difference,
    "update": _set_update, "difference_update": _set_difference_update,
    "intersection_update": _set_intersection_update,
    "symmetric_difference_update": _set_symmetric_difference_update,
    "issubset": _set_issubset, "issuperset": _set_issuperset, "isdisjoint": _set_isdisjoint,
}


_STR_METHODS = {
    "upper": _s_upper, "lower": _s_lower, "strip": _s_strip, "lstrip": _s_lstrip,
    "rstrip": _s_rstrip, "split": _s_split, "join": _s_join, "replace": _s_replace,
    "startswith": _s_startswith, "endswith": _s_endswith, "find": _s_find,
    "count": _s_count, "isdigit": _s_isdigit, "isalpha": _s_isalpha, "isspace": _s_isspace,
    # Фаза 2 (под-шаг 2):
    "index": _s_index, "rfind": _s_rfind, "rindex": _s_rindex,
    "rsplit": _s_rsplit, "splitlines": _s_splitlines,
    "partition": _s_partition, "rpartition": _s_rpartition,
    "isalnum": _s_isalnum, "isnumeric": _s_isnumeric, "isdecimal": _s_isdecimal,
    "islower": _s_islower, "isupper": _s_isupper, "istitle": _s_istitle,
    "isascii": _s_isascii, "isidentifier": _s_isidentifier, "isprintable": _s_isprintable,
    "title": _s_title, "capitalize": _s_capitalize, "swapcase": _s_swapcase, "casefold": _s_casefold,
    "zfill": _s_zfill, "ljust": _s_ljust, "rjust": _s_rjust, "center": _s_center,
    "removeprefix": _s_removeprefix, "removesuffix": _s_removesuffix, "expandtabs": _s_expandtabs,
    "translate": _s_translate, "format": _s_format, "format_map": _s_format_map,
    "encode": _s_encode,
}

# Методы, получающие СЫРЫЕ (args, kwargs) вместо связанных позиционных: им нужны произвольные именованные
# (str.format(имя=...)). Локальное исключение из общего контракта связывания — см. lookup.
_RAW_METHODS = frozenset({"format"})

_LIST_METHODS = {
    "append": _l_append, "pop": _l_pop, "insert": _l_insert, "extend": _l_extend,
    "index": _l_index, "count": _l_count, "remove": _l_remove, "reverse": _l_reverse,
    "clear": _l_clear, "copy": _l_copy, "sort": _l_sort,
}

_TUPLE_METHODS = {"count": _t_count, "index": _t_index}

def _d_popitem(serotonin, d, *a):
    _need_args("popitem", a, 0)
    serotonin.stress(1)
    found, pair = ddict.popitem(d)                      # последняя пара (LIFO)
    if not found:
        raise TyphonError(ErrorKind.KEY, "popitem(): dictionary is empty", guest_type='KeyError')
    return pair                                          # (ключ, значение)


_DICT_METHODS = {
    "keys": _d_keys, "values": _d_values, "items": _d_items, "get": _d_get,
    "pop": _d_pop, "update": _d_update, "clear": _d_clear, "copy": _d_copy,
    "setdefault": _d_setdefault,
    "popitem": _d_popitem,
}


# ───────────────────────── методы чисел ─────────────────────────
# Открыты как в Python: у int — bit_length/as_integer_ratio; у float — is_integer/hex/as_integer_ratio;
# у Decimal — предикаты с ПИТОНОВСКИМИ именами (is_infinite, не is_inf!). Все O(1) → стресс 1.
# Статики (float.fromhex, dict.fromkeys) живут в builtins (чтение члена у встроек), не здесь.
# bool получает методы int (bool — подтип int, как в Python: True.bit_length() → 1).

def _i_bit_length(serotonin, n, *a):
    _need_args("bit_length", a, 0); serotonin.stress(1); return n.bit_length()


def _i_as_integer_ratio(serotonin, n, *a):
    _need_args("as_integer_ratio", a, 0); serotonin.stress(1); return n.as_integer_ratio()


def _f_is_integer(serotonin, x, *a):
    _need_args("is_integer", a, 0); serotonin.stress(1); return x.is_integer()


def _f_hex(serotonin, x, *a):
    _need_args("hex", a, 0); serotonin.stress(1); return x.hex()


def _f_as_integer_ratio(serotonin, x, *a):
    _need_args("as_integer_ratio", a, 0); serotonin.stress(1)
    try:
        return x.as_integer_ratio()
    except (OverflowError, ValueError):
        _value_error("cannot convert Infinity or NaN to integer ratio")


def _dec_is_nan(serotonin, d, *a):
    _need_args("is_nan", a, 0); serotonin.stress(1); return d.is_nan()


def _dec_is_infinite(serotonin, d, *a):
    _need_args("is_infinite", a, 0); serotonin.stress(1); return d.is_inf()


def _dec_is_finite(serotonin, d, *a):
    _need_args("is_finite", a, 0); serotonin.stress(1); return not d.is_special()


def _dec_is_zero(serotonin, d, *a):
    _need_args("is_zero", a, 0); serotonin.stress(1); return d.is_zero()


def _dec_is_signed(serotonin, d, *a):
    _need_args("is_signed", a, 0); serotonin.stress(1); return bool(d.sign)


def _dec_is_qnan(serotonin, d, *a):
    _need_args("is_qnan", a, 0); serotonin.stress(1); return d.is_qnan()


def _dec_is_snan(serotonin, d, *a):
    _need_args("is_snan", a, 0); serotonin.stress(1); return d.is_snan()


_METHOD_PARAMETERS = {
    _by_decode: (_ab.opt("encoding", "utf-8"), _ab.opt("errors", "strict")),
    _l_sort: (_ab.kw_only("reverse", False),),
}


_INT_METHODS = {"bit_length": _i_bit_length, "as_integer_ratio": _i_as_integer_ratio}

_FLOAT_METHODS = {"is_integer": _f_is_integer, "hex": _f_hex, "as_integer_ratio": _f_as_integer_ratio}

_DEC_METHODS = {
    "is_nan": _dec_is_nan, "is_infinite": _dec_is_infinite, "is_finite": _dec_is_finite,
    "is_zero": _dec_is_zero, "is_signed": _dec_is_signed, "is_qnan": _dec_is_qnan, "is_snan": _dec_is_snan,
}


# ИНВАРИАНТ ОТКРЫТИЯ (см. баннер над таблицами): добавляешь сюда новую ВЕТКУ ТИПА (новую таблицу
# методов) — заведи ей ветку в tests/correctness/test_guardrail.py. Сторож сам новую поверхность НЕ
# обнаружит (он принуждает полноту лишь ВНУТРИ известных таблиц).
def lookup(value, name, registry=None):
    """Найти реализацию метода `name` для значения `value` по белому списку.
    Возвращает обёртку bound(serotonin, args, kwargs) (связывание по спецификации) или None.
    bool проверяется отдельной веткой до int и получает таблицу int (bool — подтип int)."""
    from . import DANGER_types as types
    if types.это_тип(value):
        from .DANGER_statics import lookup as static_lookup
        return static_lookup(value, name)
    from . import DANGER_regex as _re     # re-семейство (модуль/шаблон/совпадение) — свои методы
    if _re.is_regex_value(value):
        return _re.lookup(value, name)
    from . import DANGER_math as _math     # модуль math — свои функции
    if _math.is_math_module(value):
        return _math.lookup(value, name)
    from . import DANGER_files as _files   # файл скрипта, модули os / os.path — свои таблицы
    if _files.is_file_value(value):
        return _files.lookup(value, name)
    table = method_table(value)
    impl = table.get(name)
    if impl is None:
        return None
    if name in _RAW_METHODS:                       # format: сырые (args, kwargs) — нужны именованные поля
        return lambda serotonin, args, kwargs: impl(serotonin, value, args, kwargs)
    spec = _METHOD_PARAMETERS.get(impl)
    if impl is _l_sort:
        return lambda serotonin, args, kwargs: impl(
            serotonin, value, *_ab.bind(serotonin, name, spec, args, kwargs), registry=registry)
    return lambda serotonin, args, kwargs: impl(serotonin, value, *_ab.bind(serotonin, name, spec, args, kwargs))



def member_read_lookup(value, name):
    """Связанный геттер (serotonin) -> результат для ЧИТАЕМОГО члена `value.name`, или None.
    По-типовые белые списки чтения, симметрично методам. str/list/tuple/dict пока читаемых членов
    не имеют (у питоновских примитивов их по сути нет) — вернут None (= чистый отказ выше)."""
    from . import DANGER_exceptions as exceptions
    if isinstance(value, exceptions.ExceptionValue):
        return exceptions.member_read_lookup(value, name)
    from . import DANGER_regex as _re
    if _re.is_regex_value(value):
        return _re.member_read_lookup(value, name)
    from . import DANGER_math as _math
    if _math.is_math_module(value):
        return _math.member_read_lookup(value, name)
    from . import DANGER_files as _files
    if _files.is_file_value(value):
        return _files.member_read_lookup(value, name)
    from . import DANGER_probe as _probe       # пробник для тестов; в работе выключен флагом
    if _probe.is_probe(value):
        return _probe.member_read_lookup(value, name)
    return None


def member_write_lookup(value, name):
    """Связанный сеттер (serotonin, new) -> None для ЗАПИСЫВАЕМОГО члена `value.name = ...`, или None.
    Пока единственный тип с записываемыми членами — пробник (a/b можно, c нельзя). re-объекты и
    примитивы неизменяемы → None (= чистый отказ выше)."""
    from . import DANGER_probe as _probe       # пробник для тестов; в работе выключен флагом
    if _probe.is_probe(value):
        return _probe.member_write_lookup(value, name)
    return None


def method_table(value):
    """Сама таблица примитивного типа: общая для вызова и описания интерфейса."""
    from . import DANGER_types as types
    if types.это_тип(value):
        from .DANGER_statics import table_for
        return table_for(value)
    if isinstance(value, str):
        table = _STR_METHODS
    elif isinstance(value, bytes):
        table = _BYTES_METHODS
    elif isinstance(value, bool):
        table = _INT_METHODS                       # bool — подтип int (как в Python: True.bit_length() → 1)
    elif isinstance(value, int):
        table = _INT_METHODS
    elif isinstance(value, float):
        table = _FLOAT_METHODS
    elif isinstance(value, list):
        table = _LIST_METHODS
    elif isinstance(value, tuple):
        table = _TUPLE_METHODS
    elif isinstance(value, ddict.TyphonDict):
        table = _DICT_METHODS
    elif isinstance(value, sv.TyphonSet):
        table = _SET_METHODS
    else:
        from . import DANGER_decimal as _dec      # Decimal — отложенный импорт (избегаем кольца)
        if isinstance(value, _dec.Dec):
            table = _DEC_METHODS
        else:
            return {}
    return table
