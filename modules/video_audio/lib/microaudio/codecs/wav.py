# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""WAV (RIFF/WAVE): разбор и запись PCM и float, WAVE_FORMAT_EXTENSIBLE."""
import struct
from ..core.common import (AudioInfo, DEFAULT, DecodeError, Homeostasis, Limits, MalformedError, Sound, Track, UnsupportedError, beast, bytes_per_sample, deinterleave, get_format, interleave)
from ..core.pcm import (_wav__roles)
from ..dsp.tools import (sub)
from ..registry import (Encoder)


_wav_WAVE_FORMAT_PCM = 1

_wav_WAVE_FORMAT_FLOAT = 3

_wav_WAVE_FORMAT_EXTENSIBLE = 65534


def _wav__fmt_tag(audio_format: int, bits: int) -> str:
    """(audio_format, bits) -> тег реестра."""
    if audio_format == _wav_WAVE_FORMAT_PCM:
        return {8: 'u8', 16: 's16', 24: 's24', 32: 's32'}.get(bits) or _wav__bad_bits(bits, 'pcm')
    if audio_format == _wav_WAVE_FORMAT_FLOAT:
        return {32: 'f32', 64: 'f64'}.get(bits) or _wav__bad_bits(bits, 'float')
    raise UnsupportedError(f'WAV audio_format {audio_format} not supported')


def _wav__bad_bits(bits, kind):
    raise UnsupportedError(f'WAV {kind} {bits}-bit not supported')


def _wav_sniff(data: bytes):
    if len(data) >= 12 and data[0:4] == b'RIFF' and (data[8:12] == b'WAVE'):
        return 'wav'
    return None


def _wav__parse_header(h: Homeostasis, data: bytes):
    if len(data) < 12 or data[0:4] != b'RIFF' or data[8:12] != b'WAVE':
        raise MalformedError('not a RIFF/WAVE container')
    riff_size = struct.unpack_from('<I', data, 4)[0]
    container_end = min(8 + riff_size, len(data))
    fmt = None
    data_off = None
    data_decl = None
    last_chunk_end = 12
    off = 12
    while off + 8 <= container_end:
        h.stress(1)
        cid = data[off:off + 4]
        csize = struct.unpack_from('<I', data, off + 4)[0]
        body = off + 8
        if body + csize > len(data):
            if cid == b'data':
                data_off, data_decl = (body, csize)
                last_chunk_end = len(data)
                break
            raise MalformedError(f'chunk {cid!r} overruns input')
        if cid == b'fmt ':
            fmt = _wav__parse_fmt(data, body, csize)
        elif cid == b'data':
            data_off, data_decl = (body, csize)
            last_chunk_end = body + csize
            if fmt is not None:
                break
        advance = csize + (csize & 1)
        off = body + advance
        last_chunk_end = max(last_chunk_end, body + csize)
    if fmt is None:
        raise MalformedError('no fmt chunk')
    if data_off is None:
        raise MalformedError('no data chunk')
    return (fmt, data_off, data_decl, last_chunk_end, container_end)


def _wav__parse_fmt(data: bytes, body: int, csize: int) -> dict:
    if csize < 16:
        raise MalformedError('fmt chunk too small')
    audio_format, channels, sample_rate, _byte_rate, _block_align, bits = struct.unpack_from('<HHIIHH', data, body)
    if audio_format == _wav_WAVE_FORMAT_EXTENSIBLE:
        if csize < 40:
            raise MalformedError('extensible fmt too small')
        sub = struct.unpack_from('<H', data, body + 24)[0]
        audio_format = sub
    return {'audio_format': audio_format, 'channels': channels, 'sample_rate': sample_rate, 'bits': bits}


