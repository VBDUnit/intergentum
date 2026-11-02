# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Декодер MP3 (MPEG-1/2/2.5 Layer III): заголовки кадров, поиск синхронизации, Xing/VBRI, покадровый декод."""
import struct
from .spectral import (_MP3_LAYOUT, _MP3_LONG, _mp3__Bits, _mp3__Synth, _mp3__antialias, _mp3__dequantize, _mp3__huffman,
                       _mp3__hybrid, _mp3__parse_side_info, _mp3__reorder, _mp3__scalefactors_lsf,
                       _mp3__scalefactors_mpeg1, _mp3__stereo)
from .tables import (_mp3_SR_INDEX)
from ...core.common import (AudioInfo, BATCH, DEFAULT, Homeostasis, Limits, MalformedError, Sound, Track, UnsupportedError, beast)


_mp3__BITRATE_V1_L3 = [0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, -1]

_mp3__BITRATE_V2_L3 = [0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160, -1]

_mp3__SAMPLERATE = {3: [44100, 48000, 32000, 0], 2: [22050, 24000, 16000, 0], 0: [11025, 12000, 8000, 0]}

_mp3__SAMPLES_PER_FRAME = {3: 1152, 2: 576, 0: 576}


def _mp3_sniff(data) -> str | None:
    off = _mp3__skip_id3v2(data, 0)
    if off + 2 <= len(data) and data[off] == 255 and (data[off + 1] & 224 == 224):
        try:
            _mp3__parse_header(data, off)
            return 'mp3'
        except MalformedError:
            return None
    if data[:3] == b'ID3':
        return 'mp3'
    return None


def _mp3__skip_id3v2(data, off):
    if off + 10 <= len(data) and data[off:off + 3] == b'ID3':
        size = (data[off + 6] & 127) << 21 | (data[off + 7] & 127) << 14 | (data[off + 8] & 127) << 7 | data[off + 9] & 127
        return off + 10 + size
    return off


class _mp3__Header:
    __slots__ = ('version', 'layer', 'bitrate', 'sample_rate', 'padding', 'channel_mode', 'mode_ext', 'channels', 'samples', 'frame_len', 'side_info_len', 'protected')

    def __repr__(self):
        return f'<MP3 v{self.version} {self.bitrate}kbps {self.sample_rate}Hz {self.channels}ch len={self.frame_len}>'


def _mp3__parse_header(data, off) -> _mp3__Header:
    if off + 4 > len(data):
        raise MalformedError('MP3: truncated frame header')
    h = struct.unpack_from('>I', data, off)[0]
    if h >> 21 & 2047 != 2047:
        raise MalformedError('MP3: bad frame sync')
    ver_bits = h >> 19 & 3
    layer_bits = h >> 17 & 3
    if ver_bits == 1:
        raise MalformedError('MP3: reserved MPEG version')
    if layer_bits != 1:
        raise MalformedError('MP3: not Layer III')
    bitrate_idx = h >> 12 & 15
    sr_idx = h >> 10 & 3
    padding = h >> 9 & 1
    channel_mode = h >> 6 & 3
    mode_ext = h >> 4 & 3
    if bitrate_idx == 0 or bitrate_idx == 15:
        raise MalformedError('MP3: free/bad bitrate not supported')
    if sr_idx == 3:
        raise MalformedError('MP3: reserved sample rate')
    table = _mp3__BITRATE_V1_L3 if ver_bits == 3 else _mp3__BITRATE_V2_L3
    bitrate = table[bitrate_idx]
    sample_rate = _mp3__SAMPLERATE[ver_bits][sr_idx]
    samples = _mp3__SAMPLES_PER_FRAME[ver_bits]
    channels = 1 if channel_mode == 3 else 2
    hd = _mp3__Header()
    hd.version = ver_bits
    hd.layer = 3
    hd.bitrate = bitrate
    hd.sample_rate = sample_rate
    hd.padding = padding
    hd.channel_mode = channel_mode
    hd.mode_ext = mode_ext
    hd.channels = channels
    hd.samples = samples
    hd.protected = h >> 16 & 1 == 0
    slot = samples // 8
    hd.frame_len = slot * bitrate * 1000 // sample_rate + padding
    if hd.frame_len < 4:
        raise MalformedError('MP3: implausible frame length')
    if ver_bits == 3:
        hd.side_info_len = 17 if channels == 1 else 32
    else:
        hd.side_info_len = 9 if channels == 1 else 17
    return hd


