# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)

"""
Связыватель аргументов вызова (слой значений, чистая логика — значений руками не трогает).

ОДНА точка истины для того, как язык связывает аргументы метода: позиционные + именованные → плоский
кортеж позиционных, который уходит в реализацию метода. Здесь же централизованно ловятся питоновские
капризы связывания (неизвестное имя, двойная подача, нехватка обязательного, перебор позиционных).

Несущая мысль: именованные аргументы — это свойство ВЫЗОВА
МЕТОДОВ ВООБЩЕ, уровень языка, а НЕ частность регексов. Поэтому связыватель общий и не знает ни про
какой конкретный метод; конкретику несёт СПЕЦИФИКАЦИЯ параметров, которая живёт рядом с методом.

Спецификация — список дескрипторов параметров по позиционному порядку. Дескриптор — кортеж
(имя, можно_по_имени, обязательный, умолчание). Удобные конструкторы — req()/opt()/kw_only(). Спецификация
None означает «метод именованных аргументов не принимает» (поведение как раньше): при kwargs — чистая
ошибка, иначе позиционные проходят как есть.
"""

from ..errors import TyphonError, ErrorKind
from . import DANGER_dictionary as ddict

# Порог гейта по числу аргументов вызова. Типично единицы, тяжело-честно сотни.
# Порог 14 бит (16384) — выше любого честного вызова.
_АРГУМЕНТЫ_БИТ = 14

_UNSET = object()
_KEYWORD_ONLY = object()


def req(name, kw_ok=True):
    """Обязательный параметр (можно ли по имени — по умолчанию да)."""
    return (name, kw_ok, True, None)


def opt(name, default, kw_ok=True):
    """Необязательный параметр со значением по умолчанию."""
    return (name, kw_ok, False, default)


def kw_only(name, default):
    """Optional keyword-only slot in the same bound argument vector as req/opt."""
    return (name, _KEYWORD_ONLY, False, default)


def _type_error(serotonin, template, *arguments):
    # A guest function or parameter name can be much longer than the fixed diagnostic.
    serotonin.stress(1)
    for argument in arguments:
        if isinstance(argument, str):
            serotonin.stress(len(argument))
    msg = template % arguments
    raise TyphonError(ErrorKind.TYPE, msg, guest_type='TypeError')


