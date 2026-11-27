# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# external-environment
"""Активные выходы из Windows Connecting and Configuring Displays."""
import ctypes as C
from collections import Counter

from . import _surround, _windows_dxgi, _windows_nvapi
from ._common import inventory, unavailable
from ._windows import _function
from .fields import normalize

_U32 = C.c_uint32
_LUID = _U32 * 2
# QDC_ONLY_ACTIVE_PATHS и ERROR_INSUFFICIENT_BUFFER.
_ACTIVE, _RETRY, _LIMIT = 2, 122, 4096
_SOURCE_NAME, _TARGET_NAME, _COLOR_INFO, _COLOR_INFO_2 = 1, 2, 9, 15
_UNSUPPORTED_REQUEST = (1, 50, 87, 120)  # INVALID_FUNCTION, NOT_SUPPORTED, INVALID_PARAMETER, CALL_NOT_IMPLEMENTED.
_COLOR_FIELDS = frozenset(('hdr_active', 'bits_per_channel', 'color_encoding'))
_NV_FIELDS = frozenset(('surround', 'quantization_range'))
_ENCODINGS = {0: 'rgb', 1: 'ycbcr444', 2: 'ycbcr422', 3: 'ycbcr420'}
_HDR = {0: False, 1: False, 2: True}  # SDR, WCG, HDR в DISPLAYCONFIG_ADVANCED_COLOR_MODE.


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


class _DeviceInfo(C.Structure):
    _fields_ = [('kind', _U32), ('size', _U32), ('adapter', _LUID), ('id', _U32)]


class _TargetName(_DeviceInfo):
    _fields_ = [('flags', _U32), ('technology', _U32), ('edid_manufacturer', C.c_uint16), ('edid_product', C.c_uint16),
                ('connector', _U32), ('name', C.c_wchar * 64), ('path', C.c_wchar * 128)]


class _SourceName(_DeviceInfo):
    _fields_ = [('name', C.c_wchar * 32)]


class _ColorInfo(_DeviceInfo):
    _fields_ = [('flags', _U32), ('encoding', _U32), ('bits_per_channel', _U32)]


class _ColorInfo2(_ColorInfo):
    _fields_ = [('mode', _U32)]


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


def _device_info(endpoint, kind, layout, **values):
    # hardware-data-source
    read = _function('user32', 'DisplayConfigGetDeviceInfo', C.c_int32, C.POINTER(_DeviceInfo))
    packet = layout(kind=kind, size=C.sizeof(layout), adapter=endpoint.adapter, id=endpoint.id, **values)
    return read(C.cast(C.byref(packet), C.POINTER(_DeviceInfo))), packet


def _target_name(target):
    status, name = _device_info(target, _TARGET_NAME, _TargetName)
    return (name.name.strip() or None, bool(name.flags & 1)) if status == 0 else (None, False)


def _gdi_name(source):
    status, name = _device_info(source, _SOURCE_NAME, _SourceName)
    return (name.name.strip() or None) if status == 0 else None


def _color_info(target, fields):
    status, color = _device_info(target, _COLOR_INFO_2, _ColorInfo2, mode=0xffffffff, encoding=0xffffffff)
    hdr = _HDR.get(color.mode) if status == 0 else None
    if status in _UNSUPPORTED_REQUEST and fields & {'bits_per_channel', 'color_encoding'}:
        status, color = _device_info(target, _COLOR_INFO, _ColorInfo, encoding=0xffffffff)
    return {'hdr_active': hdr, 'bits_per_channel': normalize('bpc', color.bits_per_channel) if status == 0 else None,
            'color_encoding': _ENCODINGS.get(color.encoding) if status == 0 else None}


def _native_surround(gdi_name, name, dimensions, fields):
    identifier = _windows_nvapi.display_id(gdi_name) if gdi_name else None
    regions, bezel = _windows_nvapi.viewports(identifier) if identifier is not None else (None, None)
    layout = _surround.driver_layout(regions) if regions else None
    values = {}
    if 'surround' in fields:
        values['surround'] = _surround.describe(name, dimensions, layout, bezel, regions is not None and len(regions) <= 1)
    if 'quantization_range' in fields:
        grouped = _surround.is_surround_name(name) or bool(regions and len(regions) > 1)
        count = layout[0] if layout is not None else None
        values['quantization_range'] = (_windows_nvapi.quantization_range(identifier, grouped, count)
                                         if identifier is not None else None)
    return values


def _key(endpoint):
    return tuple(endpoint.adapter), endpoint.id


def _needs_dxgi(fields, color):
    return any(field in fields and color[field] is None for field in ('hdr_active', 'bits_per_channel'))


def _display(path, modes, fields, source_unique):
    target = path.target
    signal = modes[target.index] if target.index < len(modes) else None
    valid = signal is not None and signal.kind == 2 and _key(signal) == _key(target)
    dimensions = tuple(signal.signal.active) if valid and fields & {'resolution', 'surround'} else None
    refresh = None
    if 'refresh_hz' in fields:
        refresh = (signal.signal.vertical_hz.rate() if valid else None) or target.refresh.rate()
    name, edid = _target_name(target) if fields & (_NV_FIELDS | {'model'}) else (None, False)
    values = {'resolution': dimensions if 'resolution' in fields else None, 'refresh_hz': refresh,
              'model': name if 'model' in fields and edid else None}
    color = _color_info(target, fields) if fields & _COLOR_FIELDS else {}
    fallback = _needs_dxgi(fields, color)
    gdi_name = _gdi_name(path.source) if source_unique and (fields & _NV_FIELDS or fallback) else None
    if gdi_name and fallback:
        hdr, bits = _windows_dxgi.active_color(tuple(target.adapter), gdi_name)
        if color['hdr_active'] is None:
            color['hdr_active'] = hdr
        if color['bits_per_channel'] is None:
            color['bits_per_channel'] = bits
    values.update((field, color[field]) for field in fields & _COLOR_FIELDS)
    if fields & _NV_FIELDS:
        nv_name = gdi_name if tuple(path.source.adapter) == tuple(target.adapter) else None
        values.update(_native_surround(nv_name, name, dimensions, fields))
    return values


def read_displays(fields):
    topology = _topology()
    if topology is None:
        return unavailable()
    paths, modes = topology
    active = [path for path in paths if path.target.available]
    sources = Counter(_key(path.source) for path in active)
    targets = Counter(_key(path.target) for path in active)
    items = {}
    for path in active:
        key = _key(path.target)
        if key not in items:
            items[key] = _display(path, modes, fields, sources[_key(path.source)] == targets[key] == 1)
    return inventory(list(items.values()))
