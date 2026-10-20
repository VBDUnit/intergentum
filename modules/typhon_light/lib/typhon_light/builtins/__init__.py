# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)

"""Встроенные функции (слой 6) и единый регламент вызова.

Каждый вызов идёт через `call`: базовый стресс-на-опасность (>=1 инвариантно, пол в единицу) + по
единице за аргумент; затем диспетчеризация. Реализации трогают значения ТОЛЬКО через границу
(ops / render / parse_numbers / ddict); питоновские str/format/int/hash для перевода чисел и
хэширования не зовём. Вход, работа и выход — всё под стрессом, выход списывается по мере формирования.

Встройки: print, len, str, repr, int, float, bool, bytes, Decimal, chr, ord, hex, oct, bin, list,
tuple, dict, set, abs, pow (2- и 3-арг, 3-арг — безопасная модулярная степень), divmod, min, max,
sum, round, any, all, sorted, type, id, isinstance, hash, exit/quit, eval, exec, range, enumerate,
zip, reversed (ленивые — стресс поэлементно при обходе). print — единственное отладочное средство
скрипта, оплачивается квадратом накопленного объёма вывода (см. _b_print).
"""

import struct

from ..errors import TyphonError, ErrorKind
from ..serotonin import stress_square
from ..values import DANGER_ops as ops
from .. import config
from ..values import DANGER_render as render
from ..values import DANGER_types as types_mod
from ..lang.parser import _ЭТО_НЕ_PYTHON
from ..values import DANGER_codec as codec
from ..values import DANGER_parse_numbers as pnum
from ..values import DANGER_dictionary as ddict
from ..values import DANGER_set as sv
from ..values.DANGER_decimal import Dec
from ..values import DANGER_decimal as dv
from ..values import DANGER_lazy as _lazy
from ..values import DANGER_regex as _regex_api
from ..values import DANGER_math as _math_api
from ..values import DANGER_probe as _probe_api      # леса: объект-мишень белых списков членов (гейтится config.EXPOSE_PROBE)
from ..lang import tokenize, parse
from ..lang import ast_nodes as ast


def _type_err(msg):
    raise TyphonError(ErrorKind.TYPE, msg, None)


def _value_err(msg):
    raise TyphonError(ErrorKind.VALUE, msg, None)


def _arity(name, args, lo, hi):
    n = len(args)
    if n < lo or (hi is not None and n > hi):
        if lo == hi:
            want = "%d" % lo
        elif hi is None:
            want = "at least %d" % lo
        else:
            want = "from %d to %d" % (lo, hi)
        _type_err("%r takes %s argument(s) (%d given)" % (name, want, n))


def _no_kwargs(name, kwargs):
    if kwargs:
        _type_err("%r takes no keyword arguments" % name)


def _is_int(v):
    return isinstance(v, int)          # bool — подтип int (как в Python: hex(True)=='0x1')


def _public_type(v):
    """ТИП значения — объект, а не строка (см. values/DANGER_types.py).

    Раньше возвращалась строка, и `isinstance(x, "int")` был единственной рабочей формой.
    В Python так не пишут, и модель эту форму не угадает никогда — расхождение чинилось
    именно поэтому, а не из-за частоты.

    ПЕРЕЧИСЛЕНИЕ ОБЯЗАНО БЫТЬ ПОЛНЫМ. Множество типов в Typhon закрыто, поэтому здесь не
    «неизвестный тип на входе», а «тип есть в языке, но сюда его не вписали» — то есть ошибка
    самой библиотеки. Раньше хвост возвращал "?" и такую ошибку молча скрывал: `bytes` и `set`
    выпали из перечисления, и `type(b"x")` отдавал "?", а `isinstance(b"x", "bytes")` врал
    `False` — в проде, при зелёном корпусе тестов.

    Поэтому хвост теперь ПАДАЕТ. Попасть в него можно только добавив тип в `values/` и забыв
    эту точку; узнать об этом надо на первом же прогоне, а не через год."""
    if v is None:
        return "none"
    t = type(v)
    if t is bool:
        return "bool"
    if t is int:
        return "int"
    if t is float:
        return "float"
    if t is str:
        return "str"
    if t is Dec:
        return "decimal"
    if t is list:
        return "list"
    if t is tuple:
        return "tuple"
    if t is bytes:
        return "bytes"
    if t is ddict.TyphonDict:
        return "dict"
    if t is sv.TyphonSet:
        return "set"
    if t is _lazy.LazySeq:
        return v.kind            # range / enumerate / zip / reversed
    if t is _regex_api.ReModule:
        return "tre"
    if t is _math_api.MathModule:
        return "math"
    if t is _regex_api.Pattern:
        return "Pattern"
    if t is _regex_api.Match:
        return "Match"
    # Хвост недостижим для любого значения, которое язык умеет создавать: набор типов закрыт,
    # а шлюз клонирует и рвёт ссылки. Значит сюда можно попасть ТОЛЬКО по нашей ошибке —
    # добавили тип и забыли вписать его сюда. Молчать об этом нельзя.
    # Вид TYPE, а не INTERNAL: internal означает «сломалась библиотека» и не должен уходить
    # наружу как реакция на ЗНАЧЕНИЕ — это принцип карты, и он же применён в рендере. Текст
    # при этом прямо называет виновника, чтобы отказ не приняли за проблему входных данных.
    # Громкий структурный сигнал о такой ошибке даёт не вид ошибки, а тест сверки наборов
    # типов между `_public_type` и `ops.type_name`: дисциплину держит структура, а не память.
    raise TyphonError(
        ErrorKind.TYPE,
        "internal error", None, debug="тип значения не зарегистрирован в _public_type: это ошибка библиотеки, "
        "а не входных данных")


def _тип(v):
    """Тип-объект значения. Обёртка над `_public_type`, пока тот отдаёт имя.

    Имя внутри остаётся: по нему устроены `ops.type_name` для текстов ошибок и сверка
    наборов типов в тесте. Наружу же уходит объект — это и есть питоновская форма."""
    имя = _public_type(v)
    тип = types_mod.тип_по_имени(имя)
    if тип is None:
        # Тот же случай, что и хвост `_public_type`: тип есть в языке, но не вписан в
        # перечень. Молчать нельзя — узнать надо на первом прогоне.
        raise TyphonError(
            ErrorKind.TYPE,
            "internal error", None, debug="тип %r не зарегистрирован в values/DANGER_types.py: это ошибка библиотеки"
            % имя)
    return тип


# ───────── длина / преобразования ─────────

