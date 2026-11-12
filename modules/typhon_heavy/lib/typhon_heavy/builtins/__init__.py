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
zip, reversed (ленивые — стресс поэлементно при обходе). print оплачивается квадратом
накопленного объёма вывода (см. _b_print).
"""

import struct

from ..errors import TyphonError, ErrorKind
from ..serotonin import stress_square
from .. import errors as _errors
from ..values import DANGER_ops as ops
from .. import config
from ..values import DANGER_render as render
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
        _type_err("%s() takes %s argument(s) (%d given)" % (name, want, n))


def _no_kwargs(name, kwargs):
    if kwargs:
        _type_err("%s() takes no keyword arguments" % name)


def _is_int(v):
    return isinstance(v, int)          # bool — подтип int (как в Python: hex(True)=='0x1')


# ⚠ ЕДИНЫЙ ИСТОЧНИК имён типов: строится ПЕРЕБОРОМ образцов через `_public_type`, а не
# переписыванием списка руками.
#
# Соседи собрали свой список по встройкам-преобразованиям — и `none` с `decimal` в него не
# попали: они возвращаются `type()`, но встройками не являются. Два разных источника имён, взят
# один. У меня список был полон, но написан РУКАМИ — то есть следующее имя типа попало бы в ту
# же щель.
#
# Здесь щели нет по построению: если тип добавили в язык и вписали в `_public_type`, он окажется
# и тут. А если не вписали — `_public_type` упадёт на первом же прогоне (см. её докстринг).
def имена_типов():
    """Все имена типов, какие возвращает `type()`.

    ⚠ Читается из `_public_type` — той самой функции, что отвечает на `type(x)`, — но НЕ
    только по литералам `return "имя"`.

    Ленивые последовательности возвращаются оттуда строкой `return v.kind`: имя вычисляется, и
    в исходнике его не видно. Собрав список одними литералами, я получил пятнадцать имён
    вместо девятнадцати — `range`, `enumerate`, `zip`, `reversed` выпали, и `type([1])`
    возвращал тип, а `range` в позиции значения давал отказ.

    Это ровно та ошибка, о которой предупреждало ТЗ, только в другом обличье: у соседей список
    собирался по встройкам, у меня — по литералам. **Оба раза источник был один, а имён два.**

    Поэтому вычисляемые имена дописываются явно, из того же модуля, где живут: `LazySeq.kind`
    принимает ровно эти четыре значения.
    """
    import inspect
    import re

    from ..values import DANGER_lazy as _lazy
    исходник = inspect.getsource(_public_type)
    из_литералов = set(re.findall(r'return "(\w+)"', исходник))
    # ⚠ Имена ленивых берутся из ИХ модуля, а не переписываются сюда: добавят пятый вид —
    # он окажется здесь сам.
    return frozenset(из_литералов | set(_lazy.ВИДЫ))


def _public_type(v):
    """Имя типа строкой для type()/isinstance() (наша английская схема; ops.type_name — для ошибок).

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
    # ⚠ Файл скрипта и модули `os`: имя — ВЫЧИСЛЕННОЕ, не литерал. `имена_типов` собирает
    # литералы `return "..."` этой функции в имена, доступные скрипту как типы; `TextIOWrapper`
    # и `module` такими именами быть не должны — их нет у Python без `import io`.
    from ..values import DANGER_files as _files_api
    имя_файлового = _files_api.type_name(v)
    if имя_файлового is not None:
        return имя_файлового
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
    # ⚠ ОБЪЕКТЫ ПАКЕТОВ. Их не вписали сюда, когда заводили, и `type(т)` падал ВНУТРЕННЕЙ
    # ошибкой: скрипт писал законную форму и получал сообщение, адресованное нам, а не ему.
    #
    # У соседнего дерева объектов пакетов нет, поэтому и дефекта быть не могло — нашли его на
    # нашем.
    #
    # Имя берётся ИЗ ФАСАДА, то есть из чужого кода, и проверяется как данные — см.
    # `тип_пакета`.
    # ⚠ ТИП ТИПА. `type(int)` в Python возвращает `<class 'type'>`, и скрипт вправе это
    # написать. Не вписав сюда, мы отдавали ему «ошибка библиотеки, а не входных данных» —
    # то есть внутреннюю ошибку на законную форму. Та же ошибка, что была с объектами пакетов.
    from ..values import DANGER_types as _типы
    if _типы.это_тип(v):
        return "type"

    # ⚠ В ЯЗЫКЕ объект пакета представлен ХЭНДЛОМ, а не самим объектом. Проверка
    # `isinstance(v, TyphonCustomType)` не сработала бы никогда — ровно та же ошибка, что
    # была при возврате объектов наружу.
    #
    # Имя типа хранит сам хэндл: реестр записал его при выдаче.
    from ..values import DANGER_handles as _handles
    if _handles.is_handle(v):
        return v._видимое          # 0.11.0: видимое имя; тип-значение — `_тип_значения`

    # Громкий структурный сигнал о такой ошибке даёт не вид ошибки, а тест сверки наборов
    # типов между `_public_type` и `ops.type_name`: дисциплину держит структура, а не память.
    raise TyphonError(
        ErrorKind.TYPE,
        "internal error", None,
        debug="тип значения не зарегистрирован в _public_type: ошибка библиотеки")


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
    if type(v) is ops._ХЭНДЛ:
        return ops._протокол().длина(ev.serotonin, v)   # `@typhon_len` (0.10.0)
    _type_err("object of type '%s' has no len()" % ops.type_name(v))