def _mp3__find_sync(data, off, h: Homeostasis, limit_end):
    """Ищет следующий валидный кадровый заголовок с off. B-стресс по байту."""
    local = 0
    pos = off
    end = min(limit_end, len(data) - 4)
    while pos <= end:
        if data[pos] == 255 and data[pos + 1] & 224 == 224:
            try:
                hd = _mp3__parse_header(data, pos)
                return (pos, hd)
            except MalformedError:
                pass
        pos += 1
        local += 1
        if local >= BATCH:
            h.stress(local)
            local = 0
    if local:
        h.stress(local)
    return (None, None)


def _mp3__read_vbr_header(data, frame_off, hd: _mp3__Header):
    """Возвращает (total_frames|None, is_vbr) из Xing/Info/VBRI первого кадра."""
    xoff = frame_off + 4 + hd.side_info_len
    if xoff + 8 <= len(data) and data[xoff:xoff + 4] in (b'Xing', b'Info'):
        is_vbr = data[xoff:xoff + 4] == b'Xing'
        flags = struct.unpack_from('>I', data, xoff + 4)[0]
        p = xoff + 8
        frames = None
        if flags & 1:
            if p + 4 <= len(data):
                frames = struct.unpack_from('>I', data, p)[0]
            p += 4
        return (frames, is_vbr)
    voff = frame_off + 4 + 32
    if voff + 26 <= len(data) and data[voff:voff + 4] == b'VBRI':
        frames = struct.unpack_from('>I', data, voff + 14)[0]
        return (frames, True)
    return (None, False)


def _mp3__is_info_only_frame(data, frame_off, hd: _mp3__Header) -> bool:
    xoff = frame_off + 4 + hd.side_info_len
    return xoff + 4 <= len(data) and data[xoff:xoff + 4] in (b'Xing', b'Info', b'VBRI') or (frame_off + 4 + 32 + 4 <= len(data) and data[frame_off + 4 + 32:frame_off + 4 + 36] == b'VBRI')


def _mp3_probe(data, limits: Limits=DEFAULT, state=None) -> AudioInfo:
    h = beast(state, limits)
    h.touch('probe')
    start = _mp3__skip_id3v2(data, 0)
    pos, hd = _mp3__find_sync(data, start, h, len(data))
    if hd is None:
        raise MalformedError('MP3: no valid frame found')
    sample_rate = hd.sample_rate
    channels = hd.channels
    fmt = 's16'
    total_frames, is_vbr = _mp3__read_vbr_header(data, pos, hd)
    samples_per_frame = hd.samples
    if total_frames is not None:
        declared_samples = total_frames * samples_per_frame
        subtype = 'mp3-vbr' if is_vbr else 'mp3-cbr'
    else:
        count, vbr = _mp3__count_frames(data, pos, h, limits)
        declared_samples = count * samples_per_frame
        subtype = 'mp3-vbr' if vbr else 'mp3-cbr'
    duration_ms = declared_samples / sample_rate * 1000.0 if sample_rate > 0 else 0.0
    native = channels * declared_samples * 2
    h.require_shape(channels, sample_rate, declared_samples, fmt)
    return AudioInfo(format='mp3', track_count=channels, sample_rate=sample_rate, sample_format=fmt, duration_ms=duration_ms, declared_samples=declared_samples, native_output_bytes=native, subtype=subtype, trailing_bytes=0)