# ── Пороги: каждый с запасом над типичным объёмом.
#
# _РАЗРЯДЫ_БИТ — разрядность целого. Обычная арифметика в машинном слове (64), криптография
#   до 4096. Миллион разрядов обычной программе не нужен никогда. Порог 13 бит (8192).
# _ДЛИНА_БИТ — длина текста/коллекции. Крупный типичный объём — колонка Excel (~1 млн).
#   Порог 22 бита (4.2 млн).
# _ИМЯ_БИТ — длина имени: типично единицы, редко сотни. Порог 12 бит.
# _АРГУМЕНТЫ_БИТ — число аргументов вызова. Порог 14 бит (16384).
_РАЗРЯДЫ_БИТ = 13
_ДЛИНА_БИТ = 22
_ИМЯ_БИТ = 12
_АРГУМЕНТЫ_БИТ = 14


# Цена печати: КВАДРАТ от общего объёма вывода за прогон, делённого на полторы сотни.
#
#     (символов / 150)² + 1
#
# Почему квадрат от объёма, а не линейно: печать в цикле — самый простой способ залить
# вызывающего мегабайтами, и линейная цена его не остановит. Квадрат останавливает.
#
# Почему делитель 150: печатают обычно в цикле, а цикл сам стоит серотонина и забирает
# заметную долю запаса. Делитель с поправкой на это оставляет печати в цикле предел
# порядка нескольких сот тысяч символов при запасе по умолчанию.
#
# Чистый квадрат от числа символов (без делителя) даёт около 3 200 символов — тридцать
# строк, и отладка становится невозможной ровно тогда, когда нужна.
#
# Цена берётся от НАКОПЛЕННОГО объёма, а не от текущего куска: иначе тысяча маленьких
# печатей обошлась бы дешевле одной большой того же размера.
_ЕДИНИЦА_ПЕЧАТИ = 150


def _списать_за_объём(serotonin, было, добавка):
    """Списать за печать: каждая следующая единица объёма дороже предыдущей.

    Сумма 1 + 2 + ... + n даёт квадрат с точностью до половины — точность здесь не нужна,
    нужна грубая прикидка. Зато нет ни разностей, ни произведений в аргументе:
    величина не может собраться целиком до проверки, потому что списывается по одной
    единице за оборот, и после каждой идёт чек.

    Вынесено отдельной функцией не ради опрятности: внутри `_b_print` счётчик цикла
    инициализировался арифметикой и выглядел «переменной, собранной арифметикой» — отличить
    его от накопления долга по виду нельзя."""
    # Счётчик начинается с нуля и растёт `+= 1`, списание идёт ВНУТРИ того же цикла, на
    # каждом обороте: это переменная цикла, а не накопленный долг. Инициализация делением
    # делала бы её «собранной арифметикой» — формально верно, поэтому деление вынесено в
    # `_единиц`.
    #
    # Счёт идёт С УЖЕ НАПЕЧАТАННОГО, а не с нуля: с нуля каждый `print('')` после большого
    # вывода прокручивал бы холостые обороты по всему накопленному объёму, не платя за них.
    начало = _единиц(было)
    конец = _единиц(было + добавка)
    номер = начало
    while номер < конец:
        номер += 1
        serotonin.stress(номер)       # каждая следующая единица объёма дороже предыдущей


def _единиц(символов):
    """Сколько единиц объёма в стольких символах. Отдельной функцией — чтобы деление не
    попадало в присваивание переменной, участвующей в списании."""
    return символов // _ЕДИНИЦА_ПЕЧАТИ


def _b_print(ev, args, kwargs):
    """Напечатать значения. Единственное отладочное средство скрипта.

    Разделитель между значениями — пробел, в конце перевод строки: как в Python, чтобы
    не удивлять пишущего."""
    _no_kwargs("print", kwargs)
    ev.serotonin.stress(1)
    вывод = getattr(ev, "вывод", None)
    if вывод is None:
        # Прогон без канала наружу (внутрипроцессный режим) — печатать некуда, но цену
        # берём ту же: иначе поведение зависело бы от способа запуска.
        ev.serotonin.stress(len(args))
        return None
    куски = []
    for значение in args:
        куски.append(render.to_text(ev.serotonin, значение))
    текст = " ".join(куски) + "\n"

    # ЦЕНА ПЕЧАТИ. Квадрат накопленного объёма — чтобы печать в цикле было не обойти
    # дроблением: тысяча мелких печатей стоит столько же, сколько одна большая.
    #
    # Списывается ЛЕСТНИЦЕЙ (списание до действия: гейт по величине, потом плата, потом
    # работа): сначала пол, потом гейт по объёму, потом сама величина. Разностей и
    # произведений в аргументе нет вовсе — первая попытка считала прирост как `(a² − b²)`,
    # и это было отвергнуто: величина собиралась целиком до единственной проверки.
    #
    # Вместо этого ЗА КАЖДУЮ ЕДИНИЦУ объёма списывается цена, равная номеру этой единицы.
    # Сумма 1 + 2 + ... + n и есть квадрат с точностью до половины — нужна грубая прикидка
    # с запасом в сторону опасности, а не точность.
    ev.serotonin.stress(1)                                   # пол: плата за сам шаг
    ev.serotonin.stress_magnitude(вывод.символов, _ОБЪЁМ_ПЕЧАТИ_БИТ)   # гейт ДО арифметики
    ev.serotonin.stress_magnitude(len(текст), _ОБЪЁМ_ПЕЧАТИ_БИТ)
    _списать_за_объём(ev.serotonin, вывод.символов, len(текст))
    вывод.напечатать(текст)
    return None


# Порог гейта по объёму печати — с запасом над типичным объёмом: обычная отладка — сотни
# символов, подробный дамп структуры — десятки тысяч. Порог 19 бит (524 288): до него гейт
# молчит, за ним объём дорожает.
_ОБЪЁМ_ПЕЧАТИ_БИТ = 19


def _b_len(ev, args, kwargs):
    _arity("len", args, 1, 1); _no_kwargs("len", kwargs)
    v = args[0]
    ev.serotonin.stress(1)
    if isinstance(v, str) or isinstance(v, bytes) or type(v) is list or type(v) is tuple:
        return len(v)
    if type(v) is ddict.TyphonDict:
        return ddict.length(v)
    if type(v) is sv.TyphonSet:
        return sv.length(v)
    if type(v) is _lazy.LazySeq and v.kind == "range":
        return _lazy.range_len(v)               # формула, без материализации
    _type_err("object of type '%s' has no len()" % ops.type_name(v))


def _b_str(ev, args, kwargs):
    _arity("str", args, 0, 1); _no_kwargs("str", kwargs)
    if not args:
        ev.serotonin.stress(1); return ""
    return render.to_text(ev.serotonin, args[0])