def _b_str(ev, args, kwargs):
    _arity("str", args, 0, 1); _no_kwargs("str", kwargs)
    if not args:
        ev.serotonin.stress(1); return ""
    return render.to_text(ev.serotonin, args[0])


def _b_print(ev, args, kwargs):
    """`print` — наблюдение за долгой работой, а не отладка.

    ⚠ Печатает ТОЧЕЧНО, а не всё подряд: цена накопительная, и вывод в цикле на десять тысяч
    оборотов съест заметную часть запаса. Это сказано и в промпте языка.

    Поддержаны `sep` и `end`: их пишут инстинктивно, и отсутствие удивляло бы. Всё остальное
    из питоновского `print` (`file`, `flush`) не имеет здесь смысла — потока на выбор нет.
    """
    from ..values import DANGER_render as _render

    sep = kwargs.pop("sep", " ")
    end = kwargs.pop("end", "\n")
    # ⚠ `print(..., file=f)` при файлах скрипта — рецепт, а не «неверный аргумент»: файл у
    # скрипта есть, и автор, знающий Python, напишет именно так. Без флага текст прежний.
    if "file" in kwargs and getattr(ev, "script_fs", None) is not None:
        raise _errors.TyphonError(
            _errors.ErrorKind.PYTHON_MISMATCH,
            "print(file=...) is not available here; write to the file with "
            "f.write(text + '\\n')", None, mismatch="print-file")
    if kwargs:
        raise _errors.TyphonError(
            _errors.ErrorKind.TYPE,
            "%s is an invalid keyword argument for print()" % ", ".join(sorted(kwargs)),
            None)
    for имя, значение in (("sep", sep), ("end", end)):
        if not isinstance(значение, str):
            raise _errors.TyphonError(_errors.ErrorKind.TYPE,
                                      "%s must be str" % имя, None)

    ev.serotonin.stress(1)                       # факт вызова — до всего
    куски = [_render.to_text(ev.serotonin, а) for а in args]
    текст = sep.join(куски) + end
    ev.emit_output(текст)
    return None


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
            _type_err("int() base must be an integer")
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
        # ⚠ Раньше Decimal сюда не доходил и получал питоновский текст «…or a real number,
        # not 'Decimal'» — неправду: у Python `int(Decimal('2.5'))` — 2. Ошибка выглядела
        # питоновской и уверяла, что так нельзя. Усечение к нулю, цена — в `to_int`.
        ev.serotonin.stress(1)
        return dv.to_int(v)
    if type(v) is ops._ХЭНДЛ:
        r = ops._протокол().число(ev.serotonin, v, "int")    # `@typhon_int` (0.10.0)
        if r is not None:
            return r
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
        ev.serotonin.stress(1)
        return dv.to_float(v)                      # как у Python; было — ложное «not 'Decimal'»
    if type(v) is ops._ХЭНДЛ:
        r = ops._протокол().число(ev.serotonin, v, "float")  # `@typhon_float` (0.10.0)
        if r is not None:
            return r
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
    return ops.truthiness(ev.serotonin, args[0], ev.registry)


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
        _type_err("%s() argument must be an integer" % name)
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
            _value_err("dictionary update sequence element has length other than 2")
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
        # ⚠ Через `abs_`, а не «минус, если отрицательно»: у Python `abs` — операция, и
        # sNaN в ней сигналит. Прежний путь возвращал sNaN как есть, молча.
        ev.serotonin.stress(1)
        return dv.abs_(v)
    if type(v) is ops._ХЭНДЛ:
        return ops._протокол().унарный(ev.serotonin, "abs", v)   # `@typhon_unary("abs")`
    _type_err("bad operand type for abs(): '%s'" % ops.type_name(v))


