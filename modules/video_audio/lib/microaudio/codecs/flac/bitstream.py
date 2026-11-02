# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""FLAC: метаданные, заголовок кадра, подкадры (constant/verbatim/fixed/LPC), остаток Райса."""
import struct
from ...core.common import (AudioInfo, DEFAULT, DecodeError, Homeostasis, Limits, MalformedError, Sound, Track, UnsupportedError, beast, bytes_per_sample)
from ...core.pcm import (_flac__wav_roles)


_flac__FLAC_MARKER = b'fLaC'

_flac__BLOCKSIZE_TABLE = {1: 192, 2: 576, 3: 1152, 4: 2304, 5: 4608, 8: 256, 9: 512, 10: 1024, 11: 2048, 12: 4096, 13: 8192, 14: 16384, 15: 32768}

_flac__SAMPLERATE_TABLE = {1: 88200, 2: 176400, 3: 192000, 4: 8000, 5: 16000, 6: 22050, 7: 24000, 8: 32000, 9: 44100, 10: 48000, 11: 96000}

_flac__BITDEPTH_TABLE = {1: 8, 2: 12, 4: 16, 5: 20, 6: 24, 7: 32}


def _flac_sniff(data) -> str | None:
    if len(data) >= 4 and data[0:4] == _flac__FLAC_MARKER:
        return 'flac'
    return None


class _flac__BitReader:
    __slots__ = ('data', 'pos', 'end', 'acc', 'nbits', 'h')

    def __init__(self, data, h: Homeostasis, start: int):
        self.data = data
        self.pos = start
        self.end = len(data)
        self.acc = 0
        self.nbits = 0
        self.h = h

    def _refill(self):
        """Подкачка до 7 байт разом. Аккумулятор маскируется до живых бит: иначе он рос бы на
        весь кадр, и каждый сдвиг копировал бы десятки тысяч бит (декод стал бы квадратичным)."""
        pos = self.pos
        if pos >= self.end:
            raise MalformedError('FLAC: bit reader past end of input')
        k = self.end - pos
        if k > 7:
            k = 7
        nb = self.nbits
        self.acc = (self.acc & ((1 << nb) - 1)) << (8 * k) | int.from_bytes(self.data[pos:pos + k], 'big')
        self.pos = pos + k
        self.nbits = nb + 8 * k

    def read_uint(self, n: int) -> int:
        if n == 0:
            return 0
        while self.nbits < n:
            self._refill()
        self.nbits -= n
        return self.acc >> self.nbits & (1 << n) - 1

    def read_sint(self, n: int) -> int:
        v = self.read_uint(n)
        if n and v >> n - 1 & 1:
            v -= 1 << n
        return v

    def read_unary(self) -> int:
        """Число нулевых бит до единичного. Счёт через bit_length (без цикла по битам).
        Враждебная длинная серия нулей ограничена длиной входа; заряжаем её батчами по
        прочитанным байтам, честный короткий унарный код -- бесплатно (атом)."""
        count = 0
        while True:
            nb = self.nbits
            if nb:
                w = self.acc & ((1 << nb) - 1)
                if w:
                    z = nb - w.bit_length()
                    self.nbits = nb - z - 1
                    return count + z
                count += nb
                self.nbits = 0
                if count >= 4096:
                    self.h.stress(count, 'flac.unary')
            self._refill()

    def align_byte(self):
        self.nbits -= self.nbits % 8

    def byte_pos(self) -> int:
        """Текущая байтовая позиция (должна вызываться на границе байта)."""
        return self.pos - self.nbits // 8