def _b_repr(ev, args, kwargs):
    _arity("repr", args, 1, 1); _no_kwargs("repr", kwargs)
    return render.to_repr(ev.serotonin, args[0])


def _b_bytes(ev, args, kwargs):
    """bytes(...): пусто → b''; bytes(n) → n нулевых байтов; bytes(перебираемое из чисел 0..255);
    bytes(строка, кодировка[, ошибки]) → кодирование; bytes(другие_байты) → копия.
    Серотонин: самозаряд слоя ≥1, затем по объёму работы (для bytes(n): 1+число_бит(n), потом n —
    ДО построения; для строки: верхняя оценка кодирования — внутри codec.encode)."""
    _arity("bytes", args, 0, 3); _no_kwargs("bytes", kwargs)
    s = ev.serotonin
    s.stress(1)                                        # самозаряд слоя встройки
    if not args:
        return b""
    first = args[0]
    # bytes(строка, кодировка[, ошибки]) — кодирование
    if isinstance(first, str):
        if len(args) < 2:
            _type_err("string argument without an encoding")
        errors = args[2] if len(args) >= 3 else "strict"
        return codec.encode(s, first, args[1], errors)
    if len(args) > 1:
        _type_err("encoding without a string argument")
    # bytes(другие байты) — копия
    if isinstance(first, bytes):
        s.stress(1)
        s.stress_magnitude(len(first), _ДЛИНА_БИТ)
        s.stress(len(first))
        return bytes(first)
    # bytes(n) → n нулевых байтов (bool тоже как 0/1, как в Python)
    if isinstance(first, int):
        n = int(first)
        if n < 0:
            _value_err("negative count")
        s.stress(1)
        s.stress_magnitude(n, _РАЗРЯДЫ_БИТ)
        s.stress(n.bit_length())                   # за работу с числом n — ДО построения
        if n > 0:
            s.stress(n)                                # за n нулевых байтов — ДО построения
        return bytes(n)
    # bytes(перебираемое из чисел 0..255): список/кортеж/range/словарь(ключи)
    if ops.is_container(first) or isinstance(first, _lazy.LazySeq):
        out = bytearray()
        for el in ops.iter_elements(s, first):         # iter_elements сам заряжает 1+len
            if not isinstance(el, int):
                _type_err("'%s' object cannot be interpreted as an integer" % ops.type_name(el))
            if not (0 <= el <= 255):
                _value_err("bytes must be in range(0, 256)")
            out.append(el)
        return bytes(out)
    _type_err("cannot convert '%s' object to bytes" % ops.type_name(first))


def _b_int(ev, args, kwargs):
    _arity("int", args, 0, 2); _no_kwargs("int", kwargs)
    if not args:
        ev.serotonin.stress(1); return 0
    v = args[0]
    if len(args) == 2:
        base = args[1]
        if not _is_int(base) or type(base) is bool:
            _type_err("'str' object cannot be interpreted as an integer")
        if not isinstance(v, str):
            _type_err("int() can't convert non-string with explicit base")
        return pnum.parse_int_text(ev.serotonin, v, base)
    if type(v) is bool:
        ev.serotonin.stress(1); return 1 if v else 0
    if type(v) is int:
        ev.serotonin.stress(1); return v
    if type(v) is float:
        if v != v or v in (float("inf"), float("-inf")):
            _value_err("cannot convert float infinity or NaN to integer")
        n = int(v)                                 # усечение к нулю (ядро float)
        ev.serotonin.stress(1)
        ev.serotonin.stress_magnitude(n, _РАЗРЯДЫ_БИТ)
        ev.serotonin.stress(n.bit_length())
        return n
    if type(v) is str:
        return pnum.parse_int_text(ev.serotonin, v, 10)
    if type(v) is Dec:
        # усечение к нулю, как int(Decimal) в Python; NaN и бесконечность — его же тексты
        return dv.to_int(v)
    _type_err("int() argument must be a string, a bytes-like object or a real number, not '%s'" % ops.type_name(v))


def _b_float(ev, args, kwargs):
    _arity("float", args, 0, 1); _no_kwargs("float", kwargs)
    if not args:
        ev.serotonin.stress(1); return 0.0
    v = args[0]
    if type(v) is bool:
        ev.serotonin.stress(1); return 1.0 if v else 0.0
    if type(v) is int:
        ev.serotonin.stress(1)
        ev.serotonin.stress_magnitude(v, _РАЗРЯДЫ_БИТ)
        ev.serotonin.stress(v.bit_length())
        try:
            return float(v)
        except OverflowError:
            _value_err("int too large to convert to float")
    if type(v) is float:
        ev.serotonin.stress(1); return v
    if type(v) is str:
        return pnum.parse_float_text(ev.serotonin, v)
    if type(v) is Dec:
        return dv.to_float(v)                           # sNaN — отказ, как в Python                           # ближайший double; порядок отсекается до работы
    _type_err("float() argument must be a string or a real number, not '%s'" % ops.type_name(v))


def _b_decimal(ev, args, kwargs):
    # Конструктор Decimal — дверь рождения нашего безопасного Decimal из языка. Все ветки идут через
    # единый шлюз создания (make_fin/parse_decimal_text/from_int/from_float), где и применяется
    # округление до 256 значащих. Поведение как у питоновского Decimal(...).
    _arity("Decimal", args, 0, 1); _no_kwargs("Decimal", kwargs)
    if not args:
        return dv.make_fin(ev.serotonin, 0, (0,), 0)        # Decimal() -> 0, как в Python
    v = args[0]
    if type(v) is Dec:
        return v                                       # уже наш Decimal — идемпотентно
    if type(v) is bool or type(v) is int:
        return dv.from_int(ev.serotonin, v)
    if type(v) is float:
        return dv.from_float(ev.serotonin, v)
    if type(v) is str:
        return pnum.parse_decimal_text(ev.serotonin, v)
    _type_err("conversion from %s to Decimal is not supported" % ops.type_name(v))


def _b_bool(ev, args, kwargs):
    _arity("bool", args, 0, 1); _no_kwargs("bool", kwargs)
    if not args:
        ev.serotonin.stress(1); return False
    return ops.truthiness(ev.serotonin, args[0])


def _b_chr(ev, args, kwargs):
    _arity("chr", args, 1, 1); _no_kwargs("chr", kwargs)
    n = args[0]
    if not _is_int(n):
        _type_err("an integer is required")
    n = int(n)
    if n < 0 or n > 0x10FFFF:
        _value_err("chr() arg not in range(0x110000)")
    ev.serotonin.stress(1)
    return chr(n)


