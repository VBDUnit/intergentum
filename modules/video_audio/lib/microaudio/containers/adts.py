# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Контейнер ADTS (.aac)."""
from ..codecs.aac.decoder import (_aac__ADTS_HEADER, _aac__parse_adts_header, _aac__scan_adts_frames, _aac_adts_to_config, _aac_probe, _aac_sniff)
from ..core.common import (DEFAULT, MalformedError, UnsupportedError)
from ..registry import (Container, Demuxed)

class AdtsContainer(Container):
    """AAC в ADTS (.aac); имя формата -- 'aac'."""
    name = 'aac'

    def sniff(self, data):
        return _aac_sniff(data) == 'aac'

    def probe(self, data, limits=DEFAULT, state=None):
        return _aac_probe(data, limits, state=state)

    def demux(self, data, h):
        hdr = _aac__parse_adts_header(data, 0)
        cfg = _aac_adts_to_config(hdr)
        frames = _aac__scan_adts_frames(data, h)
        if frames == 0:
            raise MalformedError('AAC: no ADTS frames')
        pk = []
        pos = 0
        n = len(data)
        while pos + _aac__ADTS_HEADER <= n:
            try:
                fh = _aac__parse_adts_header(data, pos)
            except (MalformedError, UnsupportedError):
                break
            end = pos + fh['frame_length']
            if end > n:
                break
            pk.append(bytes(data[pos + fh['header_len']:end]))
            pos = end
        return Demuxed('aac', cfg, pk, frames)