def _mp3__count_frames(data, pos, h: Homeostasis, limits: Limits):
    """Шагает по кадрам, считает их и детектит VBR. B-стресс по кадру."""
    count = 0
    first_br = None
    vbr = False
    end = len(data)
    while pos + 4 <= end:
        h.stress(1)
        h.grind('mp3.scan')
        try:
            hd = _mp3__parse_header(data, pos)
        except MalformedError:
            np, hd2 = _mp3__find_sync(data, pos + 1, h, end)
            if hd2 is None:
                break
            pos, hd = (np, hd2)
        if first_br is None:
            first_br = hd.bitrate
        elif hd.bitrate != first_br:
            vbr = True
        count += 1
        if hd.frame_len < 4:
            break
        pos += hd.frame_len
    return (count, vbr)


def _mp3__wav_roles(channels):
    if channels == 1:
        return ['mono']
    if channels == 2:
        return ['left', 'right']
    return [f'ch{i}' for i in range(channels)]

_mp3__DSP_TICKS_PER_GRCH = 70000        # цена синтеза гранулы одного канала (серотонин)

_MP3_RESERVOIR_MAX = 511                 # main_data_begin: 9 бит MPEG-1 (8 бит LSF) -- столько байт назад


class _mp3_FrameDecoder:
    """Межкадровое состояние Layer III: резервуар бит, наложение IMDCT, банк синтеза.
    Один код для файла (_mp3_decode) и потока (open_stream('mp3')): поток = файл по построению.
    decode_frame() отдаёт всегда spf отсчётов на канал: кадр без накопленного резервуара --
    тишина той же длины, число отсчётов не сбивается."""
    __slots__ = ('version', 'channels', 'rate', 'reservoir', 'overlap', 'synth', 'last_ok')

    def __init__(self):
        self.version = None
        self.channels = 0
        self.rate = 0
        self.last_ok = False
        self.reset()

    def reset(self):
        self.reservoir = bytearray()
        self.overlap = [[(0.0,) * 18 for _ in range(32)] for _ in range(2)]
        self.synth = [_mp3__Synth(), _mp3__Synth()]

    def decode_frame(self, data, fpos, hd, h):
        """Кадр по смещению fpos (заголовок hd разобран) -> список int16 по каналам.
        MalformedError -- повреждённые основные данные (резервуар уже продвинут)."""
        mpeg1 = hd.version == 3
        channels = hd.channels
        spf = hd.samples
        sfreq = _mp3_SR_INDEX[hd.sample_rate]
        si_off = fpos + 4 + (2 if hd.protected else 0)
        md_off = si_off + hd.side_info_len
        md_end = fpos + hd.frame_len
        out = [[0] * spf for _ in range(channels)]
        mdb, scfsi, grans = _mp3__parse_side_info(data, si_off, channels, mpeg1)
        joint = channels == 2 and hd.channel_mode == 1
        ms = joint and bool(hd.mode_ext & 2)
        intensity = joint and bool(hd.mode_ext & 1)
        res = self.reservoir
        begin = len(res) - mdb
        res += data[md_off:md_end]
        self.last_ok = begin >= 0
        try:
            if begin < 0:
                return out                       # резервуар ещё не накоплен (начало, после reset)
            with h.scope():
                br = _mp3__Bits(bytes(res[begin:]))
                prev_sf = [None, None]
                for gr, row in enumerate(grans):
                    spectra = []
                    tops = []
                    for c in range(channels):
                        g = row[c]
                        start = br.pos
                        if mpeg1:
                            _mp3__scalefactors_mpeg1(br, g, gr, scfsi[c], prev_sf[c])
                            prev_sf[c] = g.sf_long
                        else:
                            _mp3__scalefactors_lsf(br, g, intensity and c == 1)
                        q, nz = _mp3__huffman(br, g, sfreq, start, h)
                        spectra.append(_mp3__dequantize(q, nz, g, sfreq))
                        tops.append(nz)
                        h.stress(_mp3__DSP_TICKS_PER_GRCH, 'mp3.granule')
                    if channels == 2 and (ms or intensity):
                        _mp3__stereo(spectra[0], spectra[1], row[0], row[1], ms, intensity, sfreq, mpeg1)
                        tops = [max(tops)] * 2
                    for c in range(channels):
                        g = row[c]
                        xr = spectra[c]
                        kind = g.kind
                        if kind != _MP3_LONG:
                            xr = _mp3__reorder(xr, _MP3_LAYOUT[sfreq][kind][1])
                        _mp3__antialias(xr, kind, tops[c])
                        _mp3__hybrid(xr, g, self.overlap[c], tops[c])
                        pcm = [0.0] * 576
                        self.synth[c].run(xr, pcm, 0)
                        oc = out[c]
                        base = gr * 576
                        for k in range(576):
                            v = pcm[k] * 32768.0
                            si = int(v + 0.5) if v >= 0 else int(v - 0.5)
                            oc[base + k] = 32767 if si > 32767 else (-32768 if si < -32768 else si)
            return out
        finally:
            if len(res) > _MP3_RESERVOIR_MAX:
                del res[:-_MP3_RESERVOIR_MAX]


