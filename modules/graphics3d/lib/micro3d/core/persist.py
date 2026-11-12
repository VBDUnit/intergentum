# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""core.persist — чтение объявления аргументов конструктора объекта (`persist` / `persist_args` /
`persist_set` класса): одно место на либу — им пишет `.m3d` (`io.m3d`) и снимает параметры реестр имён
(`scene.names`: событие `param_changed`, АРХ_МЕРЫ_И_СМЫСЛ §6.1а)."""
from .errors import UnsupportedError


def _persist_get(obj, name):
    """Значение объявленного имени: атрибут или вход узла графа (`inputs`)."""
    if hasattr(obj, name):
        return getattr(obj, name)
    inputs = getattr(obj, "inputs", None)
    if isinstance(inputs, dict) and name in inputs:
        return inputs[name]
    raise UnsupportedError("m3d: %s declared %r in persist, but has no such attribute" % (type(obj).__name__, name))


def persist_args_of(obj):
    """Аргументы конструктора объекта по его объявлению → (args, set)."""
    cls = type(obj)
    for klass in cls.__mro__:                 # ближайшее объявление: persist наследника главнее
        if "persist" in klass.__dict__:       # persist_args базы
            args = {n: _persist_get(obj, n) for n in klass.__dict__["persist"]}
            break
        if "persist_args" in klass.__dict__:
            args = dict(obj.persist_args())
            break
    else:
        raise UnsupportedError("m3d: %s did not declare persist" % cls.__name__)
    sets = {n: getattr(obj, n) for n in getattr(cls, "persist_set", ())}
    return args, sets