def _flac__parse_metadata(h: Homeostasis, data):
    """Обходит метаблоки (B-политика), возвращает (streaminfo_dict, audio_off)."""
    if len(data) < 4 or data[0:4] != _flac__FLAC_MARKER:
        raise MalformedError('not a FLAC stream')
    off = 4
    streaminfo = None
    while True:
        h.stress(1)
        h.grind('flac.meta')
        if off + 4 > len(data):
            raise MalformedError('FLAC: truncated metadata header')
        b0 = data[off]
        last = b0 & 128 != 0
        btype = b0 & 127
        size = data[off + 1] << 16 | data[off + 2] << 8 | data[off + 3]
        body = off + 4
        if body + size > len(data):
            raise MalformedError('FLAC: metadata block overruns input')
        if btype == 0:
            if size < 34:
                raise MalformedError('FLAC: streaminfo too small')
            streaminfo = _flac__read_streaminfo(data, body)
        elif btype == 127:
            raise MalformedError('FLAC: forbidden metadata type 127')
        off = body + size
        if last:
            break
    if streaminfo is None:
        raise MalformedError('FLAC: no streaminfo block')
    return (streaminfo, off)


def _flac__read_streaminfo(data, o):
    min_bs = data[o] << 8 | data[o + 1]
    max_bs = data[o + 2] << 8 | data[o + 3]
    min_fs = data[o + 4] << 16 | data[o + 5] << 8 | data[o + 6]
    max_fs = data[o + 7] << 16 | data[o + 8] << 8 | data[o + 9]
    x = int.from_bytes(data[o + 10:o + 18], 'big')
    sample_rate = x >> 44 & 1048575
    channels = (x >> 41 & 7) + 1
    bits = (x >> 36 & 31) + 1
    total_samples = x & 68719476735
    return {'min_block': min_bs, 'max_block': max_bs, 'min_frame': min_fs, 'max_frame': max_fs, 'sample_rate': sample_rate, 'channels': channels, 'bits': bits, 'total_samples': total_samples}


def _flac__bits_to_format(bits: int) -> str:
    if 1 <= bits <= 16:
        return 's16'
    if 17 <= bits <= 24:
        return 's24'
    if 25 <= bits <= 32:
        return 's32'
    raise UnsupportedError(f'FLAC bit depth {bits} unsupported')


def _flac__read_frame_header(br: _flac__BitReader, si: dict):
    sync = br.read_uint(14)
    if sync != 16382:
        raise MalformedError('FLAC: bad frame sync')
    if br.read_uint(1) != 0:
        raise MalformedError('FLAC: frame header reserved bit set')
    blocking_strategy = br.read_uint(1)
    bs_code = br.read_uint(4)
    sr_code = br.read_uint(4)
    ch_assign = br.read_uint(4)
    bd_code = br.read_uint(3)
    if br.read_uint(1) != 0:
        raise MalformedError('FLAC: frame header reserved bit2 set')
    _flac__read_utf8_number(br)
    if bs_code == 0:
        raise MalformedError('FLAC: reserved block size code 0')
    elif bs_code == 6:
        block_size = br.read_uint(8) + 1
    elif bs_code == 7:
        block_size = br.read_uint(16) + 1
    else:
        block_size = _flac__BLOCKSIZE_TABLE[bs_code]
    if sr_code == 0:
        sample_rate = si['sample_rate']
    elif sr_code == 12:
        sample_rate = br.read_uint(8) * 1000
    elif sr_code == 13:
        sample_rate = br.read_uint(16)
    elif sr_code == 14:
        sample_rate = br.read_uint(16) * 10
    elif sr_code == 15:
        raise MalformedError('FLAC: forbidden sample rate code 15')
    else:
        sample_rate = _flac__SAMPLERATE_TABLE[sr_code]
    if bd_code == 0:
        bits = si['bits']
    elif bd_code in _flac__BITDEPTH_TABLE:
        bits = _flac__BITDEPTH_TABLE[bd_code]
    else:
        raise MalformedError(f'FLAC: reserved bit depth code {bd_code}')
    if ch_assign < 8:
        channels = ch_assign + 1
        decorr = 'independent'
    elif ch_assign == 8:
        channels, decorr = (2, 'left_side')
    elif ch_assign == 9:
        channels, decorr = (2, 'right_side')
    elif ch_assign == 10:
        channels, decorr = (2, 'mid_side')
    else:
        raise MalformedError(f'FLAC: reserved channel assignment {ch_assign}')
    br.read_uint(8)
    return (block_size, sample_rate, channels, bits, decorr)