def _b_pow(ev, args, kwargs):
    _arity("pow", args, 2, 3); _no_kwargs("pow", kwargs)
    if len(args) == 2:
        return ops.power(ev.serotonin, args[0], args[1])
    return ops.power_mod(ev.serotonin, args[0], args[1], args[2])   # pow(a,b,m) — безопасно по модулю


def _b_divmod(ev, args, kwargs):
    _arity("divmod", args, 2, 2); _no_kwargs("divmod", kwargs)
    a, b = args
    виды = {type(a), type(b)}
    if виды == {float, Dec}:
        # у Python отказ называет `divmod()`, а не `//`, на котором divmod устроен у нас
        ops.float_и_decimal("divmod()", "float" if type(a) is float else "decimal",
                            "float" if type(b) is float else "decimal")
    q = ops.floordiv(ev.serotonin, a, b)
    r = ops.mod(ev.serotonin, a, b)
    return ops.make_tuple(ev.serotonin, [q, r])


def _extremum(ev, args, name, want_max):
    _arity(name, args, 1, None)
    if len(args) == 1:
        items = list(ops.iter_elements(ev.serotonin, args[0]))
        if not items:
            _value_err("%s() arg is an empty sequence" % name)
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
        # Через общий `+` (`ops.binary`), а не быстрый путь чисел: `sum(объектов)` идёт через
        # отражённый `+` объекта пакета — ноль слева обрабатывает фасад (0.10.0).
        total = ops.binary(ev.serotonin, "+", total, x)
    return total


def _b_round(ev, args, kwargs):
    _arity("round", args, 1, 2); _no_kwargs("round", kwargs)
    v = args[0]
    nd = args[1] if len(args) == 2 else None
    if nd is not None and (not _is_int(nd) or type(nd) is bool):
        _type_err("round() ndigits must be an integer")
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
        # ⚠ Раньше — питоновский текст «doesn't define __round__», то есть неправда: у Python
        # Decimal округляется. Без `ndigits` — целое, с ним — Decimal, половина к чётному.
        ev.serotonin.stress(1)
        return dv.round_to_int(v) if nd is None else dv.round_places(v, int(nd))
    _type_err("type %s doesn't define __round__ method" % ops.type_name(v))


def _b_any(ev, args, kwargs):
    _arity("any", args, 1, 1); _no_kwargs("any", kwargs)
    for x in ops.iter_elements(ev.serotonin, args[0]):
        if ops.truthiness(ev.serotonin, x, ev.registry):
            return True
    return False


def _b_all(ev, args, kwargs):
    _arity("all", args, 1, 1); _no_kwargs("all", kwargs)
    for x in ops.iter_elements(ev.serotonin, args[0]):
        if not ops.truthiness(ev.serotonin, x, ev.registry):
            return False
    return True


