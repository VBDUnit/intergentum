# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""TOC и упаковка кадров Opus: RFC 6716 §3.1 (Table 2), §3.2.1-§3.2.5, §3.4 (правила R1-R7),
RFC 8251 §4 (паддинг), приложение B (самоограниченные пакеты), RFC 7845 §5.1.1 (многопоточные).
"""
from ...core.common import (MalformedError)

# RFC 6716 §3.1, Table 2: config -> (режим, полоса, длительность кадра в отсчётах 48 кГц)
_OPUS_CONFIGS = tuple(
    [('silk', bw, d) for bw in ('nb', 'mb', 'wb') for d in (480, 960, 1920, 2880)] +
    [('hybrid', bw, d) for bw in ('swb', 'fb') for d in (480, 960)] +
    [('celt', bw, d) for bw in ('nb', 'wb', 'swb', 'fb') for d in (120, 240, 480, 960)])
_OPUS_MAX_FRAME_BYTES = 1275            # §3.2.1, правило R2
_OPUS_MAX_PACKET_SAMPLES = 5760         # §3.2.5, правило R5: 120 мс на 48 кГц


class _opus_Toc:
    """Разобранный TOC-байт (§3.1): config (5 бит), стерео (1 бит), код упаковки (2 бита)."""
    __slots__ = ('config', 'stereo', 'code', 'mode', 'bandwidth', 'frame_samples')

    def __init__(self, byte):
        self.config = byte >> 3
        self.stereo = (byte >> 2) & 1
        self.code = byte & 3
        self.mode, self.bandwidth, self.frame_samples = _OPUS_CONFIGS[self.config]


def _opus_frame_length(data, pos, limit):
    """§3.2.1: длина кадра одним или двумя байтами -> (длина, новая позиция)."""
    if pos >= limit:
        raise MalformedError('Opus: frame length byte missing')
    b = data[pos]
    if b < 252:
        return b, pos + 1
    if pos + 1 >= limit:
        raise MalformedError('Opus: second frame length byte missing')
    return data[pos + 1] * 4 + b, pos + 2


def _opus_split_packet(data):
    """Пакет -> (TOC, [байты кадров]). Нарушение R1-R7 -> MalformedError (§3.4: такой пакет не
    обрабатывается как нормальный). Кадр длины 0 -- пустые байты (DTX/потеря, §3.2.1)."""
    n = len(data)
    if n < 1:
        raise MalformedError('Opus: empty packet [R1]')
    toc = _opus_Toc(data[0])
    code = toc.code
    if code == 0:                                     # §3.2.2
        size = n - 1
        if size > _OPUS_MAX_FRAME_BYTES:
            raise MalformedError('Opus: frame longer than 1275 bytes [R2]')
        return toc, [bytes(data[1:])]
    if code == 1:                                     # §3.2.3
        if (n - 1) & 1:
            raise MalformedError('Opus: code 1 packet with odd payload [R3]')
        half = (n - 1) // 2
        if half > _OPUS_MAX_FRAME_BYTES:
            raise MalformedError('Opus: frame longer than 1275 bytes [R2]')
        return toc, [bytes(data[1:1 + half]), bytes(data[1 + half:])]
    if code == 2:                                     # §3.2.4
        n1, pos = _opus_frame_length(data, 1, n)
        rest = n - pos
        if n1 > rest:
            raise MalformedError('Opus: code 2 first frame longer than payload [R4]')
        if rest - n1 > _OPUS_MAX_FRAME_BYTES:
            raise MalformedError('Opus: frame longer than 1275 bytes [R2]')
        return toc, [bytes(data[pos:pos + n1]), bytes(data[pos + n1:])]
    # code 3 -- §3.2.5
    if n < 2:
        raise MalformedError('Opus: code 3 packet shorter than 2 bytes [R6,R7]')
    fc = data[1]
    vbr = fc >> 7
    has_pad = (fc >> 6) & 1
    count = fc & 0x3F
    if count == 0:
        raise MalformedError('Opus: code 3 with zero frames [R5]')
    if count * toc.frame_samples > _OPUS_MAX_PACKET_SAMPLES:
        raise MalformedError('Opus: packet longer than 120 ms [R5]')
    pos = 2
    pad = 0                                           # P: байты размера паддинга + сам паддинг
    if has_pad:
        # RFC 8251 §4 / RFC 6716 §3.2.5: байт 255 = 254 байта паддинга плюс продолжение в
        # следующем байте. Цикл ограничен длиной пакета: каждый шаг съедает байт.
        while True:
            if pos >= n:
                raise MalformedError('Opus: padding length runs past packet end [R6,R7]')
            b = data[pos]
            pos += 1
            pad += 1 + (254 if b == 255 else b)
            if b != 255:
                break
        if pad > n - 2:
            raise MalformedError('Opus: padding longer than packet [R6,R7]')
    end = n - (pad - (pos - 2))                        # конец полезных данных (до хвостового паддинга)
    if end < pos:
        raise MalformedError('Opus: padding longer than packet [R6,R7]')
    frames = []
    if not vbr:
        room = end - pos
        if room % count:
            raise MalformedError('Opus: CBR code 3 payload not a multiple of frame count [R6]')
        each = room // count
        if each > _OPUS_MAX_FRAME_BYTES:
            raise MalformedError('Opus: frame longer than 1275 bytes [R2]')
        for i in range(count):
            frames.append(bytes(data[pos + i * each:pos + (i + 1) * each]))
        return toc, frames
    lengths = []
    for _ in range(count - 1):
        ln, pos = _opus_frame_length(data, pos, end)
        lengths.append(ln)
    total = sum(lengths)
    if total > end - pos:
        raise MalformedError('Opus: VBR frame lengths exceed payload [R7]')
    last = end - pos - total
    if last > _OPUS_MAX_FRAME_BYTES:
        raise MalformedError('Opus: frame longer than 1275 bytes [R2]')
    for ln in lengths:
        frames.append(bytes(data[pos:pos + ln]))
        pos += ln
    frames.append(bytes(data[pos:end]))
    return toc, frames


def _opus_split_selfdelim(data, pos, end):
    """RFC 6716 Appendix B: самоограниченный пакет в data[pos:end]. Перед данными первого кадра --
    дополнительная длина (одно- или двухбайтовая, §3.2.1): код 0 -- длина кадра, код 1 -- длина каждого из
    двух, код 2 -- длина второго, CBR код 3 -- длина каждого, VBR код 3 -- длина последнего.
    -> (TOC, [кадры], позиция после пакета)."""
    if pos >= end:
        raise MalformedError('Opus: self-delimited packet missing [R1]')
    toc = _opus_Toc(data[pos])
    code = toc.code
    p = pos + 1
    if code == 0:
        ln, p = _opus_frame_length(data, p, end)
        if ln > _OPUS_MAX_FRAME_BYTES or p + ln > end:
            raise MalformedError('Opus: self-delimited frame length invalid')
        return toc, [bytes(data[p:p + ln])], p + ln
    if code == 1:
        ln, p = _opus_frame_length(data, p, end)
        if ln > _OPUS_MAX_FRAME_BYTES or p + 2 * ln > end:
            raise MalformedError('Opus: self-delimited frame length invalid')
        return toc, [bytes(data[p:p + ln]), bytes(data[p + ln:p + 2 * ln])], p + 2 * ln
    if code == 2:
        n1, p = _opus_frame_length(data, p, end)
        n2, p = _opus_frame_length(data, p, end)
        if n1 > _OPUS_MAX_FRAME_BYTES or n2 > _OPUS_MAX_FRAME_BYTES or p + n1 + n2 > end:
            raise MalformedError('Opus: self-delimited frame length invalid')
        return toc, [bytes(data[p:p + n1]), bytes(data[p + n1:p + n1 + n2])], p + n1 + n2
    if p >= end:
        raise MalformedError('Opus: code 3 frame count byte missing')
    fc = data[p]
    p += 1
    vbr, has_pad, count = fc >> 7, (fc >> 6) & 1, fc & 0x3F
    if count == 0 or count * toc.frame_samples > _OPUS_MAX_PACKET_SAMPLES:
        raise MalformedError('Opus: bad code 3 frame count [R5]')
    pad = 0
    if has_pad:
        while True:
            if p >= end:
                raise MalformedError('Opus: padding length runs past packet end')
            b = data[p]
            p += 1
            pad += 254 if b == 255 else b
            if b != 255:
                break
    lens = []
    if vbr:
        for _ in range(count - 1):
            ln, p = _opus_frame_length(data, p, end)
            lens.append(ln)
        last, p = _opus_frame_length(data, p, end)
        lens.append(last)
    else:
        ln, p = _opus_frame_length(data, p, end)
        lens = [ln] * count
    if any(ln > _OPUS_MAX_FRAME_BYTES for ln in lens) or p + sum(lens) + pad > end:
        raise MalformedError('Opus: self-delimited code 3 lengths exceed packet')
    frames = []
    for ln in lens:
        frames.append(bytes(data[p:p + ln]))
        p += ln
    return toc, frames, p + pad


def _opus_split_multistream(data, streams):
    """RFC 7845 §5.1.1 / RFC 6716 Appendix B: пакет из streams потоков -- первые streams-1 самоограниченные,
    последний -- обычный. -> [(TOC, [кадры]) по потокам]."""
    out = []
    pos = 0
    n = len(data)
    for _ in range(streams - 1):
        toc, frames, pos = _opus_split_selfdelim(data, pos, n)
        out.append((toc, frames))
    out.append(_opus_split_packet(bytes(data[pos:])))
    return out
