# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""microaudio.codecs.opus.header -- заголовки Opus: OpusHead (Ogg, Matroska CodecPrivate), OpusTags.

RFC 7845 §5.1 (ID header), §5.1.1 (маппинг каналов, семейства 0/1/255); dOps -- «Encapsulation of Opus
in ISO Base Media File Format» §4.3.2.
"""
import struct
from ...core.common import (MalformedError, UnsupportedError)

_OPUS_VORBIS_ROLES = {                      # RFC 7845 §5.1.1.2: порядок каналов семейства 1 (Vorbis)
    1: ('mono',),
    2: ('left', 'right'),
    3: ('left', 'center', 'right'),
    4: ('front_left', 'front_right', 'rear_left', 'rear_right'),
    5: ('front_left', 'front_center', 'front_right', 'rear_left', 'rear_right'),
    6: ('front_left', 'front_center', 'front_right', 'rear_left', 'rear_right', 'lfe'),
    7: ('front_left', 'front_center', 'front_right', 'side_left', 'side_right', 'rear_center', 'lfe'),
    8: ('front_left', 'front_center', 'front_right', 'side_left', 'side_right', 'rear_left', 'rear_right', 'lfe'),
}


class _opus_Head:
    """Разобранный OpusHead."""
    __slots__ = ('version', 'channels', 'pre_skip', 'input_rate', 'gain_q8', 'family', 'streams', 'coupled',
                 'mapping', 'roles')


def _opus_parse_head(data):
    """RFC 7845 §5.1: OpusHead -> _opus_Head. Нарушения -> MalformedError / UnsupportedError."""
    b = bytes(data)
    if len(b) < 19 or b[:8] != b'OpusHead':
        raise MalformedError('OpusHead: bad magic or too short')
    h = _opus_Head()
    h.version = b[8]
    if h.version >> 4:                                   # §5.1 п.2: старшие 4 бита -- несовместимая версия
        raise UnsupportedError('OpusHead: incompatible version %d' % h.version)
    h.channels = b[9]
    if h.channels == 0:
        raise MalformedError('OpusHead: zero channels')
    h.pre_skip, h.input_rate, h.gain_q8, h.family = struct.unpack_from('<HIhB', b, 10)
    if h.family == 0:
        if h.channels > 2:
            raise MalformedError('OpusHead: family 0 allows 1 or 2 channels')
        h.streams, h.coupled = 1, h.channels - 1
        h.mapping = tuple(range(h.channels))
    else:
        if len(b) < 21 + h.channels:
            raise MalformedError('OpusHead: channel mapping table truncated')
        h.streams, h.coupled = b[19], b[20]
        h.mapping = tuple(b[21:21 + h.channels])
        if h.streams == 0 or h.coupled > h.streams or h.streams + h.coupled > 255:
            raise MalformedError('OpusHead: bad stream/coupled counts')
        for idx in h.mapping:
            if idx != 255 and idx >= h.streams + h.coupled:
                raise MalformedError('OpusHead: mapping index out of range')
        if h.family == 1 and not 1 <= h.channels <= 8:
            raise MalformedError('OpusHead: family 1 allows 1..8 channels')
    if h.family in (0, 1):
        h.roles = _OPUS_VORBIS_ROLES[h.channels]
    else:
        h.roles = tuple('ch%d' % i for i in range(h.channels))
    return h


def _opus_parse_dops(data):
    """«Encapsulation of Opus in ISO BMFF» §4.3.2: Opus Specific Box ('dOps') -> _opus_Head. Поля те же, что у
    OpusHead (RFC 7845), но big-endian и без магии. Принимается и бокс целиком (размер + 'dOps'), и содержимое."""
    b = bytes(data)
    if len(b) >= 8 and b[4:8] == b'dOps':
        b = b[8:]
    if len(b) < 11:
        raise MalformedError('dOps: too short')
    if b[0] != 0:
        raise UnsupportedError('dOps: unsupported version %d' % b[0])
    ch = b[1]
    pre, rate, gain, fam = struct.unpack_from('>HIhB', b, 2)
    head = b'OpusHead' + bytes([1, ch]) + struct.pack('<HIhB', pre, rate, gain, fam)
    if fam != 0:
        if len(b) < 13 + ch:
            raise MalformedError('dOps: channel mapping table truncated')
        head += bytes(b[11:13 + ch])
    return _opus_parse_head(head)


def _opus_parse_config(data):
    """Конфиг потока Opus: OpusHead (Ogg, Matroska CodecPrivate) или dOps (ISO BMFF / mp4)."""
    b = bytes(data)
    if b[:8] == b'OpusHead':
        return _opus_parse_head(b)
    return _opus_parse_dops(b)


