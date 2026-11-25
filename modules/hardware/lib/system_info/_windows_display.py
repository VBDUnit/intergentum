# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# external-environment
"""Активные выходы из Windows Connecting and Configuring Displays."""
import ctypes as C

from ._common import inventory, unavailable
from ._windows import _function

_U32 = C.c_uint32
_LUID = _U32 * 2
# QDC_ONLY_ACTIVE_PATHS и ERROR_INSUFFICIENT_BUFFER.
_ACTIVE, _RETRY, _LIMIT = 2, 122, 4096


class _Rational(C.Structure):
    _fields_ = [('numerator', _U32), ('denominator', _U32)]

    def rate(self):
        return self.numerator / self.denominator if self.numerator and self.denominator else None


class _Source(C.Structure):
    _fields_ = [('adapter', _LUID), ('id', _U32), ('index', _U32), ('status', _U32)]


class _Target(C.Structure):
    _fields_ = [('adapter', _LUID), ('id', _U32), ('index', _U32), ('technology', _U32),
                ('rotation', _U32), ('scaling', _U32), ('refresh', _Rational), ('scan', _U32),
                ('available', _U32), ('status', _U32)]


class _Path(C.Structure):
    _fields_ = [('source', _Source), ('target', _Target), ('flags', _U32)]


class _Signal(C.Structure):
    _fields_ = [('pixel_rate', C.c_uint64), ('horizontal_hz', _Rational), ('vertical_hz', _Rational),
                ('active', _U32 * 2), ('total', _U32 * 2), ('standard', _U32), ('scan', _U32)]


class _Mode(C.Structure):
    _fields_ = [('kind', _U32), ('id', _U32), ('adapter', _LUID), ('signal', _Signal)]


class _TargetName(C.Structure):
    _fields_ = [('kind', _U32), ('size', _U32), ('adapter', _LUID), ('id', _U32), ('flags', _U32),
                ('technology', _U32), ('edid_manufacturer', C.c_uint16), ('edid_product', C.c_uint16),
                ('connector', _U32), ('name', C.c_wchar * 64), ('path', C.c_wchar * 128)]


def _topology():
    # hardware-data-source
    size = _function('user32', 'GetDisplayConfigBufferSizes', C.c_long, _U32, C.POINTER(_U32), C.POINTER(_U32))
    query = _function('user32', 'QueryDisplayConfig', C.c_long, _U32, C.POINTER(_U32), C.POINTER(_Path),
                      C.POINTER(_U32), C.POINTER(_Mode), C.c_void_p)
    for _ in range(3):
        paths, modes = _U32(), _U32()
        if size(_ACTIVE, C.byref(paths), C.byref(modes)) or max(paths.value, modes.value) > _LIMIT:
            return None
        if not paths.value:
            return (), ()
        path_data = (_Path * paths.value)()
        mode_data = (_Mode * max(1, modes.value))()
        status = query(_ACTIVE, C.byref(paths), path_data, C.byref(modes), mode_data, None)
        if status == 0:
            return path_data[:paths.value], mode_data[:modes.value]
        if status != _RETRY:
            return None
    return None


def _model(target):
    # hardware-data-source
    read = _function('user32', 'DisplayConfigGetDeviceInfo', C.c_long, C.POINTER(_TargetName))
    name = _TargetName(kind=2, size=C.sizeof(_TargetName), adapter=target.adapter, id=target.id)
    if read(C.byref(name)) == 0 and name.flags & 1:
        return name.name.strip() or None
    return None


def read_displays(fields):
    topology = _topology()
    if topology is None:
        return unavailable()
    paths, modes = topology
    items = {}
    for path in paths:
        target = path.target
        key = (tuple(target.adapter), target.id)
        if not target.available or key in items:
            continue
        signal = modes[target.index] if target.index < len(modes) else None
        valid = signal is not None and signal.kind == 2 and (tuple(signal.adapter), signal.id) == key
        active = tuple(signal.signal.active) if valid and 'resolution' in fields else None
        refresh = None
        if 'refresh_hz' in fields:
            refresh = (signal.signal.vertical_hz.rate() if valid else None) or target.refresh.rate()
        items[key] = {'resolution': active, 'refresh_hz': refresh,
                      'model': _model(target) if 'model' in fields else None}
    return inventory(list(items.values()))
