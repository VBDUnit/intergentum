# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""microaudio.containers.ogg -- контейнер Ogg (RFC 3533) с Opus (RFC 7845)."""
from ..core.common import (DEFAULT, MalformedError, UnsupportedError, Track, Sound, beast)
from ..registry import (Container, Demuxed)
from .ogg_pages import (_ogg_packets)
from ..codecs.opus.header import (_opus_parse_head)


class OggContainer(Container):
    """Ogg: Opus читается (первый логический поток Opus; RFC 7845), прочее (Vorbis, FLAC-в-Ogg) --
    распознаётся, но не поддержано (UnsupportedError)."""
    name = 'ogg'

    def sniff(self, data):
        return bytes(data[:4]) == b'OggS'

    def _opus_stream(self, data, h):
        serial = None
        head = None
        pkts = []
        last_granule = None
        for s, pkt, gran, eos, bos in _ogg_packets(data, h):
            if serial is None:
                if pkt[:8] == b'OpusHead':
                    serial = s
                    head = _opus_parse_head(pkt)
                    continue
                if bos:
                    continue                          # другой поток (не Opus) -- пропускаем
                continue
            if s != serial:
                continue
            if not pkts and pkt[:8] == b'OpusTags':
                pkts.append(None)                     # метка: теги прочитаны
                continue
            pkts.append(pkt)
            if gran is not None and gran >= 0:
                last_granule = gran
            if eos:
                break
        if head is None:
            raise UnsupportedError('Ogg: no Opus stream (Vorbis / FLAC in Ogg not supported yet)')
        pkts = [p for p in pkts if p is not None]
        return head, pkts, last_granule

    def probe(self, data, limits=DEFAULT, state=None):
        h = beast(state, limits)
        h.touch('probe.ogg')
        head, pkts, last = self._opus_stream(data, h)
        return {'format': 'ogg', 'codec': 'opus', 'sample_rate': 48000, 'channels': head.channels,
                'pre_skip': head.pre_skip, 'input_sample_rate': head.input_rate,
                'duration_samples': max(0, (last or 0) - head.pre_skip)}

    def demux(self, data, h):
        head, pkts, last = self._opus_stream(data, h)
        return Demuxed('opus', head, pkts, len(pkts) * 6)   # до 120 мс на пакет -> 6 x 960 грубо

    def decode(self, data, limits=DEFAULT, state=None):
        h = beast(state, limits)
        head, pkts, last = self._opus_stream(data, h)
        snd = self.decode_generic(data, limits, h)
        skip = head.pre_skip                               # RFC 7845 §4.2: отбросить pre-skip
        keep = None
        if last is not None:
            keep = max(0, last - skip)                     # RFC 7845 §4.4: обрезка конца по granule
        tracks = []
        for t in snd.tracks:
            bps = t.bytes_per_sample
            raw = bytes(t.samples)[skip * bps:]
            if keep is not None:
                raw = raw[:keep * bps]
            tracks.append(Track(bytearray(raw), t.sample_rate, t.sample_format, t.channel_role))
        return Sound(tracks=tracks, source_format='ogg')