def _flac__read_utf8_number(br: _flac__BitReader):
    """Считывает UTF-8-подобный coded number; возвращает значение (не нужно)."""
    b0 = br.read_uint(8)
    if b0 < 128:
        return b0
    n = 0
    mask = 128
    while b0 & mask:
        n += 1
        mask >>= 1
    if n < 2 or n > 7:
        raise MalformedError('FLAC: bad UTF-8 coded number')
    val = b0 & 255 >> n + 1
    for _ in range(n - 1):
        cont = br.read_uint(8)
        if cont & 192 != 128:
            raise MalformedError('FLAC: bad UTF-8 continuation')
        val = val << 6 | cont & 63
    return val


def _flac__read_subframe(br: _flac__BitReader, h: Homeostasis, block_size: int, bit_depth: int):
    """Возвращает list[int] длиной block_size (восстановленные сэмплы канала)."""
    if br.read_uint(1) != 0:
        raise MalformedError('FLAC: subframe header pad bit set')
    stype = br.read_uint(6)
    wasted = 0
    if br.read_uint(1):
        wasted = br.read_unary() + 1
    eff_bits = bit_depth - wasted
    if eff_bits <= 0:
        raise MalformedError('FLAC: subframe effective bit depth <= 0')
    if stype == 0:
        val = br.read_sint(eff_bits)
        h.stress(block_size)
        out = h.alloc_array('q', block_size)
        for i in range(block_size):
            out[i] = val
    elif stype == 1:
        h.stress(block_size)
        out = h.alloc_array('q', block_size)
        for i in range(block_size):
            out[i] = br.read_sint(eff_bits)
    elif 8 <= stype <= 12:
        order = stype - 8
        out = _flac__read_fixed(br, h, block_size, eff_bits, order)
    elif stype >= 32:
        order = (stype & 31) + 1
        out = _flac__read_lpc(br, h, block_size, eff_bits, order)
    else:
        raise MalformedError(f'FLAC: reserved subframe type {stype}')
    if wasted:
        for i in range(block_size):
            out[i] <<= wasted
    return out


def _flac__read_fixed(br, h, block_size, bits, order):
    if order > block_size:
        raise MalformedError('FLAC: fixed order > block size')
    h.stress(order)
    out = h.alloc_array('q', block_size)
    for i in range(order):
        out[i] = br.read_sint(bits)
    _flac__read_residual(br, h, out, block_size, order)
    if order == 1:
        for i in range(1, block_size):
            out[i] += out[i - 1]
    elif order == 2:
        for i in range(2, block_size):
            out[i] += 2 * out[i - 1] - out[i - 2]
    elif order == 3:
        for i in range(3, block_size):
            out[i] += 3 * out[i - 1] - 3 * out[i - 2] + out[i - 3]
    elif order == 4:
        for i in range(4, block_size):
            out[i] += 4 * out[i - 1] - 6 * out[i - 2] + 4 * out[i - 3] - out[i - 4]
    return out


