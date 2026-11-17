# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Декларативный интерфейс значений. Ни одного обращения к атрибуту хоста.

Таблицы заимствуются у разрешителей, не копируются заранее. Получение метаданных,
обход, сравнение и сбор результата оплачиваются до соответствующей работы.
"""
from ..errors import TyphonError, ErrorKind
from .DANGER_member_names import is_public


def interface_tables(serotonin, value, registry=None, type_registry=None):
    serotonin.stress(1)
    from . import DANGER_exceptions as exceptions
    if isinstance(value, exceptions.ExceptionValue):
        return (exceptions.READ,)
    from . import DANGER_handles as handles
    if handles.is_handle(value):
        if (registry is None or type_registry is None
                or not registry.is_live(serotonin, registry.номер_своего(value))):
            raise TyphonError(ErrorKind.TYPE, 'stale reference')
        return type_registry.interface_tables(serotonin, value._type_name)
    from . import DANGER_regex as regex
    if isinstance(value, regex.ReModule):
        return (regex._RE_DISPATCH, regex._RE_FLAG_VALUES)
    if isinstance(value, regex.Pattern):
        return (regex._PAT_DISPATCH,)
    if isinstance(value, regex.Match):
        return (regex._MATCH_DISPATCH, regex._MATCH_READ)
    from . import DANGER_math as math
    if math.is_math_module(value):
        return (math._DISPATCH, math._CONSTS)
    from . import DANGER_files as files
    if isinstance(value, files.ScriptFile):
        return (files._МЕТОДЫ_ФАЙЛА, files._FILE_READ_NAMES)
    if isinstance(value, files.OsModule):
        return (files._ФУНКЦИИ_OS, files._OS_READ_NAMES)
    if isinstance(value, files.OsPathModule):
        return (files._ФУНКЦИИ_PATH,)
    if isinstance(value, files.FacadeNamespace):
        return (value._точки,)
    from . import DANGER_probe as probe
    if probe.is_probe(value):
        return (probe._READ, probe._WRITE)
    from . import DANGER_methods as methods
    return (methods.method_table(value),)


def member_names(serotonin, value, registry=None, type_registry=None):
    serotonin.stress(1)
    tables = interface_tables(serotonin, value, registry, type_registry)
    seen = set()
    names = []
    for table in tables:
        serotonin.stress(len(table))
        for name in table:
            serotonin.stress(1)
            serotonin.stress(len(name))
            if is_public(name) and name not in seen:
                seen.add(name)
                names.append(name)
    from .DANGER_methods import _merge_sort
    serotonin.stress(len(names))
    return _merge_sort(serotonin, names)


def has_member(serotonin, value, name, registry=None, type_registry=None):
    serotonin.stress(1)
    if not isinstance(name, str):
        raise TyphonError(ErrorKind.TYPE, 'attribute name must be string', guest_type='TypeError')
    serotonin.stress(len(name))
    if not is_public(name):
        return False
    for table in interface_tables(serotonin, value, registry, type_registry):
        serotonin.stress(len(table))
        for candidate in table:
            serotonin.stress(1)
            serotonin.stress(len(candidate))
            serotonin.stress(len(name))
            if candidate == name:
                return True
    return False
