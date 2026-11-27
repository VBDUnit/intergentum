# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# external-environment
"""Топология и текущий диапазон сигнала через установленный драйвер NVIDIA."""
import ctypes as C
from dataclasses import dataclass
from functools import cache

from ._windows import _dll
from .fields import MAX_SURROUND_PANELS

_U32, _S32, _U8 = C.c_uint32, C.c_int32, C.c_uint8
_INCOMPATIBLE_VERSION = -9
_MOSAIC_NOT_ACTIVE = -176
_COLOR_GET = 1
_AUTOMATIC_RANGE = 0xff
_RANGES = {0: 'full', 1: 'limited'}  # NV_DYNAMIC_RANGE_VESA, NV_DYNAMIC_RANGE_CEA.


class _Rect(C.Structure):
    _fields_ = [(name, _U32) for name in ('left', 'top', 'right', 'bottom')]


class _ColorData2(C.Structure):
    _fields_ = [('format', _U8), ('colorimetry', _U8), ('dynamic_range', _U8)]


class _ColorData5(C.Structure):
    _fields_ = _ColorData2._fields_ + [('bpc', _S32), ('policy', _S32), ('depth', _S32)]


_COLOR_HEADER = [('version', _U32), ('size', C.c_uint16), ('command', _U8)]


class _Color2(C.Structure):
    _fields_ = _COLOR_HEADER + [('data', _ColorData2)]


class _Color5(C.Structure):
    _fields_ = _COLOR_HEADER + [('data', _ColorData5)]


class _GridDisplay2(C.Structure):
    _fields_ = [('version', _U32), ('id', _U32), ('overlap_x', _S32), ('overlap_y', _S32),
                ('rotation', _S32), ('clone_group', _U32), ('pixel_shift', _S32)]


class _DisplaySetting1(C.Structure):
    _fields_ = [(name, _U32) for name in ('version', 'width', 'height', 'bpp', 'frequency')]


class _Grid2(C.Structure):
    _fields_ = [('version', _U32), ('rows', _U32), ('columns', _U32), ('count', _U32), ('flags', _U32),
                ('displays', _GridDisplay2 * MAX_SURROUND_PANELS), ('setting', _DisplaySetting1)]


@dataclass(frozen=True)
class _Driver:
    library: object
    display_id: object
    viewports: object
    color: object
    grids: object


def _version(layout, version):
    return C.sizeof(layout) | version << 16  # MAKE_NVAPI_VERSION.


@cache
def _driver():
    # hardware-data-source
    filename = 'nvapi64.dll' if C.sizeof(C.c_void_p) == 8 else 'nvapi.dll'
    library = _dll(filename)
    query = C.CFUNCTYPE(C.c_void_p, _U32)(('nvapi_QueryInterface', library))

    def resolve(code, *args):
        address = query(code)
        return C.CFUNCTYPE(_S32, *args)(address) if address else None

    initialize = resolve(0x0150e828)
    display_id = resolve(0xae457190, C.c_char_p, C.POINTER(_U32))
    if initialize is None or display_id is None or initialize() != 0:
        raise OSError('NVAPI cannot be initialized')
    return _Driver(library, display_id, resolve(0xdc6dc8d3, _U32, _U32, _U32, C.POINTER(_Rect), C.POINTER(_U8)),
                   resolve(0x92f9d80d, _U32, C.c_void_p), resolve(0xdf2887af, C.POINTER(_Grid2), C.POINTER(_U32)))


def display_id(gdi_name):
    # hardware-data-source
    try:
        read = _driver().display_id
        name = gdi_name.encode('ascii')
    except (OSError, AttributeError, UnicodeEncodeError):
        return None
    identifier = _U32()
    return identifier.value if read(name, C.byref(identifier)) == 0 and identifier.value else None


def viewports(identifier):
    # hardware-data-source
    read = _driver().viewports
    if read is None:
        return None, None
    native = (_Rect * MAX_SURROUND_PANELS)()
    bezel = _U8(0xff)
    status = read(identifier, 0, 0, native, C.byref(bezel))
    if status == _MOSAIC_NOT_ACTIVE:
        return (), None
    if status != 0:
        return None, None
    regions = []
    for area in native:
        coords = (area.left, area.top, area.right, area.bottom)
        if any(coords):
            if area.right <= area.left or area.bottom <= area.top:
                return None, None
            regions.append(coords)
    return (regions, bool(bezel.value) if bezel.value in (0, 1) else None) if regions else (None, None)


def _output_range(read, identifier):
    # hardware-data-source
    for layout, version in ((_Color5, 5), (_Color2, 2)):
        packet = layout(version=_version(layout, version), size=C.sizeof(layout), command=_COLOR_GET)
        packet.data.dynamic_range = _AUTOMATIC_RANGE
        status = read(identifier, C.byref(packet))
        if status != _INCOMPATIBLE_VERSION:
            return _RANGES.get(packet.data.dynamic_range) if status == 0 else None
    return None


def _grid_members(read, identifier, panel_count):
    # hardware-data-source
    count = _U32()
    if read(None, C.byref(count)) != 0 or not 0 < count.value <= MAX_SURROUND_PANELS:
        return ()
    grids = (_Grid2 * count.value)()
    for grid in grids:
        grid.version = _version(_Grid2, 2)
    if read(grids, C.byref(count)) != 0 or not 0 < count.value <= len(grids):
        return ()
    matched = []
    for grid in grids[:count.value]:
        if grid.count == panel_count == grid.rows * grid.columns:
            members = {panel.id for panel in grid.displays[:grid.count]}
            if identifier in members and len(members) == panel_count and 0 not in members:
                matched.append(members)
    return matched[0] if len(matched) == 1 else ()


def quantization_range(identifier, surround, panel_count):
    driver = _driver()
    if driver.color is None:
        return None
    if not surround:
        return _output_range(driver.color, identifier)
    if panel_count is None or driver.grids is None:
        return None
    values = {_output_range(driver.color, panel) for panel in _grid_members(driver.grids, identifier, panel_count)}
    return values.pop() if len(values) == 1 else None
