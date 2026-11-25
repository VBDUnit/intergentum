# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# external-environment
"""Активные дисплеи Core Graphics и аппаратные совпадения в IOKit."""
import ctypes as C

from ._common import inventory, unavailable
from ._macos import _POINTER, _INDEX, _function
from ._macos_registry import cf, io, read_text, service_iterator, string_ref

_CG = '/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics'
_ID = C.c_uint32


def _cg(name, returns, *args):
    return _function(_CG, name, returns, *args)


def _mode(display, fields):
    # hardware-data-source
    acquire = _cg('CGDisplayCopyDisplayMode', _POINTER, _ID)
    mode = acquire(display)
    if not mode:
        return None, None
    try:
        resolution = None
        if 'resolution' in fields:
            width = _cg('CGDisplayModeGetPixelWidth', C.c_size_t, _POINTER)(mode)
            height = _cg('CGDisplayModeGetPixelHeight', C.c_size_t, _POINTER)(mode)
            resolution = (width, height)
        refresh = (_cg('CGDisplayModeGetRefreshRate', C.c_double, _POINTER)(mode) or None
                   if 'refresh_hz' in fields else None)
        return resolution, refresh
    finally:
        _cg('CGDisplayModeRelease', None, _POINTER)(mode)


def _number(ref):
    type_of = cf('CFGetTypeID', C.c_ulong, _POINTER)
    if ref and type_of(ref) == cf('CFNumberGetTypeID', C.c_ulong)():
        number = C.c_int32()
        read = cf('CFNumberGetValue', C.c_bool, _POINTER, _INDEX, _POINTER)
        if read(ref, 3, C.byref(number)):
            return number.value
    return None


def _product_name(description):
    type_of = cf('CFGetTypeID', C.c_ulong, _POINTER)
    if not description or type_of(description) != cf('CFDictionaryGetTypeID', C.c_ulong)():
        return None
    count = cf('CFDictionaryGetCount', _INDEX, _POINTER)(description)
    if not 0 < count <= 256:
        return None
    values = (_POINTER * count)()
    cf('CFDictionaryGetKeysAndValues', None, _POINTER, _POINTER, _POINTER)(description, None, values)
    return read_text(values[0]) if values[0] else None


def _models():
    # hardware-data-source
    create = io('IODisplayCreateInfoDictionary', _POINTER, C.c_uint32, C.c_uint32)
    release = cf('CFRelease', None, _POINTER)
    get = cf('CFDictionaryGetValue', _POINTER, _POINTER, _POINTER)
    keys = tuple(string_ref(key) for key in (b'DisplayVendorID', b'DisplayProductID', b'DisplayProductName'))
    models = {}
    try:
        if not all(keys):
            return models
        with service_iterator(b'IODisplayConnect') as services:
            for service in services:
                description = create(service, 2)  # kIODisplayOnlyPreferredName
                if not description:
                    continue
                try:
                    vendor, product, names = (get(description, key) for key in keys)
                    pair = _number(vendor), _number(product)
                    if None not in pair:
                        models.setdefault(pair, set()).add(_product_name(names))
                finally:
                    release(description)
    finally:
        for key in keys:
            if key:
                release(key)
    return {pair: next(iter(names)) for pair, names in models.items() if len(names) == 1}


def read_displays(fields):
    # hardware-data-source
    displays, count = (_ID * 256)(), _ID()
    read = _cg('CGGetActiveDisplayList', C.c_int, _ID, C.POINTER(_ID), C.POINTER(_ID))
    if read(len(displays), displays, C.byref(count)) != 0:
        return unavailable()
    models = _models() if 'model' in fields and count.value else {}
    items = []
    for display in displays[:count.value]:
        resolution, refresh = _mode(display, fields) if fields & {'resolution', 'refresh_hz'} else (None, None)
        model = None
        if models:
            vendor = _cg('CGDisplayVendorNumber', _ID, _ID)(display)
            product = _cg('CGDisplayModelNumber', _ID, _ID)(display)
            model = models.get((vendor, product))
        items.append(dict(resolution=resolution, refresh_hz=refresh, model=model))
    return inventory(items, count.value >= len(displays))
