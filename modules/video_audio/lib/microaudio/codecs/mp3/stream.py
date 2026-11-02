# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Потоковый декодер MP3 по пакетам контейнера и кодек в реестре."""
from .decoder import (_mp3_FrameDecoder, _mp3__is_info_only_frame, _mp3__parse_header, _mp3__wav_roles)
from ...core.common import (DEFAULT, MalformedError)
from ...registry import (Codec)
from ...stream.base import (StreamInfo, _StreamDecoder)

# --------------------------------------------------------------------------- MP3
def _mp3__worst_preroll(version, channels, sample_rate):
    """Разогрев MP3 после reset: резервуар (main_data_begin <= 511 байт MPEG-1, <= 255 MPEG-2/2.5)
    должен накопиться из полезной нагрузки предыдущих кадров + 1 кадр перекрытия IMDCT/синтеза.
    Худший случай -- минимальный законный битрейт версии (VBR может до него опуститься)."""
    mpeg1 = version == 3
    max_back = 511 if mpeg1 else 255
    min_br = 32 if mpeg1 else 8
    coef = 144 if mpeg1 else 72
    frame = coef * min_br * 1000 // sample_rate
    side = (17 if channels == 1 else 32) if mpeg1 else (9 if channels == 1 else 17)
    payload = max(1, frame - 4 - 2 - side)            # с CRC -- хуже
    return -(-max_back // payload) + 1


class _Mp3Stream(_StreamDecoder):
    """MP3 (Layer III) по пакетам: пакет = один или несколько целых кадров."""
    codec = 'mp3'

    def __init__(self, config=None, limits=DEFAULT, state=None, on_error='raise'):
        super().__init__(limits, state, on_error)
        h = self._h
        h.touch('stream.open.mp3')
        self.sample_format = 's16'
        self.max_packet_samples = 1152
        self.max_channels = 2
        self.preroll_packets = _mp3__worst_preroll(2, 2, 24000)   # до первого кадра: худший случай
        self.preroll_exact = True
        self.preroll_note = ('MP3: разогрев = худший случай резервуара для версии/каналов/частоты '
                             '(минимальный битрейт) + 1 кадр перекрытия; после него бит в бит.')
        self._declare_shape()
        self._charge(8192 + 2 * 32 * 18 * 8 + 2 * 1024 * 8 + 4096, 'stream.state.mp3')
        self._fd = _mp3_FrameDecoder()

    def _reset_state(self):
        self._fd.reset()

    def _update_settled(self):
        self._settled = self._good >= 2          # резервуар полон и перекрытие от полного кадра

    def _conceal_len(self):
        return self._last_n or 1152

    def _decode_packet(self, packet, h):
        pos = 0
        n = len(packet)
        outs = None
        total = 0
        while pos + 4 <= n:
            hd = _mp3__parse_header(packet, pos)
            if pos + hd.frame_len > n:
                raise MalformedError('MP3: frame truncated in packet')
            if _mp3__is_info_only_frame(packet, pos, hd):
                pos += hd.frame_len               # Xing/Info -- метаданные, не звук (как decode())
                continue
            fd = self._fd
            if fd.version is None or hd.channels != fd.channels or hd.sample_rate != fd.rate or hd.version != fd.version:
                first = fd.version is None
                if not first:
                    fd.reset()                    # смена формата -- разрыв состояния
                fd.version, fd.channels, fd.rate = hd.version, hd.channels, hd.sample_rate
                self.sample_rate = hd.sample_rate
                self.channels = hd.channels
                self.channel_roles = list(_mp3__wav_roles(hd.channels))
                self.preroll_packets = _mp3__worst_preroll(hd.version, hd.channels, hd.sample_rate)
                self._fmt_changed = True
            pcm = fd.decode_frame(packet, pos, hd, h)
            self._good = self._good + 1 if fd.last_ok else 0
            if outs is None:
                outs = [list(c) for c in pcm]
            else:
                if total + hd.samples > self.max_packet_samples:
                    raise MalformedError('MP3: packet holds more samples than max_packet_samples')
                for c in range(len(outs)):
                    outs[c].extend(pcm[c])
            total += hd.samples
            pos += hd.frame_len
        if outs is None:
            return 'i', [[] for _ in range(max(1, self.channels))], 0
        return 'i', outs, total


class Mp3Codec(Codec):
    name = 'mp3'
    stream_class = _Mp3Stream

    def probe_stream(self, config, first_packet, h, limits=DEFAULT):
        info = StreamInfo('mp3', 0, 0, [], 's16', 1152, 2, 0, _mp3__worst_preroll(2, 2, 24000), True,
                          'MP3: формат известен только по кадру.')
        if first_packet is not None:
            hd = _mp3__parse_header(bytes(first_packet), 0)
            info.sample_rate = hd.sample_rate
            info.channels = hd.channels
            info.channel_roles = list(_mp3__wav_roles(hd.channels))
            info.preroll_packets = _mp3__worst_preroll(hd.version, hd.channels, hd.sample_rate)
            info.preroll_note = 'MP3: разогрев -- худший случай резервуара + 1 кадр перекрытия.'
        return info
