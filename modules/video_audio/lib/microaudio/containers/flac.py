# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Контейнер FLAC (нативный поток fLaC)."""
from ..codecs.flac.bitstream import (_flac__BitReader, _flac__decode_frame, _flac__parse_metadata, _flac_decode, _flac_probe, _flac_sniff)
from ..core.common import (DEFAULT, DecodeError, MalformedError)
from ..registry import (Container, Demuxed)

class FlacContainer(Container):
    name = 'flac'

    def sniff(self, data):
        return _flac_sniff(data) == 'flac'

    def probe(self, data, limits=DEFAULT, state=None):
        return _flac_probe(data, limits, state=state)

    def decode(self, data, limits=DEFAULT, state=None):
        return _flac_decode(data, limits, state=state)        # тот же _flac__decode_frame

    def demux(self, data, h):
        si, off = _flac__parse_metadata(h, data)
        pk = []
        pos = off
        while pos < len(data):
            h.grind('flac.demux')
            br = _flac__BitReader(data, h, pos)
            try:
                _flac__decode_frame(br, si, si['channels'], si['bits'], h)
            except (MalformedError, DecodeError):
                break
            end = br.byte_pos()
            if end <= pos:
                break
            pk.append(bytes(data[pos:end]))
            pos = end
        return Demuxed('flac', bytes(data[:off]), pk, len(pk))