def _b_sorted(ev, args, kwargs):
    _arity("sorted", args, 1, 1)
    reverse = False
    for k, val in kwargs.items():
        if k == "reverse":
            reverse = ops.truthiness(ev.serotonin, val, ev.registry)
        else:
            _type_err("%r is an invalid keyword argument for sorted()" % k)
    items = list(ops.iter_elements(ev.serotonin, args[0]))
    # ⚠ Та же сортировка, что у `list.sort` (`DANGER_methods._merge_sort`): устойчивая, каждое
    # сравнение оплачено до выполнения, расход не зависит от версии Python. Было — вставками:
    # результат тот же, но сравнений квадратично, и `sorted()` стоил на 2000 элементах в 33 раза
    # дороже `list.sort()`.
    #
    # `reverse=True` у Python — устойчивая сортировка в обратном порядке: равные сохраняют
    # исходный порядок. Это ровно «развернуть, отсортировать по возрастанию, развернуть».
    from ..values import DANGER_methods as _methods
    if reverse:
        ev.serotonin.stress(1)
        ev.serotonin.stress(len(items))                  # разворот входа — до работы
        items.reverse()
    items = _methods._merge_sort(ev.serotonin, items)
    if reverse:
        ev.serotonin.stress(1)
        ev.serotonin.stress(len(items))                  # разворот результата — до работы
        items.reverse()
    return ops.make_list(ev.serotonin, items)


# ───────── рефлексия (наши, не питоновские) ─────────

def _b_type(ev, args, kwargs):
    """Тип значения — ТИПОМ, а не строкой.

    ⚠ Цена сохранена прежней, включая списание по длине имени. Тип — одиночка, создавать его
    не надо, но обращение платит как за любое значение; сняв плату по длине, мы сделали бы тип
    ДЕШЕВЛЕ строки, которую он заменил, а это неверная сторона.
    """
    # ⚠ Проверка арности ПЕРВОЙ, до обращения к args[0].
    #
    # Переписывая эту встройку, я её потерял — и `type()` без аргументов падал `IndexError`,
    # то есть внутренней ошибкой интерпретатора наружу. Поймал перебор, который
    # зовёт встройки с неверным числом аргументов; глазами это не увиделось бы.
    _arity("type", args, 1, 1); _no_kwargs("type", kwargs)
    тип = _тип_значения(ev, args[0])
    from ..values import DANGER_types as _типы
    name = _типы.имя_типа(тип)
    ev.serotonin.stress(1)
    ev.serotonin.stress_magnitude(len(name), _ИМЯ_БИТ)
    ev.serotonin.stress(len(name))
    return тип


def _тип_значения(ev, v):
    """Тип-значение для `type(v)` и `isinstance(v, …)`.

    ⚠ 0.11.0: объект пакета — тип по КЛЮЧУ реестра («фасад/класс»), с видимым текстом
    (`PIL.Image.Image`, `Font`, у модуля `module`). Два фасада с `Font` — два разных типа."""
    from ..values import DANGER_types as _типы
    from ..values import DANGER_handles as _handles
    if _handles.is_handle(v):
        реестр = getattr(ev, "type_registry", None)
        текст = (реестр.полное_имя(v._type_name) if реестр is not None
                 else v._видимое)
        return _типы.тип_пакета(v._type_name, текст)
    return _типы.тип_по_имени(_public_type(v))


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
    """Совпадает ли тип. Второй аргумент — ТИП или кортеж типов.

    ⚠ Строковая форма УБРАНА СОВСЕМ, а не оставлена рядом. Две формы одного и того же
    означают, что кто-то напишет старую, промпт покажет новую, и это разъедется молча.
    """
    from ..values import DANGER_types as _типы
    ev.serotonin.stress(1)                                  # рекурсивно: стресс за каждую проверку
    if _типы.это_тип(spec):
        # Одиночки: сравнение сводится к тождеству.
        return тип_значения is spec
    if type(spec) is tuple:
        for s in spec:
            if _isinstance_check(ev, тип_значения, s):
                return True
        return False
    if isinstance(spec, str):
        # ⚠ Отдельный отказ с рецептом: старую форму пишущий мог видеть в примерах или
        # запомнить. Признак `type-as-string` — тот же, что у соседей.
        from ..errors import ErrorKind as _Вид
        from ..errors import TyphonError as _Ошибка
        from ..lang.parser import ПРИПИСКА as _Приписка
        raise _Ошибка(
            _Вид.PYTHON_MISMATCH,
            "isinstance takes a TYPE, not a string: write `isinstance(x, %s)` instead of "
            "`isinstance(x, '%s')`. Types are ordinary values. %s"
            % (spec, spec, _Приписка), None, mismatch="type-as-string")
    _type_err("isinstance() arg 2 must be a type or a tuple of types")


