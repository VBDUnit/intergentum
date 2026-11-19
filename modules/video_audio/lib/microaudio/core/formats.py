# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Форматы отсчётов и преобразование между ними (через f64)."""
import array
import math
import struct
from .common import (BIT_SLACK, DEFAULT, Homeostasis, Limits, MalformedError, Track, UnsupportedError, beast, bytes_per_sample, get_format)


def _finite_pcm(value):
    if not math.isfinite(value):
        raise MalformedError('non-finite PCM sample')
    return value


def _read_to_f64(h: Homeostasis, data, fmt: str) -> array.array:
    bps = bytes_per_sample(fmt)
    if len(data) % bps != 0:
        raise MalformedError(f'buffer not aligned to {fmt}')
    n = len(data) // bps
    h.stress(n)
    out = h.alloc_array('d', n)
    if fmt == 'u8':
        for i in range(n):
            out[i] = (data[i] - 128) / 128.0
    elif fmt == 's16':
        unpack = struct.Struct('<h').unpack_from
        inv = 1.0 / 32768.0
        for i in range(n):
            out[i] = unpack(data, i * 2)[0] * inv
    elif fmt == 's24':
        inv = 1.0 / 8388608.0
        for i in range(n):
            o = i * 3
            v = data[o] | data[o + 1] << 8 | data[o + 2] << 16
            if v & 8388608:
                v -= 16777216
            out[i] = v * inv
    elif fmt == 's32':
        unpack = struct.Struct('<i').unpack_from
        inv = 1.0 / 2147483648.0
        for i in range(n):
            out[i] = unpack(data, i * 4)[0] * inv
    elif fmt == 'f32':
        unpack = struct.Struct('<f').unpack_from
        for i in range(n):
            out[i] = _finite_pcm(unpack(data, i * 4)[0])
    elif fmt == 'f64':
        unpack = struct.Struct('<d').unpack_from
        for i in range(n):
            out[i] = _finite_pcm(unpack(data, i * 8)[0])
    else:
        raise UnsupportedError(fmt)
    return out


def _clamp_round(x: float, lo: int, hi: int) -> int:
    if x <= lo:
        return lo
    if x >= hi:
        return hi
    x = _finite_pcm(x)
    return int(x + 0.5) if x >= 0 else -int(-x + 0.5)


def _write_from_f64(h: Homeostasis, samples, fmt: str) -> bytearray:
    bps = bytes_per_sample(fmt)
    n = len(samples)
    h.stress(n)
    out = h.alloc_bytes(n * bps)
    if fmt == 'u8':
        for i in range(n):
            out[i] = _clamp_round(samples[i] * 128.0, -128, 127) + 128
    elif fmt == 's16':
        pack = struct.Struct('<h').pack_into
        for i in range(n):
            pack(out, i * 2, _clamp_round(samples[i] * 32768.0, -32768, 32767))
    elif fmt == 's24':
        for i in range(n):
            v = _clamp_round(samples[i] * 8388608.0, -8388608, 8388607)
            if v < 0:
                v += 16777216
            o = i * 3
            out[o] = v & 255
            out[o + 1] = v >> 8 & 255
            out[o + 2] = v >> 16 & 255
    elif fmt == 's32':
        pack = struct.Struct('<i').pack_into
        for i in range(n):
            pack(out, i * 4, _clamp_round(samples[i] * 2147483648.0, -2147483648, 2147483647))
    elif fmt == 'f32':
        pack = struct.Struct('<f').pack_into
        for i in range(n):
            try:
                pack(out, i * 4, _finite_pcm(samples[i]))
            except OverflowError as error:
                raise MalformedError('PCM sample cannot fit in f32') from error
    elif fmt == 'f64':
        pack = struct.Struct('<d').pack_into
        for i in range(n):
            pack(out, i * 8, _finite_pcm(samples[i]))
    else:
        raise UnsupportedError(fmt)
    return out


def convert(track: Track, target_format: str, limits: Limits=DEFAULT, state=None) -> Track:
    """Track -> новый Track в target_format. Исходный неизменяем.

    Через общий формат f64: точный round-trip int<->int и int<->float с клампом.
    Память -- под потолком кортизола; пик (промежуточный f64 + выход) держит scope."""
    get_format(target_format)
    get_format(track.sample_format)
    bps_in = bytes_per_sample(track.sample_format)
    if len(track.samples) % bps_in != 0:
        raise MalformedError('convert: source buffer unaligned')
    n = len(track.samples) // bps_in
    h = beast(state, limits)
    h.touch('convert')
    h.fear_bits(n, BIT_SLACK, 'convert')
    h.stress(n, 'convert')
    if track.sample_format == target_format:
        buf = h.alloc_bytes(len(track.samples))
        buf[:] = track.samples
        return Track(buf, track.sample_rate, target_format, track.channel_role, dict(track.extra))
    with h.scope():
        f = _read_to_f64(h, track.samples, track.sample_format)
        buf = _write_from_f64(h, f, target_format)
    return Track(buf, track.sample_rate, target_format, track.channel_role, dict(track.extra))