def _mp3_decode(data, limits: Limits=DEFAULT, state=None) -> Sound:
    """Полный декод Layer III -> Sound (дорожки s16).

    MPEG-1 (44100/48000/32000 Гц, 2 гранулы) и MPEG-2/2.5 LSF (22050/24000/
    16000/11025/12000/8000 Гц, 1 гранула). Спектральная часть -- по ISO/IEC 11172-3 / 13818-3
    (spectral.py). Смешанные блоки MPEG-2/2.5 не поддержаны (кадр -- тишина той же длины).
    Покадровая часть -- _mp3_FrameDecoder (общая с потоковым входом).
    """
    h = beast(state, limits)
    h.touch('decode')
    start = _mp3__skip_id3v2(data, 0)
    pos, hd0 = _mp3__find_sync(data, start, h, len(data))
    if hd0 is None:
        raise MalformedError('MP3: no valid frame found')
    version = hd0.version
    spf = hd0.samples
    end = len(data)
    p = pos
    if _mp3__is_info_only_frame(data, pos, hd0):
        p = pos + hd0.frame_len
    frames = []
    while p + 4 <= end:
        h.stress(1)
        h.grind('mp3.scan')
        try:
            hd = _mp3__parse_header(data, p)
        except MalformedError:
            np_, hd2 = _mp3__find_sync(data, p + 1, h, end)
            if hd2 is None:
                break
            p, hd = (np_, hd2)
        if hd.version != version:
            raise UnsupportedError('MP3: streams mixing MPEG versions are not supported')
        if hd.frame_len < 4 or p + hd.frame_len > end:
            break
        frames.append((p, hd))
        p += hd.frame_len
    if not frames:
        raise MalformedError('MP3: no decodable frames')
    channels = frames[0][1].channels
    rate = frames[0][1].sample_rate
    total = len(frames) * spf
    h.require_shape(channels, rate, total, 's16')
    outs = [h.alloc_bytes(total * 2) for _ in range(channels)]
    fd = _mp3_FrameDecoder()
    samp_off = 0
    for fpos, hd in frames:
        if hd.channels != channels:
            raise UnsupportedError('MP3: switching between mono and stereo inside a file is not supported')
        try:
            pcm = fd.decode_frame(data, fpos, hd, h)
        except MalformedError:
            pcm = None
        if pcm is not None:
            for c in range(channels):
                struct.pack_into('<%dh' % spf, outs[c], samp_off * 2, *pcm[c])
        samp_off += spf
    roles = _mp3__wav_roles(channels)
    tracks = [Track(outs[c], rate, 's16', roles[c]) for c in range(channels)]
    return Sound(tracks=tracks, source_format='mp3')
