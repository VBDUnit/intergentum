# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""microaudio.containers.ogg_pages -- страницы Ogg и сборка пакетов (RFC 3533 §6; RFC 7845 §3).

CRC: полином 0x04C11DB7 (RFC 3533), старший бит первым, начальное значение 0, без финального XOR (проверено
на реальных файлах: единственный совпадающий вариант).
"""
import struct
from ..core.common import (AudioInfo, MalformedError)

_OGG_CRC = []
for _i in range(256):
    _c = _i << 24
    for _ in range(8):
        _c = ((_c << 1) ^ 0x04C11DB7) & 0xFFFFFFFF if _c & 0x80000000 else (_c << 1) & 0xFFFFFFFF
    _OGG_CRC.append(_c)
_OGG_CRC = tuple(_OGG_CRC)
del _i, _c


def _ogg_crc(buf):
    c = 0
    tab = _OGG_CRC
    for b in buf:
        c = ((c << 8) & 0xFFFFFFFF) ^ tab[(c >> 24) ^ b]
    return c


class _ogg_Page:
    __slots__ = ('flags', 'granule', 'serial', 'seq', 'segments', 'body')


def _ogg_pages(data, h):
    """Страницы Ogg по порядку. Страница с неверной CRC пропускается (поиск следующего 'OggS').
    Упорство -- на страницу."""
    n = len(data)
    pos = 0
    while pos + 27 <= n:
        h.grind('ogg.page')
        if data[pos:pos + 4] != b'OggS':
            nxt = data.find(b'OggS', pos + 1)
            if nxt < 0:
                return
            pos = nxt
            continue
        if data[pos + 4] != 0:
            pos += 1
            continue
        nseg = data[pos + 26]
        hl = 27 + nseg
        if pos + hl > n:
            return
        segs = data[pos + 27:pos + hl]
        bl = sum(segs)
        if pos + hl + bl > n:
            return
        h.stress(hl + bl, 'ogg.page')            # проверка CRC -- проход по всей странице
        page = bytearray(data[pos:pos + hl + bl])
        want = struct.unpack_from('<I', page, 22)[0]
        page[22:26] = b'\0\0\0\0'
        if _ogg_crc(page) != want:
            pos += 1
            continue
        p = _ogg_Page()
        p.flags = data[pos + 5]
        p.granule, p.serial, p.seq = struct.unpack_from('<qII', data, pos + 6)
        p.segments = bytes(segs)
        p.body = bytes(data[pos + hl:pos + hl + bl])
        yield p
        pos += hl + bl


def _ogg_packets(data, h):
    """Пакеты логических потоков: (serial, байты, granule страницы или None, eos, bos).
    granule отдаётся с ПОСЛЕДНИМ пакетом, завершившимся на странице (RFC 7845 §4). Правила разрывов
    (RFC 7845 §3): продолжение без начала или с пропуском номера страницы -- отбрасывается."""
    partial = {}                                  # serial -> (bytearray, ожидаемый следующий seq)
    for p in _ogg_pages(data, h):
        s = p.serial
        cont = p.flags & 1
        buf, exp = partial.get(s, (None, None))
        if cont and (buf is None or exp != p.seq):
            buf = None                            # продолжение без начала -- выбросить первый кусок
            skip_first = True
        else:
            skip_first = False
        if not cont and buf is not None:
            buf = None                            # незавершённый пакет не продолжен -- отбросить
        ends = [i for i, v in enumerate(p.segments) if v < 255]
        last_end = ends[-1] if ends else -1
        off = 0
        cur = buf if buf is not None else bytearray()
        dropping = skip_first
        for i, v in enumerate(p.segments):
            if not dropping:
                cur += p.body[off:off + v]
            off += v
            if v < 255:
                if not dropping:
                    yield s, bytes(cur), (p.granule if i == last_end else None), bool(p.flags & 4) and i == last_end, bool(p.flags & 2)
                cur = bytearray()
                dropping = False
        partial[s] = ((cur if (p.segments and p.segments[-1] == 255 and not dropping) else None), (p.seq + 1) & 0xFFFFFFFF)


def _ogg_opus_info(head, last_granule):
    """AudioInfo потока Ogg Opus: длина -- последняя гранула минус pre-skip (RFC 7845 §4), выход декодера --
    s16, 48 кГц."""
    n = max(0, (last_granule or 0) - head.pre_skip)
    return AudioInfo(format='ogg', track_count=head.channels, sample_rate=48000, sample_format='s16',
                     duration_ms=n * 1000.0 / 48000, declared_samples=n, native_output_bytes=n * head.channels * 2,
                     subtype='opus', trailing_bytes=0, pre_skip=head.pre_skip, input_sample_rate=head.input_rate)
