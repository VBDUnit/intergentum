# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Значения гостевых исключений, без ссылок на traceback/кадры/ошибку хоста.

Слой значений обслуживает создание, сопоставление и безопасный текст исключений.
Новый тип по умолчанию не проходит существующие границы конвертации.
"""
from ..exception_catalog import PARENTS
from ..errors import TyphonError, ErrorKind
from ..config import depth_cost
from . import DANGER_types as types


class ExceptionValue:
    __slots__ = ('_type', '_args', '_cause')

    def __init__(self, exception_type, args):
        self._type = exception_type
        self._args = args
        self._cause = None


def type_by_name(name):
    return types.тип_по_имени(name) if name in PARENTS else None


def type_name(value):
    # Не сравниваем отображаемое имя: чужой тип с таким же текстом не исключение.
    for name in PARENTS:
        if value is type_by_name(name):
            return name
    return None


def _type_error(message):
    return TyphonError(ErrorKind.TYPE, message, guest_type='TypeError')


def create(serotonin, exception_type, args):
    serotonin.stress(1)
    if type_name(exception_type) is None:
        raise _type_error('exceptions must derive from BaseException')
    serotonin.stress(len(args))
    return ExceptionValue(exception_type, tuple(args))


def from_error(serotonin, error):
    serotonin.stress(1)
    if error.guest_type is None:
        # Никакого угадывания по kind/тексту и никакой ссылки на error в значении.
        raise error
    serotonin.stress(len(error.guest_message))
    return create(serotonin, type_by_name(error.guest_type), (error.guest_message,))


def matches(serotonin, exception, specification):
    serotonin.stress(1)
    if not isinstance(exception, ExceptionValue):
        raise _type_error('expected an exception')
    candidates = specification if isinstance(specification, tuple) else (specification,)
    serotonin.stress(len(candidates))
    names = []
    for candidate in candidates:
        serotonin.stress(1)
        name = type_name(candidate)
        if name is None:
            raise _type_error('catching classes that do not inherit from BaseException is not allowed')
        names.append(name)
    actual = type_name(exception._type)
    while actual is not None:
        serotonin.stress(1)
        for expected in names:
            serotonin.stress(1)
            if actual == expected:
                return True
        actual = PARENTS[actual]
    return False


def text(serotonin, value, repr_mode=False, level=0):
    serotonin.stress(1)
    serotonin.stress(depth_cost(level))
    from . import DANGER_render as render
    args = value._args
    serotonin.stress(len(args))
    if repr_mode:
        parts = []
        for arg in args:
            serotonin.stress(1)
            part = (text(serotonin, arg, True, level + 1) if isinstance(arg, ExceptionValue)
                    else render.to_repr(serotonin, arg, level + 1))
            serotonin.stress(len(part))
            parts.append(part)
        body = ', '.join(parts)
        serotonin.stress(len(body))
        return type_name(value._type) + '(' + body + ')'
    if not args:
        return ''
    if len(args) == 1:
        arg = args[0]
        if isinstance(arg, ExceptionValue):
            return text(serotonin, arg, False, level + 1)
        # KeyError выделяет repr одиночного ключа, как Python.
        renderer = render.to_repr if type_name(value._type) == 'KeyError' else render.to_text
        return renderer(serotonin, arg, level + 1)
    return render.to_repr(serotonin, args, level + 1)


def normalize(serotonin, value):
    serotonin.stress(1)
    if isinstance(value, ExceptionValue):
        return value
    return create(serotonin, value, ())


def to_error(serotonin, value):
    serotonin.stress(1)
    name = type_name(value._type)
    kinds = {'TypeError': ErrorKind.TYPE, 'NameError': ErrorKind.NAME,
             'UnboundLocalError': ErrorKind.NAME,
             'ImportError': ErrorKind.NAME, 'ModuleNotFoundError': ErrorKind.NAME, 'IndexError': ErrorKind.INDEX,
             'KeyError': ErrorKind.KEY, 'ZeroDivisionError': ErrorKind.ZERO_DIVISION,
             'SyntaxError': ErrorKind.SYNTAX, 'AttributeError': ErrorKind.TYPE}
    parent = name
    while parent is not None:
        serotonin.stress(1)
        if parent == 'OSError':
            kinds[name] = ErrorKind.FILE
            break
        parent = PARENTS[parent]
    error = TyphonError(kinds.get(name, ErrorKind.VALUE), text(serotonin, value), guest_type=name)
    error.guest_value = value
    return error


def _read_args(serotonin, value):
    serotonin.stress(1)
    return value._args


READ = {'args': _read_args}


def member_read_lookup(value, name):
    getter = READ.get(name)
    if getter is None:
        return None
    return lambda serotonin: getter(serotonin, value)
