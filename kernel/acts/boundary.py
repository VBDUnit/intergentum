# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Граница акта: замкнутый набор типов, лимиты ДО клона, клон с топологией (арх 041 §4; навык §5).

Порядок на каждом направлении: рекурсивная проверка типов → оценка размера → клонирование. Проверка и
оценка — один обход без аллокаций (стек, множество посещённых контейнеров); клон — второй обход с картой
«оригинал → клон» (топология и циклы). Клон — всегда, включая `bytes`, `str` и кортежи: языковая
неизменяемость не эксплуатируется. Быстрые пути: скаляры без обхода, `bytes` — копия куска памяти.
"""
import datetime
from decimal import Decimal
from fractions import Fraction

from kernel.acts.errors import ActProtocolError
from kernel.acts.results import RECORDS

#: Предел представления числа (арх 041 §4): 1024 байта.
MAX_NUMBER_BYTES = 1024

_NONE = type(None)
#: Скаляры, которые не обходятся; числа проверяются по размеру представления отдельно.
_PLAIN_SCALARS = (_NONE, bool, str)
_NUMBERS = (int, float, Decimal, Fraction)
_CONTAINERS = (list, tuple, dict, set)
#: Быстрая карта «тип → класс обработки» для точных типов (наследники — не допускаются: граница замкнута).
_KIND_SCALAR, _KIND_NUMBER, _KIND_BYTES, _KIND_LIST, _KIND_TUPLE, _KIND_DICT, _KIND_SET, _KIND_RECORD = range(8)
#: `datetime` и `timedelta` — скаляры границы (арх 041 §4, внесено по вердикту 1.8): неизменяемые, фиксированного
#: размера, клон — новый равный объект.
_KIND_OF = {_NONE: _KIND_SCALAR, bool: _KIND_SCALAR, str: _KIND_SCALAR, int: _KIND_NUMBER, float: _KIND_NUMBER,
            Decimal: _KIND_NUMBER, Fraction: _KIND_NUMBER, bytes: _KIND_BYTES, list: _KIND_LIST, tuple: _KIND_TUPLE,
            dict: _KIND_DICT, set: _KIND_SET, datetime.datetime: _KIND_SCALAR, datetime.timedelta: _KIND_SCALAR}
#: Записи-результаты встроенных актов (`kernel/acts/results.py`) — единственные наследники кортежа за границей:
#: обходятся как кортежи, клонируются с сохранением вида. Чужой именованный кортеж — отказ.
_KIND_OF.update({record: _KIND_RECORD for record in RECORDS})
#: Байт представления времени для оценки размера: i64 микросекунд (как в 078).
_TIME_BYTES = 8


def _number_bytes(value):
    if type(value) is int:
        return (value.bit_length() + 7) // 8 or 1
    if type(value) is float:
        return 8
    return len(str(value))


def measure(value, max_objects, max_bytes, *, where):
    """Проверить типы и размеры; вернуть `(объектов, байт)`. Нарушение — `ActProtocolError` без единого клона.

    Байты — полезная нагрузка: длина `bytes`, число знаков `str`, представление числа; контейнеры считаются
    объектами. В стек обхода идут только контейнеры (скаляры проверяются на месте): обход плоского списка на
    миллион элементов не аллоцирует миллион ссылок — проверка ДО клона обязана быть дешевле клона.
    """
    objects = 0
    total = 0
    stack = [value]
    seen = set()
    pop = stack.pop
    push = stack.append
    kind_of = _KIND_OF.get
    while stack:
        item = pop()
        kind = kind_of(type(item))
        if kind is None:
            _refuse_type(where, item)
        objects += 1
        if kind < _KIND_LIST:
            total += _scalar_bytes(where, item, kind)
        else:
            marker = id(item)
            if marker in seen:
                continue                                   # общий контейнер или цикл — считается один раз
            seen.add(marker)
            children = item.items() if kind == _KIND_DICT else item
            for child in children:
                if kind == _KIND_DICT:
                    key, child = child
                    key_kind = kind_of(type(key))
                    if key_kind is None:
                        _refuse_type(where, key)
                    objects += 1
                    total += _scalar_bytes(where, key, key_kind) if key_kind < _KIND_LIST else 0
                    if key_kind >= _KIND_LIST:
                        push(key)
                child_kind = kind_of(type(child))
                if child_kind is None:
                    _refuse_type(where, child)
                if child_kind < _KIND_LIST:
                    objects += 1
                    total += _scalar_bytes(where, child, child_kind)
                else:
                    push(child)
        if objects > max_objects:
            raise ActProtocolError(f'{where}: больше {max_objects} объектов на вызов — лимит границы (арх 041 §4)')
        if total > max_bytes:
            raise ActProtocolError(f'{where}: больше {max_bytes} байт на вызов — лимит границы (арх 041 §4)')
    return objects, total


def _refuse_type(where, item):
    raise ActProtocolError(f'{where}: тип {type(item).__name__} за границей акта не допускается '
                           f'(допустимы None, bool, str, int, float, Decimal, Fraction, datetime, timedelta, list, dict, '
                           f'set, tuple, bytes и записи-результаты встроенных актов kernel/acts/results.py)')


def _scalar_bytes(where, item, kind):
    if kind == _KIND_NUMBER:
        size = _number_bytes(item)
        if size > MAX_NUMBER_BYTES:
            raise ActProtocolError(f'{where}: число длиннее {MAX_NUMBER_BYTES} байт представления ({size})')
        return size
    if kind == _KIND_BYTES or type(item) is str:
        return len(item)
    if type(item) in (datetime.datetime, datetime.timedelta):
        return _TIME_BYTES
    return 1


def _clone(value, memo):
    kind = _KIND_OF[type(value)]
    if kind == _KIND_NUMBER or value is None or value is True or value is False:
        return value
    if kind == _KIND_SCALAR or kind == _KIND_BYTES:
        return _scalar_clone(value, kind)
    marker = id(value)
    found = memo.get(marker)
    if found is not None:
        return found
    if kind == _KIND_LIST:
        out = []
        memo[marker] = out
        out.extend(_clone(sub, memo) for sub in value)
        return out
    if kind == _KIND_DICT:
        out = {}
        memo[marker] = out
        for key, sub in value.items():
            out[_clone(key, memo)] = _clone(sub, memo)
        return out
    if kind == _KIND_SET:
        out = set()
        memo[marker] = out
        out.update(_clone(sub, memo) for sub in value)
        return out
    out = tuple(_clone(sub, memo) for sub in value)          # кортеж: элементы клонируются раньше, чем он сам
    if kind == _KIND_RECORD:
        out = type(value)(*out)
    memo[marker] = out
    return out


def clone(value):
    """Клон проверенного значения с сохранением топологии внутренних ссылок и циклов."""
    kind = _KIND_OF[type(value)]
    if kind == _KIND_NUMBER or value is None or value is True or value is False:
        return value
    if kind == _KIND_BYTES or kind == _KIND_SCALAR:
        return _scalar_clone(value, kind)
    return _clone(value, {})


def _scalar_clone(value, kind):
    if kind == _KIND_BYTES:
        return bytes(memoryview(value))                      # копия куска памяти одним вызовом
    kind_of = type(value)
    if kind_of is str:
        return (value + '\0')[:-1] if value else value       # новая строка той же длины; пустая — синглтон
    if kind_of is datetime.datetime:
        return value.replace()                               # новый равный объект (tzinfo неизменяем — общий)
    if kind_of is datetime.timedelta:
        return datetime.timedelta(value.days, value.seconds, value.microseconds)
    return value


def pass_boundary(value, max_objects, max_bytes, *, where):
    """Полный проход границы в одну сторону: типы → размеры → клон.

    Быстрые пути горячего пути (арх 041 §4): пустой кортеж аргументов, одиночный скаляр, кортеж скаляров —
    проверяются и клонируются на месте, без стека обхода и карты ссылок.
    """
    kind = _KIND_OF.get(type(value))
    if kind is None:
        _refuse_type(where, value)
    if kind < _KIND_LIST:
        if _scalar_bytes(where, value, kind) > max_bytes:
            raise ActProtocolError(f'{where}: больше {max_bytes} байт на вызов — лимит границы (арх 041 §4)')
        return _scalar_clone(value, kind)
    if kind == _KIND_TUPLE:
        if not value:
            return value
        if len(value) <= max_objects:
            total = 0
            out = []
            for item in value:
                item_kind = _KIND_OF.get(type(item))
                if item_kind is None:
                    _refuse_type(where, item)
                if item_kind >= _KIND_LIST:
                    break
                total += _scalar_bytes(where, item, item_kind)
                out.append(_scalar_clone(item, item_kind))
            else:
                if total > max_bytes:
                    raise ActProtocolError(f'{where}: больше {max_bytes} байт на вызов — лимит границы (арх 041 §4)')
                return tuple(out)
    measure(value, max_objects, max_bytes, where=where)
    return clone(value)
