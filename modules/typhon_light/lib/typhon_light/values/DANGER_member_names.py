# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Правило имён членов; независимо от полноты белого списка.

Чистый предикат политики, O(1). Заряд за обращение несёт каждый использующий
его диспетчер. К именам переменных и аргументов это правило не относится.
"""
from ..errors import TyphonError, ErrorKind


def is_public(name):
    return isinstance(name, str) and bool(name) and name[0] != '_' and name[-1] != '_'


def check(name):
    if not isinstance(name, str) or not name:
        raise TyphonError(ErrorKind.TYPE, 'attribute name must be a non-empty string')
    if not is_public(name):
        raise TyphonError(ErrorKind.VALUE, 'access to private attributes is restricted')