def _b_ord(ev, args, kwargs):
    _arity("ord", args, 1, 1); _no_kwargs("ord", kwargs)
    c = args[0]
    if not isinstance(c, str) or len(c) != 1:
        _type_err("ord() expected a character")
    ev.serotonin.stress(1)
    return ord(c)


def _base_repr(ev, args, kwargs, name, base, prefix):
    _arity(name, args, 1, 1); _no_kwargs(name, kwargs)
    n = args[0]
    if not _is_int(n):
        _type_err("'%s' argument must be an integer" % name)
    n = int(n)
    body = render.int_to_text(ev.serotonin, abs(n), base)     # без знака; знак ставим сами
    sign = "-" if n < 0 else ""
    return sign + prefix + body


def _b_hex(ev, args, kwargs):
    return _base_repr(ev, args, kwargs, "hex", 16, "0x")


def _b_oct(ev, args, kwargs):
    return _base_repr(ev, args, kwargs, "oct", 8, "0o")


def _b_bin(ev, args, kwargs):
    return _base_repr(ev, args, kwargs, "bin", 2, "0b")


def _b_list(ev, args, kwargs):
    _arity("list", args, 0, 1); _no_kwargs("list", kwargs)
    if not args:
        return ops.make_list(ev.serotonin, [])
    return ops.make_list(ev.serotonin, list(ops.iter_elements(ev.serotonin, args[0])))


def _b_tuple(ev, args, kwargs):
    _arity("tuple", args, 0, 1); _no_kwargs("tuple", kwargs)
    if not args:
        return ops.make_tuple(ev.serotonin, [])
    return ops.make_tuple(ev.serotonin, list(ops.iter_elements(ev.serotonin, args[0])))


def _b_set(ev, args, kwargs):
    _arity("set", args, 0, 1); _no_kwargs("set", kwargs)
    s = ev.serotonin
    s.stress(1)                                  # самозаряд слоя встройки
    if not args:
        return sv.new(s)
    elements = ops.iter_elements(s, args[0])     # перебираемое; не-перебираемое → ошибка типа
    return ops.make_set(s, elements)             # дедуп + проверка допустимости элементов


def _b_dict(ev, args, kwargs):
    _arity("dict", args, 0, 1); _no_kwargs("dict", kwargs)
    if not args:
        return ops.make_dict(ev.serotonin, [])
    pairs = []
    for it in ops.iter_elements(ev.serotonin, args[0]):
        kv = list(ops.iter_elements(ev.serotonin, it))
        if len(kv) != 2:
            _value_err("dictionary update sequence element has wrong length; 2 is required")
        pairs.append((kv[0], kv[1]))
    return ops.make_dict(ev.serotonin, pairs)


# ───────── числовые ─────────

def _b_abs(ev, args, kwargs):
    _arity("abs", args, 1, 1); _no_kwargs("abs", kwargs)
    v = args[0]
    if type(v) is bool:
        ev.serotonin.stress(1); return 1 if v else 0
    if type(v) is int:
        ev.serotonin.stress(1)
        ev.serotonin.stress_magnitude(v, _РАЗРЯДЫ_БИТ)
        ev.serotonin.stress(v.bit_length()); return abs(v)
    if type(v) is float:
        ev.serotonin.stress(1); return abs(v)
    if type(v) is Dec:
        ev.serotonin.stress(1)
        return ops.neg(ev.serotonin, v) if v.sign else v
    _type_err("bad operand type for abs(): '%s'" % ops.type_name(v))


def _b_pow(ev, args, kwargs):
    _arity("pow", args, 2, 3); _no_kwargs("pow", kwargs)
    if len(args) == 2:
        return ops.power(ev.serotonin, args[0], args[1])
    return ops.power_mod(ev.serotonin, args[0], args[1], args[2])   # pow(a,b,m) — безопасно по модулю


def _b_divmod(ev, args, kwargs):
    _arity("divmod", args, 2, 2); _no_kwargs("divmod", kwargs)
    a, b = args
    q = ops.floordiv(ev.serotonin, a, b)
    r = ops.mod(ev.serotonin, a, b)
    return ops.make_tuple(ev.serotonin, [q, r])


def _extremum(ev, args, name, want_max):
    _arity(name, args, 1, None)
    if len(args) == 1:
        items = list(ops.iter_elements(ev.serotonin, args[0]))
        if not items:
            _value_err("%s() iterable argument is empty" % name)
    else:
        items = list(args)
    best = items[0]
    for x in items[1:]:
        swap = ops.gt(ev.serotonin, x, best) if want_max else ops.lt(ev.serotonin, x, best)
        if swap:
            best = x
    return best


def _b_min(ev, args, kwargs):
    _no_kwargs("min", kwargs); return _extremum(ev, args, "min", False)


def _b_max(ev, args, kwargs):
    _no_kwargs("max", kwargs); return _extremum(ev, args, "max", True)


def _b_sum(ev, args, kwargs):
    _arity("sum", args, 1, 2); _no_kwargs("sum", kwargs)
    total = args[1] if len(args) == 2 else 0
    for x in ops.iter_elements(ev.serotonin, args[0]):
        total = ops.add(ev.serotonin, total, x)
    return total


def _b_round(ev, args, kwargs):
    _arity("round", args, 1, 2); _no_kwargs("round", kwargs)
    v = args[0]
    nd = args[1] if len(args) == 2 else None
    if nd is not None and (not _is_int(nd) or type(nd) is bool):
        _type_err("'ndigits' must be an integer")
    if type(v) is bool:
        v = 1 if v else 0
    if type(v) is float:
        ev.serotonin.stress(1)                       # дробное ограничено 64 битами — round всегда дёшев
        return round(v) if nd is None else round(v, nd)
    if type(v) is int:
        if nd is None or nd >= 0:
            ev.serotonin.stress(1)
            ev.serotonin.stress_magnitude(v, _РАЗРЯДЫ_БИТ)
            ev.serotonin.stress(v.bit_length())
            return v                            # round(int) и round(int, >=0) — само число
        # nd < 0: round(int, -k). Питоновский round строит 10^k ДАЖЕ когда ответ ноль — это DoS на
        # больших k (round(5,-10**8) висит минутами). За пределами разрядов числа коротим в 0 сами
        # (k > bit_length(v) ⇒ заведомо больше десятичных разрядов ⇒ результат 0), внутри — 10^k
        # ограничен размером v, заряжаем квадратично (реальная тяжесть деления).
        k = -nd
        bl = v.bit_length()
        if k > bl:
            ev.serotonin.stress(1)
            ev.serotonin.stress_magnitude(v, _РАЗРЯДЫ_БИТ)
            ev.serotonin.stress(bl)
            return 0
        # Округление длинного числа: работа растёт квадратично по разрядности.
        ev.serotonin.stress(1)
        ev.serotonin.stress_magnitude(bl, _РАЗРЯДЫ_БИТ)
        ev.serotonin.stress_magnitude(bl, _РАЗРЯДЫ_БИТ)
        ev.serotonin.stress(bl)                          # «списать ширину»
        # безопасно: оба множителя (bl) ограничены гейтом выше и оплачены по отдельности
        ev.serotonin.stress(bl * bl)                     # доплата до квадрата разрядности
        return round(v, nd)
    if type(v) is Dec:
        return _round_decimal(ev, v, nd)
    _type_err("type %s doesn't define __round__ method" % ops.type_name(v))


