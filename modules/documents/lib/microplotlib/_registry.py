# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Registries of artists, projections, formula constructs and layout rules.

Each is filled by decorators while the library is being imported and sealed
when the import finishes; from then on it is only read. Reading a dictionary
nobody writes is safe from any number of threads, with or without a global
interpreter lock, so the registries need no locking.

Extension after import does not go through a registry: a custom artist is
added to an axes as an instance, a custom projection is passed to add_axes as
a class.
"""

from types import MappingProxyType

from ._errors import InternalError, StateError


class _mx_Registry:
    __slots__ = ("what", "_entries", "_view", "_sealed")

    def __init__(self, what):
        self.what = what
        self._entries = {}
        self._view = MappingProxyType(self._entries)
        self._sealed = False

    def add(self, key, value):
        if self._sealed:
            raise StateError(
                "the %s registry is fixed once the library is imported; pass "
                "a custom projection class to add_axes and a custom artist "
                "instance to add_artist instead" % self.what)
        if not key:
            raise InternalError("%s %r has no name" % (self.what, value))
        if key in self._entries:
            raise InternalError("%s %r is registered twice" % (self.what, key))
        self._entries[key] = value
        return value

    def get(self, key, default=None):
        return self._view.get(key, default)

    def __contains__(self, key):
        return key in self._view

    def __getitem__(self, key):
        return self._view[key]

    def names(self):
        return sorted(self._view)

    def seal(self):
        self._sealed = True