def _wav_probe(data: bytes, limits: Limits=DEFAULT, state=None) -> AudioInfo:
    h = beast(state, limits)
    h.touch('probe')
    fmt, data_off, data_decl, last_end, container_end = _wav__parse_header(h, data)
    channels = fmt['channels']
    rate = fmt['sample_rate']
    tag = _wav__fmt_tag(fmt['audio_format'], fmt['bits'])
    bps = bytes_per_sample(tag)
    block_align = channels * bps
    if channels < 1 or block_align <= 0:
        raise MalformedError('bad channel/format geometry')
    declared_per_track = data_decl // block_align
    native_output_bytes = channels * declared_per_track * bps
    duration_ms = declared_per_track / rate * 1000.0 if rate > 0 else 0.0
    sub = 'wav-float' if fmt['audio_format'] == _wav_WAVE_FORMAT_FLOAT else 'wav-pcm'
    trailing = max(0, len(data) - last_end)
    h.require_shape(channels, rate, declared_per_track, tag)
    return AudioInfo(format='wav', track_count=channels, sample_rate=rate, sample_format=tag, duration_ms=duration_ms, declared_samples=declared_per_track, native_output_bytes=native_output_bytes, subtype=sub, trailing_bytes=trailing)


def _wav_decode(data: bytes, limits: Limits=DEFAULT, state=None) -> Sound:
    h = beast(state, limits)
    h.touch('decode')
    fmt, data_off, data_decl, last_end, container_end = _wav__parse_header(h, data)
    channels = fmt['channels']
    rate = fmt['sample_rate']
    tag = _wav__fmt_tag(fmt['audio_format'], fmt['bits'])
    bps = bytes_per_sample(tag)
    block_align = channels * bps
    if block_align <= 0:
        raise MalformedError('bad block align')
    declared_per_track = data_decl // block_align
    h.require_shape(channels, rate, declared_per_track, tag)
    available = len(data) - data_off
    if data_decl > available:
        raise MalformedError(f'data chunk truncated: declared {data_decl}, available {available}')
    total = channels * declared_per_track
    usable = declared_per_track * block_align
    pcm = memoryview(data)[data_off:data_off + usable]
    bufs, n_samples = deinterleave(h, pcm, channels, bps)
    if n_samples != declared_per_track:
        raise DecodeError('deinterleave sample count mismatch')
    roles = _wav__roles(channels)
    tracks = [Track(bufs[c], rate, tag, roles[c]) for c in range(channels)]
    return Sound(tracks=tracks, source_format='wav')


def _wav_encode(sound: Sound, options: dict=None, limits: Limits=DEFAULT, state=None) -> bytes:
    options = options or {}
    if not sound.tracks:
        raise MalformedError('encode WAV: no tracks')
    tag = sound.tracks[0].sample_format
    rate = sound.tracks[0].sample_rate
    n0 = sound.tracks[0].sample_count
    for t in sound.tracks:
        if t.sample_format != tag:
            raise MalformedError('encode WAV: tracks differ in sample_format')
        if t.sample_rate != rate:
            raise MalformedError('encode WAV: tracks differ in sample_rate')
        if t.sample_count != n0:
            raise MalformedError('encode WAV: tracks differ in length')
        if not t.is_aligned:
            raise MalformedError('encode WAV: unaligned track buffer')
    sf = get_format(tag)
    bps = sf.bytes_per_sample
    channels = len(sound.tracks)
    audio_format = _wav_WAVE_FORMAT_FLOAT if sf.kind == 'float' else _wav_WAVE_FORMAT_PCM
    bits = sf.bits
    h = beast(state, limits)
    h.touch('encode')
    h.require_shape(channels, rate, n0, tag)
    data = interleave(h, [t.samples for t in sound.tracks], bps)
    block_align = channels * bps
    byte_rate = rate * block_align
    fmt_chunk = struct.pack('<HHIIHH', audio_format, channels, rate, byte_rate, block_align, bits)
    data_size = len(data)
    pad = data_size & 1
    riff_size = 4 + (8 + len(fmt_chunk)) + (8 + data_size) + pad
    total = 8 + riff_size
    out = h.alloc_bytes(total)
    pos = 0

    def put(b):
        nonlocal pos
        out[pos:pos + len(b)] = b
        pos += len(b)
    put(b'RIFF')
    put(struct.pack('<I', riff_size))
    put(b'WAVE')
    put(b'fmt ')
    put(struct.pack('<I', len(fmt_chunk)))
    put(fmt_chunk)
    put(b'data')
    put(struct.pack('<I', data_size))
    put(data)
    if pad:
        put(b'\x00')
    return bytes(out)


class WavEncoder(Encoder):
    name = 'wav'

    def encode(self, sound, options=None, limits=DEFAULT, state=None):
        return _wav_encode(sound, options or {}, limits, state=state)
