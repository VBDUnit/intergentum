# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сырой PCM из контейнера (mp4 sowt/twos/lpcm/ipcm, mkv A_PCM/*) как кодек потокового входа."""
from ..core.common import (ArgumentError, DEFAULT, MalformedError, UnsupportedError)
from ..core.pcm import (_flac__wav_roles)
from ..registry import (Codec)
from ..stream.base import (PcmConfig, _StreamDecoder)

# --------------------------------------------------------------------------- PCM
def _pcm_target_format(c):
    if c.float:
        if c.bits == 32:
            return 'f32'
        if c.bits == 64:
            return 'f64'
        raise UnsupportedError('PCM: float %d bit not supported' % c.bits)
    return {8: 'u8', 16: 's16', 24: 's24', 32: 's32'}.get(c.bits) or _raise_unsup('PCM: %d bit integer not supported' % c.bits)


def _raise_unsup(msg):
    raise UnsupportedError(msg)


class _PcmStream(_StreamDecoder):
    """Сырой PCM: деинтерливинг + порядок байт + знак -> наши форматы без потерь
    (8->u8, 16->s16, 24->s24, 32->s32, float32->f32, float64->f64). Срезы -- на уровне C."""
    codec = 'pcm'

    def __init__(self, config, limits=DEFAULT, state=None, on_error='raise'):
        super().__init__(limits, state, on_error)
        h = self._h
        h.touch('stream.open.pcm')
        if not isinstance(config, PcmConfig):
            raise ArgumentError('PCM stream config must be PcmConfig')
        c = config
        for v, nm in ((c.bits, 'bits'), (c.channels, 'channels'), (c.sample_rate, 'sample_rate'),
                      (c.max_packet_samples, 'max_packet_samples')):
            h.fear_bits(v, 40, 'pcm.' + nm)       # длинные числа из API -- до арифметики
        if c.channels < 1 or c.sample_rate < 1 or c.max_packet_samples < 1:
            raise MalformedError('PCM: nonsensical config')
        self._cfg = c
        self.sample_format = _pcm_target_format(c)
        self._bps = c.bits // 8
        self.sample_rate = c.sample_rate
        self.channels = c.channels
        self.max_channels = c.channels
        if c.channel_roles:
            if len(c.channel_roles) != c.channels:
                raise MalformedError('PCM: channel_roles length != channels')
            self.channel_roles = list(c.channel_roles)
        else:
            self.channel_roles = list(_flac__wav_roles(c.channels))
        self.max_packet_samples = c.max_packet_samples
        self.preroll_note = 'PCM: состояния нет, перемотка точна.'
        self._declare_shape()

    def _reset_state(self):
        pass

    def _conceal_len(self):
        return self._last_n or 0

    def _decode_packet(self, packet, h):
        c = self._cfg
        bps = self._bps
        ch = c.channels
        fb = bps * ch
        if len(packet) % fb:
            raise MalformedError('PCM: packet %d bytes is not a whole number of frames (%d)' % (len(packet), fb))
        ns = len(packet) // fb
        outs = []
        for k in range(ch):
            if bps == 1:
                seg = packet[k::ch]
                if c.signed:
                    seg = seg.translate(_PCM_S8_TO_U8)
                outs.append(seg)
                continue
            parts = [packet[k * bps + j::fb] for j in range(bps)]
            if c.big_endian:
                parts.reverse()
            b = bytearray(ns * bps)
            for j in range(bps):
                b[j::bps] = parts[j]
            outs.append(bytes(b))
        return 'b', outs, ns


_PCM_S8_TO_U8 = bytes((i + 128) & 255 for i in range(256))


class PcmCodec(Codec):
    name = 'pcm'
    stream_class = _PcmStream
