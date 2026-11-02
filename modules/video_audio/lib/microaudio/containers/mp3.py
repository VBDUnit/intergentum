# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Контейнер MP3 (кадры Layer III, ID3v2 в начале пропускается)."""
from ..codecs.mp3.decoder import (_mp3__find_sync, _mp3__is_info_only_frame, _mp3__parse_header, _mp3__skip_id3v2, _mp3_decode, _mp3_probe, _mp3_sniff)
from ..core.common import (DEFAULT, MalformedError)
from ..registry import (Container, Demuxed)

class Mp3Container(Container):
    name = 'mp3'

    def sniff(self, data):
        return _mp3_sniff(data) == 'mp3'

    def probe(self, data, limits=DEFAULT, state=None):
        return _mp3_probe(data, limits, state=state)

    def decode(self, data, limits=DEFAULT, state=None):
        return _mp3_decode(data, limits, state=state)          # тот же _mp3_FrameDecoder

    def demux(self, data, h):
        start = _mp3__skip_id3v2(data, 0)
        pos, hd0 = _mp3__find_sync(data, start, h, len(data))
        if hd0 is None:
            raise MalformedError('MP3: no valid frame found')
        p = pos + hd0.frame_len if _mp3__is_info_only_frame(data, pos, hd0) else pos
        pk = []
        end = len(data)
        while p + 4 <= end:
            h.grind('mp3.scan')
            try:
                hd = _mp3__parse_header(data, p)
            except MalformedError:
                np_, hd2 = _mp3__find_sync(data, p + 1, h, end)
                if hd2 is None:
                    break
                p, hd = np_, hd2
            if hd.frame_len < 4 or p + hd.frame_len > end:
                break
            pk.append(bytes(data[p:p + hd.frame_len]))
            p += hd.frame_len
        return Demuxed('mp3', None, pk, len(pk))
