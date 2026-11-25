# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# external-environment
"""Видимые активные DRM-разъёмы и их режимы без смены конфигурации."""
import fcntl
import re
import struct

from ._common import inventory
from ._linux import _entries, _number, _optional

_CARD = re.compile(r'(card[0-9]+)-.+')


def _ioctl(device, command, buffer):
    # hardware-data-source
    request = 0xC0000000 | (len(buffer) << 16) | (ord('d') << 8) | command
    fcntl.ioctl(device, request, buffer)


def _mode(device, connector_id):
    # hardware-data-source
    connector = bytearray(80)
    # count_modes = 1, modes_ptr = NULL: читаем кэш без принудительного опроса выхода.
    struct.pack_into('=I', connector, 32, 1)
    struct.pack_into('=I', connector, 48, connector_id)
    _ioctl(device, 0xA7, connector)
    encoder_id, = struct.unpack_from('=I', connector, 44)
    if not encoder_id:
        return None, None
    encoder = bytearray(20)
    struct.pack_into('=I', encoder, 0, encoder_id)
    _ioctl(device, 0xA6, encoder)
    crtc_id, = struct.unpack_from('=I', encoder, 8)
    if not crtc_id:
        return None, None
    crtc = bytearray(104)
    struct.pack_into('=I', crtc, 12, crtc_id)
    _ioctl(device, 0xA1, crtc)
    valid, = struct.unpack_from('=I', crtc, 32)
    if not valid:
        return None, None
    clock, width, _, _, htotal, _, height, _, _, vtotal, scan, _, flags = struct.unpack_from('=I10H2I', crtc, 36)
    refresh = clock * 1000 / (htotal * vtotal) if htotal and vtotal and clock else None
    if refresh is not None:
        refresh *= 2 if flags & (1 << 4) else 1
        refresh /= (2 if flags & (1 << 5) else 1) * max(1, scan)
    return (width, height), refresh


def _model(entry):
    # hardware-data-source
    try:
        with (entry / 'edid').open('rb') as stream:
            raw = stream.read(128)
    except OSError:
        return None
    if len(raw) != 128 or raw[:8] != b'\x00\xff\xff\xff\xff\xff\xff\x00' or sum(raw) % 256:
        return None
    for start in range(54, 126, 18):
        descriptor = raw[start:start + 18]
        if descriptor[:5] == b'\x00\x00\x00\xfc\x00':
            return descriptor[5:].split(b'\n', 1)[0].decode('ascii', 'replace').strip() or None
    return None


def _current_mode(entry, card):
    # hardware-data-source
    connector = _number(_optional(entry / 'connector_id'))
    if connector:
        try:
            with open('/dev/dri/' + card, 'rb', buffering=0) as device:
                return _mode(device, connector)
        except OSError:
            pass
    return None, None


def read_displays(fields):
    # hardware-data-source
    entries, partial = _entries('/sys/class/drm')
    items = []
    for entry in entries:
        match = _CARD.fullmatch(entry.name)
        if not match:
            continue
        enabled = _optional(entry / 'enabled')
        if enabled is None:
            partial = True
        if enabled != 'enabled':
            continue
        resolution, refresh = _current_mode(entry, match[1]) if fields & {'resolution', 'refresh_hz'} else (None, None)
        model = _model(entry) if 'model' in fields else None
        items.append(dict(resolution=resolution, refresh_hz=refresh, model=model))
    return inventory(items, partial)