def _round_decimal(ev, v, nd):
    """round(Decimal[, n]) — как в Python: к чётному. Без `n` — целое; с `n` — Decimal с
    показателем −n. Результат длиннее потолка точности — ошибка, как у Python, когда результат
    не помещается в точность контекста (только потолок у нас 256 цифр, а не 28)."""
    ev.serotonin.stress(1)
    if nd is None:
        if v.is_nan():
            _value_err("cannot convert NaN to integer")
        if v.is_inf():
            _value_err("cannot convert Infinity to integer")
        return dv.to_int(dv.rescale(v, 0))
    if v.is_snan():
        _value_err("invalid operation on a signaling NaN")
    if v.is_nan():
        return v
    if v.is_inf():
        _value_err("invalid operation: round() of Infinity")
    # показатель задан скриптом — гейт по величине до арифметики над ним
    ev.serotonin.stress_magnitude(nd, _РАЗРЯДЫ_БИТ)
    результат = dv.rescale(v, -nd)
    if len(результат.coeff) > dv.CAP:
        _value_err("invalid operation: result of round() exceeds the precision")
    return результат


def _b_any(ev, args, kwargs):
    _arity("any", args, 1, 1); _no_kwargs("any", kwargs)
    for x in ops.iter_elements(ev.serotonin, args[0]):
        if ops.truthiness(ev.serotonin, x):
            return True
    return False


def _b_all(ev, args, kwargs):
    _arity("all", args, 1, 1); _no_kwargs("all", kwargs)
    for x in ops.iter_elements(ev.serotonin, args[0]):
        if not ops.truthiness(ev.serotonin, x):
            return False
    return True


def _b_sorted(ev, args, kwargs):
    _arity("sorted", args, 1, 1)
    reverse = False
    for k, val in kwargs.items():
        if k == "reverse":
            reverse = ops.truthiness(ev.serotonin, val)
        else:
            _type_err("sorted() keyword argument %r is restricted" % k)
    items = list(ops.iter_elements(ev.serotonin, args[0]))
    # сортировка вставками: стабильна (как Python), каждое сравнение идёт через ops (под стрессом)
    n = len(items)
    i = 1
    while i < n:
        key = items[i]
        j = i - 1
        while j >= 0:
            shift = ops.lt(ev.serotonin, key, items[j]) if not reverse else ops.gt(ev.serotonin, key, items[j])
            if not shift:
                break
            items[j + 1] = items[j]
            j -= 1
        items[j + 1] = key
        i += 1
    return ops.make_list(ev.serotonin, items)


# ───────── рефлексия (наши, не питоновские) ─────────

def _b_type(ev, args, kwargs):
    _arity("type", args, 1, 1); _no_kwargs("type", kwargs)
    имя = _public_type(args[0])
    # Цена та же, что была у строки: тип не дешевле имени, которое он заменил. Считаем по
    # длине имени, хотя объект уже существует — платится обращение, а не создание.
    ev.serotonin.stress(1)
    ev.serotonin.stress_magnitude(len(имя), _ИМЯ_БИТ)
    ev.serotonin.stress(len(имя))
    return _тип(args[0])


def _b_id(ev, args, kwargs):
    """Виртуальный идентификатор: порядковый номер вместо адреса в памяти.

    Адрес наружу не отдаётся сознательно — он и недетерминирован, и рассказывает о раскладке
    памяти хоста. Вместо него каждому впервые увиденному объекту выдаётся следующий номер по
    порядку.

    ИЗВЕСТНОЕ ОГРАНИЧЕНИЕ. Карта `_id_map` держит только адрес-ключ, но НЕ ссылку на сам
    объект. Значит теоретически возможно так: временное значение умерло, CPython переиспользовал
    его адрес под новое — и два разных значения получают ОДИН виртуальный номер. Воспроизвести
    это не удалось (пятьдесят временных объектов подряд дали пятьдесят разных номеров: между
    ними интерпретатор успевает поработать и адреса не переиспользуются). То есть сегодняшняя
    гарантия уникальности держится на поведении аллокатора CPython, а не на конструкции.
    Если это когда-нибудь станет важно — лечится удержанием ссылки на объект в карте, ценой
    того, что объекты доживут до конца прогона."""
    _arity("id", args, 1, 1); _no_kwargs("id", kwargs)
    v = args[0]
    key = id(v)
    seq = ev._id_map.get(key)
    if seq is None:
        seq = ev._id_next
        ev._id_map[key] = seq
        ev._id_next += 1
    ev.serotonin.stress(1)
    return seq


def _isinstance_check(ev, тип_значения, spec):
    ev.serotonin.stress(1)                                  # рекурсивно: стресс за каждую проверку
    if types_mod.это_тип(spec):
        # Наследования нет по построению: классов в языке нет, наследовать нечему. Значит
        # `isinstance` — это ровно «тип совпал», и это полное описание, а не упрощение.
        return тип_значения == spec
    if type(spec) is tuple:
        # Кортеж оставлен: `isinstance(x, (int, str))` законен и в Python.
        for s in spec:
            if _isinstance_check(ev, тип_значения, s):
                return True
        return False
    if isinstance(spec, str):
        # ⚠ Строковая форма УБРАНА совсем, а не оставлена рядом с новой. Две формы одного и
        # того же означают, что кто-то напишет старую, а промпт покажет новую, и это
        # разъедется молча. Отказ прямо называет замену.
        raise TyphonError(
            ErrorKind.PYTHON_MISMATCH,
            "isinstance takes a TYPE, not a string: write `isinstance(x, %s)` instead of "
            "`isinstance(x, %r)`. Types are ordinary values here, as in Python. %s"
            % (spec if spec.isidentifier() else "int", spec, _ЭТО_НЕ_PYTHON),
            None, mismatch="type-as-string")
    _type_err("isinstance() arg 2 must be a type or tuple of types")


