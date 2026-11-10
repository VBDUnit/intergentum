# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Неизменяемый словарь для таблиц-констант уровня модуля (§5 ТЗ: глобального изменяемого состояния нет)."""

from collections.abc import Mapping

__all__ = ['FrozenMap']


class FrozenMap(Mapping):
    """Словарь только для чтения. Строится один раз, дальше не меняется."""

    __slots__ = ('_d',)

    def __init__(self, *args, **kwargs):
        object.__setattr__(self, '_d', dict(*args, **kwargs))

    def __setattr__(self, name, value):
        raise AttributeError('FrozenMap неизменяем')

    def __getitem__(self, key):
        return self._d[key]

    def __iter__(self):
        return iter(self._d)

    def __len__(self):
        return len(self._d)

    def __contains__(self, key):
        return key in self._d

    def get(self, key, default=None):
        return self._d.get(key, default)

    def __repr__(self):
        return f'FrozenMap({self._d!r})'

    def __hash__(self):
        return hash(frozenset(self._d.items()))