def bind(serotonin, method_name, spec, args, kwargs, *, fill_defaults=False, extra_keywords=None):
    """Связать позиционные `args` и именованные `kwargs` в плоский кортеж позиционных по `spec`.

    spec=None → метод не принимает именованные: при непустых kwargs — чистая ошибка, иначе args как есть.

    Иначе по spec: позиционные заполняют слоты слева; каждое имя из kwargs кладётся в свой слот (имя
    должно существовать и быть «можно по имени»), двойная подача (и позиционно, и по имени) — ошибка;
    нехватка обязательного — ошибка; перебор позиционных — ошибка.

    Возвращается кортеж ДО последнего ЗАДАННОГО слота: хвостовые необязательные опускаются, внутренние
    пропуски заполняются умолчаниями. Так длина результата совпадает с тем, что реализации методов уже
    ожидают от позиционного вызова, — их тела трогать не нужно.
    """
    # Три слагаемых — три списания: гейт по величине, потом плата, потом работа. Число
    # аргументов задано грамматикой разобранного кода и длинным числом стать не может, но
    # слой всё равно списывает своё сам, не полагаясь на вызывающих.
    serotonin.stress(1)                                  # пол: плата за сам шаг
    serotonin.stress_magnitude(len(args), _АРГУМЕНТЫ_БИТ)
    serotonin.stress(len(args))                          # позиционные
    serotonin.stress_magnitude(len(kwargs), _АРГУМЕНТЫ_БИТ)
    serotonin.stress(len(kwargs))                        # именованные — отдельно   # самозаряд ∝ числу аргументов (kwargs — гостевые)
    if spec is None:
        if kwargs:
            _type_error(serotonin, "%s() takes no keyword arguments", method_name)
        return tuple(args)

    n = len(spec)
    serotonin.stress(n)  # слоты и обход сигнатуры — до выделения
    for i in range(min(n, len(args))):
        if spec[i][1] is _KEYWORD_ONLY:
            _type_error(serotonin, "%s() takes at most %d positional arguments but %d were given",
                        method_name, i, len(args))
    if len(args) > n:
        _type_error(serotonin, "%s() takes at most %d positional arguments but %d were given",
                    method_name, n, len(args))

    slots = [_UNSET] * n
    for i in range(len(args)):
        slots[i] = args[i]

    for key, val in kwargs.items():
        idx = None
        for i in range(n):
            serotonin.stress(1)
            serotonin.stress(len(key))
            serotonin.stress(len(spec[i][0]))
            if spec[i][0] == key and spec[i][1]:          # имя совпало и параметр можно по имени
                idx = i
                break
        if idx is None:
            serotonin.stress(len(key))
            if extra_keywords is not None:
                ddict.__safe__set__(extra_keywords, key, val)
                continue
            _type_error(serotonin, "%s() got an unexpected keyword argument %r", method_name, key)
        if slots[idx] is not _UNSET:
            _type_error(serotonin, "%s() got multiple values for argument %r", method_name, key)
        slots[idx] = val

    last = -1
    for i in range(n):
        name, _kw_ok, required, _default = spec[i]
        if slots[i] is not _UNSET:
            last = i
        elif required:
            if _kw_ok is _KEYWORD_ONLY:
                _type_error(serotonin, "%s() missing required keyword-only argument %r", method_name, name)
            _type_error(serotonin, "%s() missing required argument %r", method_name, name)

    out = []
    for i in range(n if fill_defaults else last + 1):
        out.append(spec[i][3] if slots[i] is _UNSET else slots[i])   # внутренний пропуск → умолчание
    return tuple(out)


_PENDING_DEFAULT = object()


def bind_function(serotonin, definition, defaults, args, kwargs):
    """Build the callee's frame from its declaration and its evaluated defaults."""
    serotonin.stress(1)
    params = definition.params
    serotonin.stress(len(params))
    spec = []
    for i, parameter in enumerate(params):
        serotonin.stress(1)
        serotonin.stress(len(parameter))
        kind = True if i < definition.positional_count else _KEYWORD_ONLY
        if definition.defaults[i] is None:
            spec.append(req(parameter, kind))
        else:
            default = _PENDING_DEFAULT if defaults is None else defaults[i]
            spec.append(opt(parameter, default, kind))

    fixed = args
    if definition.vararg is not None and len(args) > definition.positional_count:
        serotonin.stress(definition.positional_count)
        fixed = args[:definition.positional_count]
    extras = ddict.new(serotonin) if definition.kwarg is not None else None
    values = bind(serotonin, definition.name, spec, fixed, kwargs, fill_defaults=True,
                  extra_keywords=extras)
    for value in values:
        serotonin.stress(1)
        if value is _PENDING_DEFAULT:
            serotonin.stress(len(definition.name))
            raise TyphonError(ErrorKind.NAME,
                              "default arguments of %s are not initialized; execute its def first "
                              "or pass every argument explicitly" % definition.name, guest_type='NameError')
    serotonin.stress(len(params))
    frame = dict(zip(params, values))
    if definition.vararg is not None:
        serotonin.stress(len(definition.vararg))
        rest = ()
        if len(fixed) < len(args):
            tail_count = len(args) - len(fixed)
            serotonin.stress_magnitude(tail_count, _АРГУМЕНТЫ_БИТ)
            serotonin.stress(tail_count)
            tail = args[len(fixed):]
            serotonin.stress(len(tail))
            rest = tuple(tail)
        frame[definition.vararg] = rest
    if definition.kwarg is not None:
        serotonin.stress(len(definition.kwarg))
        frame[definition.kwarg] = extras
    return frame