def _b_isinstance(ev, args, kwargs):
    _arity("isinstance", args, 2, 2); _no_kwargs("isinstance", kwargs)
    return _isinstance_check(ev, _тип(args[0]), args[1])


# ───────── хэш: СВОЙ детерминированный, серотонин-безопасный ─────────
# Аккумулятор маскируется по фикс-ширине (64 бита) КАЖДЫЙ шаг — длинный int не разрастается.
# Стресс за каждый шаг (символ/64-битный кусок/цифру). Питоновский hash() (рандомизирован) не зовём.

_HMASK = (1 << 64) - 1
_HPRIME = 1099511628211


def _mix(h, x):
    return ((h * _HPRIME) ^ (x & _HMASK)) & _HMASK


def _hash_int(ev, n):
    neg = n < 0
    m = -n if neg else n
    if m == 0:
        ev.serotonin.stress(1)
        return 0
    # Раньше было `m >>= 64` в цикле — это O(разрядов²) (каждый сдвиг копирует убывающее число).
    # Теперь один проход to_bytes (линейно), затем 64-битными кусками; значения хэша те же
    # (младшие 64 бита первыми, аккумулятор маскируется в _mix).
    nbytes = (m.bit_length() + 7) // 8
    ev.serotonin.stress(1)
    ev.serotonin.stress_magnitude(m, _РАЗРЯДЫ_БИТ)   # гейт по САМОМУ числу
    ev.serotonin.stress(m.bit_length())              # величина битами, без арифметики
    data = m.to_bytes(nbytes, "little")
    h = 0
    i = 0
    L = len(data)
    while i < L:
        ev.serotonin.stress(1)
        h = _mix(h, int.from_bytes(data[i:i + 8], "little"))
        i += 8
    if neg:
        h = (h ^ _HMASK) & _HMASK
    return h


_HASH_NAN = 0x7FED_BEEF          # все NaN хэшируются одинаково: сравнить их всё равно нельзя
_HASH_INF = 0x7FED_1F1F
_HASH_BYTES_NS = 0x51ED_2701     # у байтов своё пространство, чтобы b'a' и 'a' не сталкивались


def _numeric_ratio(ev, v):
    """Точная несократимая дробь (числитель, знаменатель) для числового значения.

    Ключ к согласованности хэша с равенством. Наше равенство числовое и сквозь типы:
    `1 == 1.0 == True == Decimal('1')`, а `2.5 == Decimal('2.5')`. Значит хэш обязан
    зависеть от ЗНАЧЕНИЯ, а не от типа — иначе равные значения получают разные хэши, и
    ломается единственное свойство, которое от хэша вообще требуется.

    Дробь берётся ТОЧНАЯ, а не приближённая, и в этом суть: `0.1` (float) и `Decimal('0.1')`
    в Typhon НЕ равны, потому что двоичная дробь `0.1` — это не одна десятая, — и их дроби
    честно различаются. Совпадать с питоновскими ЗНАЧЕНИЯМИ хэша при этом не требуется и не
    ставится целью (Typhon.md, раздел «Язык», «Отличия от Python»): требуется
    лишь «равные значения — равный хэш».

    Возвращает None для нечисловых значений."""
    t = type(v)
    if t is bool:
        return (1 if v else 0), 1
    if t is int:
        return v, 1
    if t is float:
        if v != v:                                   # NaN
            return None
        if v in (float("inf"), float("-inf")):
            return None
        return v.as_integer_ratio()                  # точная дробь, без потерь
    if t is Dec:
        if v.kind != "fin":                          # бесконечности и NaN — отдельно
            return None
        digits = 0
        for d in v.coeff:
            ev.serotonin.stress(1)                   # платим за каждую цифру мантиссы
            digits = digits * 10 + d
        exp = v.exp if isinstance(v.exp, int) else 0
        # Порядок десятичной степени оплачивается ДО её построения: сама оценка не должна
        # стать бомбой, у Decimal экспонента ничем не ограничена.
        #
        # Заряд идёт КВАДРАТОМ размера будущего числа, тем же `stress_square`, что и у
        # оператора `**` (ops.power). Это не перестраховка, а исправление собственной ошибки:
        # линейный заряд `abs(exp) // 8`, стоявший здесь раньше, открывал дешёвый путь к
        # дорогой работе. Замерено: `10 ** 4000000` выгорал мгновенно, а
        # `hash(Decimal('1E+4000000'))` проходил за 2.37 млн стресса и 1.4 секунды работы,
        # причём отношение ухудшалось с ростом показателя (1.67 → 1.00 → 0.65 млн стресса
        # на секунду). То есть через хэш открывался обход того самого гейта, который язык
        # ставит на возведение в степень. Теперь оба пути стоят одинаково.
        est_bits = 4 * (len(v.coeff) + abs(exp))     # ~разрядов в 10**exp с запасом (log2(10)<4)
        stress_square(ev.serotonin, est_bits)
        if exp >= 0:
            числитель, знаменатель = digits * (10 ** exp), 1
        else:
            числитель, знаменатель = digits, 10 ** (-exp)
        if v.sign:
            числитель = -числитель
        return числитель, знаменатель
    return None


def _hash_ratio(ev, числитель, знаменатель):
    """Хэш точной дроби. Приводится к несократимому виду, поэтому 25/10 и 5/2 дают одно
    и то же — а это ровно случай `Decimal('2.5')` и `2.5`."""
    if знаменатель != 1:
        # Гейт на ОБА числа дроби, до всякой арифметики над ними.
        ev.serotonin.stress(1)
        ev.serotonin.stress_magnitude(abs(числитель), _РАЗРЯДЫ_БИТ)
        ev.serotonin.stress_magnitude(знаменатель, _РАЗРЯДЫ_БИТ)
        ev.serotonin.stress(знаменатель.bit_length())
        общий = _gcd(abs(числитель), знаменатель)
        if общий > 1:
            числитель //= общий
            знаменатель //= общий
    h = _hash_int(ev, числитель)
    if знаменатель != 1:
        h = _mix(h, _hash_int(ev, знаменатель))
    return h


def _gcd(a, b):
    while b:
        a, b = b, a % b
    return a


