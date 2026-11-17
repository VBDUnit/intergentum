# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Импорт только двух встроенных виртуальных пространств Light; загрузчика кода нет."""
from ..errors import TyphonError, ErrorKind
from .DANGER_member_names import check


def module(serotonin, name, pos=None):
    serotonin.stress(1)
    serotonin.stress(len(name))
    for component in name.split("."):
        serotonin.stress(1)
        check(component)
    from .. import builtins
    value = builtins.get_module(name) if name in ("math", "tre") else None
    if value is None:
        raise TyphonError(ErrorKind.NAME,
                          "module %r is not available here; available: math, tre. Use these, or write code without the module" % name[:120],
                          pos, guest_type="ModuleNotFoundError")
    return value


def member(serotonin, value, name, pos=None):
    serotonin.stress(1)
    serotonin.stress(len(name))
    check(name)
    from . import DANGER_methods as methods
    getter = methods.member_read_lookup(value, name)
    if getter is not None:
        return False, getter(serotonin)
    if methods.lookup(value, name) is not None:
        return True, None
    raise TyphonError(ErrorKind.NAME, "cannot import name %r" % name[:120],
                      pos, guest_type="ImportError")
