# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# external-environment
"""Именованные свойства IOKit под управлением Core Foundation."""
import ctypes as C
from contextlib import contextmanager

from ._macos import _CF, _INDEX, _IOKIT, _POINTER, _UTF8, _function


def cf(name, returns, *args):
    return _function(_CF, name, returns, *args)


def io(name, returns, *args):
    return _function(_IOKIT, name, returns, *args)


@contextmanager
def service_iterator(name):
    # hardware-data-source
    matching = io('IOServiceMatching', _POINTER, C.c_char_p)(name)
    search = io('IOServiceGetMatchingServices', C.c_int, C.c_uint32, _POINTER, C.POINTER(C.c_uint32))
    iterator = C.c_uint32()
    release = io('IOObjectRelease', C.c_int, C.c_uint32)
    if not matching or search(0, matching, C.byref(iterator)) != 0:
        yield ()
        return
    try:
        yield _services(iterator.value, release)
    finally:
        release(iterator.value)


def _services(iterator, release):
    # hardware-data-source
    advance = io('IOIteratorNext', C.c_uint32, C.c_uint32)
    for _ in range(1024):
        service = advance(iterator)
        if not service:
            break
        try:
            yield service
        finally:
            release(service)


def string_ref(value):
    return cf('CFStringCreateWithCString', _POINTER, _POINTER, C.c_char_p, C.c_uint32)(None, value, _UTF8)


def read_text(value):
    kind = cf('CFGetTypeID', C.c_ulong, _POINTER)(value)
    if kind != cf('CFStringGetTypeID', C.c_ulong)():
        return None
    buffer = C.create_string_buffer(1024)
    read = cf('CFStringGetCString', C.c_bool, _POINTER, _POINTER, _INDEX, C.c_uint32)
    return buffer.value.decode('utf-8', 'replace').strip() or None if read(value, buffer, len(buffer), _UTF8) else None


def board_model():
    # hardware-data-source
    release = cf('CFRelease', None, _POINTER)
    key = string_ref(b'board-id')
    if not key:
        return None
    try:
        with service_iterator(b'IOPlatformExpertDevice') as services:
            for service in services:
                read = io('IORegistryEntryCreateCFProperty', _POINTER, C.c_uint32, _POINTER, _POINTER, C.c_uint32)
                value = read(service, key, None, 0)
                if value:
                    try:
                        return _board_value(value)
                    finally:
                        release(value)
    finally:
        release(key)
    return None


def _board_value(value):
    if cf('CFGetTypeID', C.c_ulong, _POINTER)(value) != cf('CFDataGetTypeID', C.c_ulong)():
        return read_text(value)
    length = cf('CFDataGetLength', _INDEX, _POINTER)(value)
    pointer = cf('CFDataGetBytePtr', _POINTER, _POINTER)(value)
    if pointer and 0 < length <= 128:
        return C.string_at(pointer, length).rstrip(b'\0').decode('ascii', 'replace') or None
    return None