def _hash_value(ev, v):
    ev.serotonin.stress(1)
    if v is None:
        return 0
    t = type(v)
    # ЧИСЛА — по значению, а не по типу. До этой правки `int` шёл через _hash_int, а `float`
    # через биты IEEE754, отчего hash(1) != hash(1.0) при истинном 1 == 1.0. Инвариант
    # «равные значения — равный хэш», обещанный в Typhon.md (раздел «Язык», «Отличия от
    # Python»), был нарушен.
    if t is Dec and v.is_snan():
        _type_err("Cannot hash a signaling NaN value")        # текст Python
    if t is bool or t is int or t is float or t is Dec:
        дробь = _numeric_ratio(ev, v)
        if дробь is None:                            # NaN и бесконечности
            if t is float:
                return _HASH_NAN if v != v else _mix(_HASH_INF, 1 if v > 0 else 0)
            if v.kind in ("nan", "snan"):
                return _HASH_NAN
            return _mix(_HASH_INF, 0 if v.sign else 1)
        return _hash_ratio(ev, дробь[0], дробь[1])
    if t is str:
        h = 0
        for ch in v:
            ev.serotonin.stress(1)
            h = _mix(h, ord(ch))
        return h
    if t is bytes:
        # Байты допустимы ключом словаря и элементом множества (см. ops._KEY_SCALARS),
        # поэтому обязаны быть хэшируемы: иначе `{b'x': 1}` работает, а `hash(b'x')` — нет.
        h = _HASH_BYTES_NS
        for b in v:
            ev.serotonin.stress(1)
            h = _mix(h, b)
        return h
    if t is tuple:
        h = 0
        for x in v:
            ev.serotonin.stress(1)
            h = _mix(h, _hash_value(ev, x))
        return h
    _type_err("unhashable type: '%s'" % ops.type_name(v))


def _b_hash(ev, args, kwargs):
    _arity("hash", args, 1, 1); _no_kwargs("hash", kwargs)
    return _hash_value(ev, args[0])


# ───────── завершение / вложенный запуск ─────────

def _b_exit(ev, args, kwargs):
    _arity("exit", args, 0, 1); _no_kwargs("exit", kwargs)
    ev.serotonin.stress(1)
    from ..evaluator import _Exit                       # лениво — иначе круговой импорт
    raise _Exit(args[0] if args else None)


def _run_nested(ev, code, name):
    if not isinstance(code, str):
        _type_err("%s() arg 1 must be a string" % name)
    try:
        module = parse(ev.serotonin, tokenize(ev.serotonin, code))    # стресс за каждый символ кода — в лексере/парсере
    except TyphonError as ошибка:
        if ошибка.kind == ErrorKind.BURNOUT:
            raise
        # Обе строки: строку вызова впереди поставит инструкция скрипта, строка внутри
        # переданного текста — после (общий вид с TyphonHeavy):
        # `line 2: in the code passed to eval(), line 1: invalid syntax`.
        raise TyphonError(ошибка.kind, "in the code passed to %s(), %s" % (name, ошибка.message),
                          None, mismatch=ошибка.mismatch, debug=ошибка.debug)
    result = None
    ev.вложенный_прогон += 1                            # строку ошибке даст инструкция скрипта
    try:
        for stmt in module.body:                        # то же серотонин, те же имена, та же глубина
            value = ev._exec(stmt)
            result = value if isinstance(stmt, ast.ExprStmt) else None
    finally:
        ev.вложенный_прогон -= 1
    return result


def _b_eval(ev, args, kwargs):
    _arity("eval", args, 1, 1); _no_kwargs("eval", kwargs)
    return _run_nested(ev, args[0], "eval")


def _b_exec(ev, args, kwargs):
    _arity("exec", args, 1, 1); _no_kwargs("exec", kwargs)
    _run_nested(ev, args[0], "exec")
    return None


# ───────── ленивые последовательности ─────────

def _b_range(ev, args, kwargs):
    _arity("range", args, 1, 3); _no_kwargs("range", kwargs)
    for a in args:
        if not _is_int(a):
            _type_err("'float' object cannot be interpreted as an integer")
    if len(args) == 1:
        start, stop, step = 0, int(args[0]), 1
    elif len(args) == 2:
        start, stop, step = int(args[0]), int(args[1]), 1
    else:
        start, stop, step = int(args[0]), int(args[1]), int(args[2])
        if step == 0:
            _value_err("range() arg 3 must not be zero")
    ev.serotonin.stress(1)                              # создание дёшево — это рецепт, не данные
    return _lazy.make_range(start, stop, step)


def _b_enumerate(ev, args, kwargs):
    _arity("enumerate", args, 1, 2); _no_kwargs("enumerate", kwargs)
    start = 0
    if len(args) == 2:
        if not _is_int(args[1]):
            _type_err("enumerate() start must be an integer")
        start = int(args[1])
    ev.serotonin.stress(1)
    return _lazy.make_enumerate(args[0], start)    # перечисляемость источника проверится при обходе


def _b_zip(ev, args, kwargs):
    _no_kwargs("zip", kwargs)
    ev.serotonin.stress(1)
    return _lazy.make_zip(tuple(args))             # 0+ источников; проверка — при обходе


def _b_reversed(ev, args, kwargs):
    _arity("reversed", args, 1, 1); _no_kwargs("reversed", kwargs)
    ev.serotonin.stress(1)
    return _lazy.make_reversed(args[0])            # источник материализуется при обходе


# ───────── реестр и единый вызов ─────────

# ════════════════════════════ ИНВАРИАНТ ОТКРЫТИЯ (см. тест-сторож) ════════════════════════════
# Всё в этом реестре встроек — ГОСТЕДОСТУПНО (чужой код это зовёт). Каждая встройка ОБЯЗАНА списывать
# серотонин САМА: ≥1 на входе, ДО работы и ДО выделения памяти, пропорционально объёму; расчёт — не дыра.
# НЕ полагайся на заряд эвалюатора — будущая правка может его убрать. МАШИННЫЙ СТОРОЖ:
# tests/correctness/test_guardrail.py зовёт каждую встройку на голодном Serotonin(1) и требует
# выгорания; добавил встройку → добавь ей сэмпл в стороже (иначе тест упадёт).
# ═══════════════════════════════════════════════════════════════════════════════════════════════
_REGISTRY = {
    "print": _b_print,
    "len": _b_len, "str": _b_str, "repr": _b_repr, "int": _b_int, "float": _b_float,
    "bytes": _b_bytes,
    "Decimal": _b_decimal,
    "bool": _b_bool, "chr": _b_chr, "ord": _b_ord, "hex": _b_hex, "oct": _b_oct, "bin": _b_bin,
    "list": _b_list, "tuple": _b_tuple, "dict": _b_dict, "abs": _b_abs, "pow": _b_pow,
    "set": _b_set,
    "divmod": _b_divmod, "min": _b_min, "max": _b_max, "sum": _b_sum, "round": _b_round,
    "any": _b_any, "all": _b_all, "sorted": _b_sorted, "type": _b_type, "id": _b_id,
    "isinstance": _b_isinstance, "hash": _b_hash, "exit": _b_exit, "quit": _b_exit,
    "eval": _b_eval, "exec": _b_exec,
    "range": _b_range, "enumerate": _b_enumerate, "zip": _b_zip, "reversed": _b_reversed,
}