def _b_isinstance(ev, args, kwargs):
    _arity("isinstance", args, 2, 2); _no_kwargs("isinstance", kwargs)
    return _isinstance_check(ev, _тип_значения(ev, args[0]), args[1])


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
    if t is bool or t is int or t is float or t is Dec:
        дробь = _numeric_ratio(ev, v)
        if дробь is None:                            # NaN и бесконечности
            if t is float:
                return _HASH_NAN if v != v else _mix(_HASH_INF, 1 if v > 0 else 0)
            if v.kind == "snan":
                _type_err("Cannot hash a signaling NaN value")    # как у Python, см. `_dec_hash`
            if v.kind == "nan":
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
        module = parse(ev.serotonin, tokenize(ev.serotonin, code),
                       allow_del=ev.allow_del)    # стресс за каждый символ кода — в лексере/парсере
    except TyphonError as ошибка:
        # ⚠ Строка ошибки разбора здесь — строка АРГУМЕНТА, а не скрипта: «line 1:» при
        # `eval` на пятой строке скрипта уводит искать не там. Называем, чья это строка, а
        # строку скрипта поставит инструкция с вызовом.
        if ошибка.position is None:
            raise
        raise TyphonError(ошибка.kind, "in the code passed to %s(), %s" % (name, ошибка.message),
                          None, mismatch=ошибка.mismatch, debug=ошибка.debug)
    # ⚠ Функции из вложенного кода кладутся в ТУ ЖЕ таблицу, что и объявленные в скрипте.
    #
    # Без этого `exec("def f(): ...")` разбирался, исполнялся — и функция исчезала: `_exec`
    # для `FuncDef` пустышка, потому что таблица заполняется ДО прохода по операторам.
    # Снаружи это выглядело как «функция f не определена» сразу после её объявления.
    #
    # Таблица одна на прогон, а не на вызов: вложенных функций в языке нет, и класть их
    # некуда больше. Заодно это делает `exec` внутри функции способом объявить подпрограмму —
    # странным, но работающим, и запрещать его отдельно незачем.
    result = None
    ev._вложенный_код += 1                              # строки вложенного кода — не строки скрипта
    try:
        ev._собрать_функции(module.body)                # под счётчиком: так функции помечаются вложенными
        for stmt in module.body:                        # то же серотонин, те же имена, та же глубина
            value = ev._exec(stmt)
            result = value if isinstance(stmt, ast.ExprStmt) else None
    finally:
        ev._вложенный_код -= 1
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
            _type_err("range() arguments must be integers")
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
    # 0.11.1: именованные `iterable=` и `start=`, как в Python (`enumerate(xs, start=1)` —
    # одна из самых частых форм у моделей).
    # Тексты отказов — дословно CPython 3.11–3.13 (сверено запуском).
    if len(args) + len(kwargs) > 2:
        _type_err("enumerate() takes at most 2 arguments (%d given)"
                  % (len(args) + len(kwargs)))
    args = list(args)
    # `iterable` разбирается первым: `enumerate(start=1, iterable=xs)` законно.
    for имя in sorted(kwargs, key=lambda и: и != "iterable"):
        # Имя законно, только если его позиция ещё свободна: `iterable` — первым, `start` —
        # после источника. Иначе CPython называет имя «invalid keyword argument».
        if имя == "iterable" and not args:
            args.append(kwargs[имя])
        elif имя == "start" and len(args) == 1:
            args.append(kwargs[имя])
        else:
            _type_err("'%s' is an invalid keyword argument for enumerate()" % имя)
    _arity("enumerate", args, 1, 2)
    start = 0
    if len(args) == 2:
        if not _is_int(args[1]):
            _type_err("'%s' object cannot be interpreted as an integer" % ops.type_name(args[1]))
        start = int(args[1])
    ev.serotonin.stress(1)
    # ⚠ Перечисляемость проверяется ЗДЕСЬ, при конструировании, а не при обходе.
    #
    # Раньше `enumerate(картинка)` возвращал объект без ошибки, и отказ приходил в цикле —
    # иногда через двадцать строк, а если объект передали дальше, то и в другом месте.
    # Отказ — ДО действия. Проверка дешёвая: смотрим тип, содержимое не
    # трогаем, так что `enumerate(миллион)` не превращается в обход.
    ops.ensure_iterable(ev.serotonin, args[0], "enumerate")
    return _lazy.make_enumerate(args[0], start)


