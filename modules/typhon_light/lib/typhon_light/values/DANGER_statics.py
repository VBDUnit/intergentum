# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Статические операции виртуальных типов: общий источник вызова и интроспекции.

Слой значений принимает серотонин, не интерпретатор. Реализации перенесены из
builtins; прямой, косвенный вызов и описание используют одну таблицу.
"""
from ..errors import TyphonError, ErrorKind
from . import DANGER_ops as ops
from . import DANGER_types as types
from .DANGER_member_names import check, is_public

_ДЛИНА_БИТ = 22
_АРГУМЕНТЫ_БИТ = 14

def _type_err(msg):
    raise TyphonError(ErrorKind.TYPE, msg, None, guest_type='TypeError')


def _value_err(msg):
    raise TyphonError(ErrorKind.VALUE, msg, None, guest_type='ValueError')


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


def _st_float_fromhex(serotonin, args, kwargs):
    serotonin.stress(1)
    _arity("float.fromhex", args, 1, 1); _no_kwargs("float.fromhex", kwargs)
    s = args[0]
    if not isinstance(s, str):
        _type_err("float.fromhex() argument must be str")
    serotonin.stress(1)
    serotonin.stress_magnitude(len(s), _ДЛИНА_БИТ)
    serotonin.stress(len(s))
    try:
        return float.fromhex(s)
    except ValueError:
        _value_err("invalid hexadecimal floating-point string")


def _st_dict_fromkeys(serotonin, args, kwargs):
    serotonin.stress(1)
    _arity("dict.fromkeys", args, 1, 2); _no_kwargs("dict.fromkeys", kwargs)
    value = args[1] if len(args) == 2 else None
    pairs = [(k, value) for k in ops.iter_elements(serotonin, args[0])]   # заряд за обход
    return ops.make_dict(serotonin, pairs)                               # дедуп+валидация ключей+заряд


def _st_str_maketrans(serotonin, args, kwargs):
    serotonin.stress(1)
    _arity("str.maketrans", args, 1, 3); _no_kwargs("str.maketrans", kwargs)
    s = serotonin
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


def _st_bytes_maketrans(serotonin, args, kwargs):
    serotonin.stress(1)
    _arity("bytes.maketrans", args, 2, 2); _no_kwargs("bytes.maketrans", kwargs)
    frm, to = args[0], args[1]
    if not isinstance(frm, bytes) or not isinstance(to, bytes):
        _type_err("a bytes-like object is required")
    if len(frm) != len(to):
        _value_err("maketrans arguments must have same length")
    serotonin.stress(1)
    serotonin.stress_magnitude(len(frm), _ДЛИНА_БИТ)
    serotonin.stress(256)                             # таблица перекодировки
    serotonin.stress(len(frm))                # результат — таблица из 256 байт
    return bytes.maketrans(frm, to)


# ИНВАРИАНТ ОТКРЫТИЯ: статики гостедоступны и ОБЯЗАНЫ списывать сами;
# сторож проверяет и их (поверхность статиков). Добавил статик → добавь ему сэмпл в test_guardrail.py.
TABLE = {
    "float": {"fromhex": _st_float_fromhex},
    "dict": {"fromkeys": _st_dict_fromkeys},
    "str": {"maketrans": _st_str_maketrans},
    "bytes": {"maketrans": _st_bytes_maketrans},
}


def table_for(value):
    # Сравнение собственных одиночек по тождеству: отображаемое имя фасадного
    # типа не может превратить его во встроенный тип.
    for name, table in TABLE.items():
        if value is types.тип_по_имени(name):
            return table
    return {}


def lookup(value, name):
    if not is_public(name):
        return None
    impl = table_for(value).get(name)
    if impl is None:
        return None
    return lambda serotonin, args, kwargs: call(serotonin, name, impl, args, kwargs)


def call(serotonin, name, impl, args, kwargs):
    serotonin.stress(1)
    check(name)
    serotonin.stress_magnitude(len(args), _АРГУМЕНТЫ_БИТ)
    serotonin.stress_magnitude(len(kwargs), _АРГУМЕНТЫ_БИТ)
    serotonin.stress(len(args))
    serotonin.stress(len(kwargs))
    return impl(serotonin, args, kwargs)