def is_builtin(name):
    return name in _REGISTRY


# ───────── статические методы типов (Фаза 2, под-шаг 2: float.fromhex, dict.fromkeys; позже str/bytes.maketrans) ─────────
# В Python это статики/классметоды типа: float.fromhex(...), dict.fromkeys(...). Имя типа НЕ
# материализуется как значение (str(5) зовётся по имени); статик зовётся как ТипИмя.attr(...) —
# эвалюатор ловит этот паттерн в _call_method и идёт сюда. Каждый impl списывает сам (сторож проверяет).

def _st_float_fromhex(ev, args, kwargs):
    _arity("float.fromhex", args, 1, 1); _no_kwargs("float.fromhex", kwargs)
    s = args[0]
    if not isinstance(s, str):
        _type_err("fromhex() argument must be str")
    ev.serotonin.stress(1)
    ev.serotonin.stress_magnitude(len(s), _ДЛИНА_БИТ)
    ev.serotonin.stress(len(s))
    try:
        return float.fromhex(s)
    except ValueError:
        _value_err("invalid hexadecimal floating-point string")


def _st_dict_fromkeys(ev, args, kwargs):
    _arity("dict.fromkeys", args, 1, 2); _no_kwargs("dict.fromkeys", kwargs)
    value = args[1] if len(args) == 2 else None
    pairs = [(k, value) for k in ops.iter_elements(ev.serotonin, args[0])]   # заряд за обход
    return ops.make_dict(ev.serotonin, pairs)                               # дедуп+валидация ключей+заряд


def _st_str_maketrans(ev, args, kwargs):
    _arity("str.maketrans", args, 1, 3); _no_kwargs("str.maketrans", kwargs)
    s = ev.serotonin
    if len(args) == 1:
        from ..values import DANGER_dictionary as ddict
        d = args[0]
        if not isinstance(d, ddict.TyphonDict):
            _type_err("if you give only one argument to maketrans it must be a dict")
        pairs = ddict.iter_pairs(d)                       # списывает ∝ размеру
        s.stress(1)
        s.stress_magnitude(len(pairs), _ДЛИНА_БИТ)
        s.stress(len(pairs))
        pydict = {}
        for k, v in pairs:
            pydict[k] = v
        try:
            table = str.maketrans(pydict)
        except (ValueError, TypeError):
            _value_err("keys in translate table must be strings or integers")
    else:
        x, y = args[0], args[1]
        if not isinstance(x, str) or not isinstance(y, str) or (len(args) == 3 and not isinstance(args[2], str)):
            _type_err("maketrans() arguments must be str")
        if len(x) != len(y):
            _value_err("the first two maketrans arguments must have equal length")
        z = args[2] if len(args) == 3 else ""
        s.stress(1)
        s.stress_magnitude(len(x), _ДЛИНА_БИТ)
        s.stress_magnitude(len(z), _ДЛИНА_БИТ)
        s.stress(len(x))
        s.stress(len(z))
        table = str.maketrans(x, y, z) if len(args) == 3 else str.maketrans(x, y)
    return ops.make_dict(s, list(table.items()))          # Python dict {int: int|str|None} → TyphonDict


def _st_bytes_maketrans(ev, args, kwargs):
    _arity("bytes.maketrans", args, 2, 2); _no_kwargs("bytes.maketrans", kwargs)
    frm, to = args[0], args[1]
    if not isinstance(frm, bytes) or not isinstance(to, bytes):
        _type_err("maketrans() arguments must be bytes")
    if len(frm) != len(to):
        _value_err("maketrans arguments must have same length")
    ev.serotonin.stress(1)
    ev.serotonin.stress_magnitude(len(frm), _ДЛИНА_БИТ)
    ev.serotonin.stress(256)                             # таблица перекодировки
    ev.serotonin.stress(len(frm))                # результат — таблица из 256 байт
    return bytes.maketrans(frm, to)


# ИНВАРИАНТ ОТКРЫТИЯ (см. баннер над _REGISTRY): статики тоже гостедоступны и тоже ОБЯЗАНЫ списывать сами;
# сторож проверяет и их (поверхность статиков). Добавил статик → добавь ему сэмпл в test_guardrail.py.
_STATICS = {
    "float": {"fromhex": _st_float_fromhex},
    "dict": {"fromkeys": _st_dict_fromkeys},
    "str": {"maketrans": _st_str_maketrans},
    "bytes": {"maketrans": _st_bytes_maketrans},
}


def has_statics(typename):
    return typename in _STATICS


def static_lookup(typename, attr):
    table = _STATICS.get(typename)
    return table.get(attr) if table is not None else None


def call_static(ev, typename, attr, args, kwargs):
    """Вызов статика типа: базовый стресс (дисп+аргументы, как в call), потом impl (он списывает и сам)."""
    ev.serotonin.stress(1)
    ev.serotonin.stress_magnitude(len(args), _АРГУМЕНТЫ_БИТ)
    ev.serotonin.stress_magnitude(len(kwargs), _АРГУМЕНТЫ_БИТ)
    ev.serotonin.stress(len(args))
    ev.serotonin.stress(len(kwargs))
    return _STATICS[typename][attr](ev, args, kwargs)


# Модули-пространства имён, доступные в языке БЕЗ import (как встроенные имена).
# Имя резолвится в значение-модуль, на котором зовут методы: tre.search(...), tre.compile(...) и т.д.
# `probe` сюда НЕ входит — он гейтится флагом config.EXPOSE_PROBE (по умолчанию выключен), см. is_module/get_module.
_MODULES = {"tre": _regex_api.RE_MODULE, "math": _math_api.MATH_MODULE}

def is_module(name):
    if name in _MODULES:
        return True
    return name == "probe" and config.EXPOSE_PROBE      # леса: только при включённом флаге (тесты)


def get_module(name):
    if name == "probe" and config.EXPOSE_PROBE:
        return _probe_api.PROBE
    return _MODULES.get(name)


def call(ev, name, args, kwargs):
    """Единый вход: базовый стресс-на-опасность (>=1) + по единице за аргумент, потом диспетчер."""
    ev.serotonin.stress(1)
    ev.serotonin.stress_magnitude(len(args), _АРГУМЕНТЫ_БИТ)
    ev.serotonin.stress_magnitude(len(kwargs), _АРГУМЕНТЫ_БИТ)
    ev.serotonin.stress(len(args))
    ev.serotonin.stress(len(kwargs))
    return _REGISTRY[name](ev, args, kwargs)