def _b_zip(ev, args, kwargs):
    _no_kwargs("zip", kwargs)
    ev.serotonin.stress(1)
    # `zip()` без аргументов законен — пустая последовательность. Проверяется КАЖДЫЙ
    # источник, и отказ называет его номер: при трёх источниках иначе непонятно, в каком
    # ошибка.
    for номер, источник in enumerate(args, 1):
        ops.ensure_iterable(ev.serotonin, источник, "zip", номер)
    return _lazy.make_zip(tuple(args))


def _b_reversed(ev, args, kwargs):
    _arity("reversed", args, 1, 1); _no_kwargs("reversed", kwargs)
    ev.serotonin.stress(1)
    ops.ensure_iterable(ev.serotonin, args[0], "reversed")
    return _lazy.make_reversed(args[0])


# ───────── реестр и единый вызов ─────────

# ════════════════════════════ ИНВАРИАНТ ОТКРЫТИЯ (см. тест-сторож) ════════════════════════════
# Всё в этом реестре встроек — ГОСТЕДОСТУПНО (чужой код это зовёт). Каждая встройка ОБЯЗАНА списывать
# серотонин САМА: ≥1 на входе, ДО работы и ДО выделения памяти, пропорционально объёму; расчёт — не дыра.
# НЕ полагайся на заряд эвалюатора — будущая правка может его убрать. МАШИННЫЙ СТОРОЖ:
# tests/correctness/test_guardrail.py зовёт каждую встройку на голодном Serotonin(1) и требует
# выгорания; добавил встройку → добавь ей сэмпл в стороже (иначе тест упадёт).
# ═══════════════════════════════════════════════════════════════════════════════════════════════
_REGISTRY = {
    "len": _b_len, "str": _b_str, "repr": _b_repr, "print": _b_print, "int": _b_int, "float": _b_float,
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


# ───────── статические методы типов (Фаза 2, под-шаг 2: float.fromhex, dict.fromkeys) ─────────
# В Python это статики/классметоды типа: float.fromhex(...), dict.fromkeys(...). Имя типа НЕ
# материализуется как значение (str(5) зовётся по имени); статик зовётся как ТипИмя.attr(...) —
# эвалюатор ловит этот паттерн в _call_method и идёт сюда. Каждый impl списывает сам (сторож проверяет).

def _st_float_fromhex(ev, args, kwargs):
    _arity("float.fromhex", args, 1, 1); _no_kwargs("float.fromhex", kwargs)
    s = args[0]
    if not isinstance(s, str):
        _type_err("float.fromhex() argument must be str")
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
            _value_err("string keys in translate table must be of length 1")
    else:
        x, y = args[0], args[1]
        if not isinstance(x, str) or not isinstance(y, str) or (len(args) == 3 and not isinstance(args[2], str)):
            _type_err("maketrans arguments must be strings")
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
        _type_err("a bytes-like object is required")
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
