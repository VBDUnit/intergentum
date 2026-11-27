# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# external-environment
"""Резервный источник активного HDR на Windows без DisplayConfig Advanced Color Info 2."""
import ctypes as C

from ._windows import _Guid, _NOT_FOUND, _POINTER, _function, _method, _release
from .fields import normalize

_S32, _U32 = C.c_int32, C.c_uint32
_FACTORY4 = '1bc6ea02-ef36-464f-bf0c-21ca39e5168a'
_ADAPTER = '2411e7e1-12ac-4ccf-bd14-9798e8534dc0'  # IID_IDXGIAdapter из dxgi.h.
_OUTPUT6 = '068346e8-aaec-4b84-add7-137f513f77a1'
_COLOR_SPACES = {0: False, 12: True}  # RGB_FULL_G22_NONE_P709 и RGB_FULL_G2084_NONE_P2020.


class _Luid(C.Structure):
    _fields_ = [('low', _U32), ('high', _S32)]


class _OutputDesc1(C.Structure):
    _fields_ = [('name', C.c_wchar * 32), ('bounds', _S32 * 4), ('attached', _S32), ('rotation', _S32),
                ('monitor', _POINTER), ('bits_per_color', _U32), ('color_space', _S32),
                ('primaries_and_white', C.c_float * 8), ('luminance', C.c_float * 3)]


def _outputs(adapter, gdi_name):
    # hardware-data-source
    enumerate_output = _method(adapter, 7, _S32, _U32, C.POINTER(_POINTER))    # IDXGIAdapter::EnumOutputs.
    matched = None
    for index in range(256):
        output = _POINTER()
        code = enumerate_output(adapter, index, C.byref(output))
        if code & 0xffffffff == _NOT_FOUND:
            return matched
        if code < 0 or not output:
            break
        try:
            desc = _output_description(output)
            if desc is not None and desc.attached and desc.monitor and desc.name.casefold() == gdi_name.casefold():
                if matched is not None:
                    return None
                matched = desc
        finally:
            _release(output)
    return None


def _output_description(output):
    # hardware-data-source
    extended = _POINTER()
    query = _method(output, 0, _S32, C.POINTER(_Guid), C.POINTER(_POINTER))     # IUnknown::QueryInterface.
    if query(output, C.byref(_Guid.parse(_OUTPUT6)), C.byref(extended)) < 0 or not extended:
        return None
    try:
        desc = _OutputDesc1(color_space=-1)
        read = _method(extended, 27, _S32, C.POINTER(_OutputDesc1))             # IDXGIOutput6::GetDesc1.
        return desc if read(extended, C.byref(desc)) >= 0 else None
    finally:
        _release(extended)


def active_color(adapter_luid, gdi_name):
    # hardware-data-source
    try:
        create = _function('dxgi', 'CreateDXGIFactory1', _S32, C.POINTER(_Guid), C.POINTER(_POINTER))
    except (AttributeError, OSError):
        return None, None
    factory, adapter = _POINTER(), _POINTER()
    if create(C.byref(_Guid.parse(_FACTORY4)), C.byref(factory)) < 0 or not factory:
        return None, None
    try:
        find = _method(factory, 26, _S32, _Luid, C.POINTER(_Guid), C.POINTER(_POINTER))
        if find(factory, _Luid(*adapter_luid), C.byref(_Guid.parse(_ADAPTER)), C.byref(adapter)) < 0 or not adapter:
            return None, None
        try:
            desc = _outputs(adapter, gdi_name)
        finally:
            _release(adapter)
    finally:
        _release(factory)
    if desc is None:
        return None, None
    hdr = _COLOR_SPACES.get(desc.color_space)
    # DXGI может подставлять значения стандартного SDR при недостатке данных о выходе.
    return hdr, normalize('bpc', desc.bits_per_color) if hdr is True else None