def _flac__read_lpc(br, h, block_size, bits, order):
    if order > block_size:
        raise MalformedError('FLAC: LPC order > block size')
    h.stress(order)
    out = h.alloc_array('q', block_size)
    for i in range(order):
        out[i] = br.read_sint(bits)
    precision = br.read_uint(4) + 1
    if precision == 16:
        raise MalformedError('FLAC: forbidden LPC precision')
    shift = br.read_sint(5)
    if shift < 0:
        raise MalformedError('FLAC: negative LPC shift')
    coeffs = [br.read_sint(precision) for _ in range(order)]
    _flac__read_residual(br, h, out, block_size, order)
    for i in range(order, block_size):
        acc = 0
        for j in range(order):
            acc += coeffs[j] * out[i - 1 - j]
        out[i] += acc >> shift
    h.stress(block_size * order // 8 + block_size)
    return out


def _flac__read_residual(br, h, out, block_size, order):
    method = br.read_uint(2)
    if method >= 2:
        raise MalformedError(f'FLAC: reserved residual method {method}')
    param_bits = 4 if method == 0 else 5
    escape = 15 if method == 0 else 31
    part_order = br.read_uint(4)
    n_parts = 1 << part_order
    if block_size % n_parts != 0:
        raise MalformedError('FLAC: block size not divisible by partitions')
    part_len = block_size // n_parts
    if part_len <= 0 or (part_len <= order and n_parts == 1 and (part_len < order)):
        pass
    idx = order
    for p in range(n_parts):
        h.stress(1)
        count = part_len - order if p == 0 else part_len
        if count < 0:
            raise MalformedError('FLAC: partition shorter than predictor order')
        param = br.read_uint(param_bits)
        if param == escape:
            nbits = br.read_uint(5)
            h.stress(count)
            if nbits == 0:
                for _ in range(count):
                    out[idx] = 0
                    idx += 1
            else:
                for _ in range(count):
                    out[idx] = br.read_sint(nbits)
                    idx += 1
        else:
            h.stress(count, 'flac.residual')   # вес раздела наперёд, атом дёшев
            ru = br.read_unary
            rd = br.read_uint
            for _ in range(count):
                q = ru()
                v = q << param | rd(param) if param else q
                out[idx] = v >> 1 ^ -(v & 1)
                idx += 1
    if idx != block_size:
        raise DecodeError('FLAC: residual length mismatch')


def _flac__decorrelate(decorr, subs):
    """In-place восстановление L/R (без новых буферов)."""
    if decorr == 'independent':
        return subs
    a, b = (subs[0], subs[1])
    n = len(a)
    if decorr == 'left_side':
        for i in range(n):
            b[i] = a[i] - b[i]
    elif decorr == 'right_side':
        for i in range(n):
            a[i] = b[i] + a[i]
    elif decorr == 'mid_side':
        for i in range(n):
            s = b[i]
            m = a[i] << 1 | s & 1
            a[i] = m + s >> 1
            b[i] = m - s >> 1
    return [a, b]

_flac__RANGE = {'s16': (-32768, 32767), 's24': (-8388608, 8388607), 's32': (-2147483648, 2147483647)}


def _flac__packer(fmt):
    if fmt == 's16':
        st = struct.Struct('<h').pack_into
        return (lambda buf, off, v: st(buf, off, v), 2)
    if fmt == 's32':
        st = struct.Struct('<i').pack_into
        return (lambda buf, off, v: st(buf, off, v), 4)

    def pack_s24(buf, off, v):
        if v < 0:
            v += 16777216
        buf[off] = v & 255
        buf[off + 1] = v >> 8 & 255
        buf[off + 2] = v >> 16 & 255
    return (pack_s24, 3)


def _flac_probe(data, limits: Limits=DEFAULT, state=None) -> AudioInfo:
    h = beast(state, limits)
    h.touch('probe')
    si, _ = _flac__parse_metadata(h, data)
    fmt = _flac__bits_to_format(si['bits'])
    bps = bytes_per_sample(fmt)
    total = si['total_samples']
    rate = si['sample_rate']
    channels = si['channels']
    native = channels * total * bps
    duration = total / rate * 1000.0 if rate > 0 else 0.0
    h.require_shape(channels, rate if rate > 0 else 1, total, fmt)
    return AudioInfo(format='flac', track_count=channels, sample_rate=rate, sample_format=fmt, duration_ms=duration, declared_samples=total, native_output_bytes=native, subtype='flac', trailing_bytes=0)


def _flac_decode(data, limits: Limits=DEFAULT, state=None) -> Sound:
    h = beast(state, limits)
    h.touch('decode')
    si, audio_off = _flac__parse_metadata(h, data)
    channels = si['channels']
    rate = si['sample_rate']
    bits = si['bits']
    fmt = _flac__bits_to_format(bits)
    bps = bytes_per_sample(fmt)
    total = si['total_samples']
    h.require_shape(channels, rate if rate > 0 else 1, total, fmt)
    pack = [_flac__packer(fmt) for _ in range(channels)]
    known = total > 0
    if known:
        outs = [h.alloc_bytes(total * bps) for _ in range(channels)]
    else:
        outs = [h.alloc_bytes(0) for _ in range(channels)]
    offs = [0] * channels
    br = _flac__BitReader(data, h, audio_off)
    produced = 0
    frames = 0
    while True:
        if known and produced >= total:
            break
        if br.pos >= br.end and br.nbits == 0:
            break
        br.align_byte()
        if br.pos >= br.end and br.nbits < 8:
            break
        h.stress(1)
        h.grind('flac.frames')
        frames += 1
        with h.scope():
            bsz, chans = _flac__decode_frame(br, si, channels, bits, h)
            for c in range(channels):
                packer, cb = pack[c]
                buf = outs[c]
                off = offs[c]
                need = off + bsz * cb
                if need > len(buf):
                    if known:
                        raise MalformedError('FLAC: decoded samples exceed declared total')
                    grow = need - len(buf)
                    h.charge(grow)
                    buf.extend(b'\x00' * grow)
                    outs[c] = buf
                src = chans[c]
                lo, hi = _flac__RANGE[fmt]
                for i in range(bsz):
                    v = src[i]
                    if v < lo or v > hi:
                        raise MalformedError('FLAC: decoded sample out of range for bit depth')
                    packer(buf, off, v)
                    off += cb
                offs[c] = off
        produced += bsz
    roles = _flac__wav_roles(channels)
    tracks = []
    for c in range(channels):
        buf = outs[c]
        used = offs[c]
        if used != len(buf):
            buf = buf[:used]
        tracks.append(Track(buf, rate, fmt, roles[c]))
    if known and produced != total:
        raise DecodeError(f'FLAC: produced {produced} != declared {total} samples')
    return Sound(tracks=tracks, source_format='flac')


def _flac__decode_frame(br, si, channels, bits, h):
    """Кадр FLAC. Отсчёты копятся в массивах int64: значение битого кадра, не влезающее в 64 бита
    (огромный остаток, сдвиг wasted bits, сумма предсказателя), даёт OverflowError при записи --
    это и есть признак повреждения."""
    try:
        return _flac__decode_frame_body(br, si, channels, bits, h)
    except OverflowError:
        raise MalformedError('FLAC: sample value out of 64-bit range (corrupt frame)') from None


def _flac__decode_frame_body(br, si, channels, bits, h):
    """Один кадр FLAC с текущей позиции битридера -> (block_size, [int-отсчёты по каналам]).
    Общий для файла (_flac_decode) и потока (open_stream('flac')). Межкадрового состояния
    у FLAC нет -> перемотка точна без разогрева."""
    bsz, frate, fch, fbits, decorr = _flac__read_frame_header(br, si)
    if fch != channels:
        raise DecodeError('FLAC: frame channel count changed')
    if fbits != bits:
        raise DecodeError('FLAC: frame bit depth changed')
    subs = []
    for c in range(channels):
        cb = fbits
        if decorr == 'left_side' and c == 1:
            cb = fbits + 1
        elif decorr == 'right_side' and c == 0:
            cb = fbits + 1
        elif decorr == 'mid_side' and c == 1:
            cb = fbits + 1
        subs.append(_flac__read_subframe(br, h, bsz, cb))
    chans = _flac__decorrelate(decorr, subs)
    br.align_byte()
    br.read_uint(16)
    return bsz, chans
