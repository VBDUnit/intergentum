# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Контейнер WAV."""
from ..codecs.wav import (_wav_WAVE_FORMAT_FLOAT, _wav__fmt_tag, _wav__parse_header, _wav_decode, _wav_probe, _wav_sniff)
from ..core.common import (DEFAULT, MalformedError, bytes_per_sample)
from ..core.pcm import (_wav__roles)
from ..registry import (Container, Demuxed)
from ..stream.base import (PcmConfig)

class WavContainer(Container):
    name = 'wav'

    def sniff(self, data):
        return _wav_sniff(data) == 'wav'

    def probe(self, data, limits=DEFAULT, state=None):
        return _wav_probe(data, limits, state=state)

    def decode(self, data, limits=DEFAULT, state=None):
        return _wav_decode(data, limits, state=state)          # оптимизированный путь (срезы)

    def demux(self, data, h):
        fmt, data_off, data_decl, _le, _ce = _wav__parse_header(h, data)
        ch = fmt['channels']
        tag = _wav__fmt_tag(fmt['audio_format'], fmt['bits'])
        bps = bytes_per_sample(tag)
        if ch < 1 or bps <= 0:
            raise MalformedError('bad channel/format geometry')
        is_float = fmt['audio_format'] == _wav_WAVE_FORMAT_FLOAT or tag in ('f32', 'f64')
        cfg = PcmConfig(bits=bps * 8, channels=ch, sample_rate=fmt['sample_rate'], float=is_float,
                        signed=bps != 1, max_packet_samples=4096, channel_roles=tuple(_wav__roles(ch)))
        fb = ch * bps
        usable = (min(data_decl, len(data) - data_off) // fb) * fb
        step = 4096 * fb
        pk = [bytes(data[data_off + o:data_off + min(o + step, usable)]) for o in range(0, usable, step)]
        return Demuxed('pcm', cfg, pk, len(pk))
