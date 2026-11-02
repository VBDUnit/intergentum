# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""microaudio.codecs.opus.stream -- потоковый декодер Opus (по пакетам контейнера) и кодек в реестре.

Конфиг -- OpusHead (RFC 7845 §5.1; он же CodecPrivate в Matroska) или dOps (ISO BMFF / mp4). Выход -- 48 кГц, s16. pre-skip
объявляется в delay_samples (обрезку делает контейнер: Ogg -- здесь же, в OggContainer; mkv/mp4 -- вызывающий).
Усиление вывода (output gain) применяется (RFC 7845 §5.1: декодер SHOULD). Разогрев после перемотки --
80 мс (RFC 7845 §4.6). Многопоточные пакеты (семейства 1 и 255) -- по RFC 7845 §5.1.1.
"""
from ...core.common import (DEFAULT, UnsupportedError, MalformedError)
from ...registry import (Codec)
from ...stream.base import (_StreamDecoder, _STREAM_PACKET_SOFT)
from .header import (_opus_Head, _opus_parse_config)
from .packet import (_opus_split_packet, _opus_split_multistream)
from .decoder import (_opus_Decoder)

_STREAM_PACKET_SOFT['opus'] = 8192
_OPUS_PREROLL_SAMPLES = 3840                         # 80 мс при 48 кГц (RFC 7845 §4.6)


class _OpusStream(_StreamDecoder):
    """Opus (SILK / Hybrid / CELT), семейства маппинга каналов 0, 1 и 255, один или несколько потоков."""
    codec = 'opus'

    def __init__(self, config, limits=DEFAULT, state=None, on_error='raise'):
        super().__init__(limits, state, on_error)
        h = self._h
        h.touch('stream.open.opus')
        if config is None:
            raise UnsupportedError('Opus: stream config (OpusHead) is required')
        head = config if isinstance(config, _opus_Head) else _opus_parse_config(config)
        if head.family not in (0, 1, 255):
            raise UnsupportedError('Opus: channel mapping family %d not supported' % head.family)
        h.fear_value(head.streams, 8, 1, 'opus.streams', power=3)   # 255 потоков -- абсурд для аудио фильма
        self._head = head
        self.sample_rate = 48000
        self.channels = head.channels
        self.channel_roles = list(head.roles)
        self.sample_format = 's16'
        self.max_packet_samples = 5760                # 120 мс (RFC 6716 §3.2.5, правило R5)
        self.max_channels = head.channels
        self.delay_samples = head.pre_skip
        self.preroll_packets = 4
        self.preroll_exact = False
        self.preroll_note = ('Opus: после перемотки -- 80 мс разогрева (RFC 7845 §4.6); состояние CELT/SILK '
                             'сходится (затухающие рекурсии), точное совпадение не гарантируется.')
        self._gain = 10.0 ** (head.gain_q8 / (256.0 * 20.0))
        self._declare_shape()
        self._charge(256 * 1024 * head.streams, 'stream.opus.state')  # ~200 КБ рабочего состояния на поток
        self._reset_state()

    def _reset_state(self):
        hd = self._head
        if hd.streams == 1:
            self._decs = [_opus_Decoder(self.channels)]
        else:                                        # RFC 7845 §5.1.1: сначала связанные (стерео) потоки
            self._decs = [_opus_Decoder(2 if s < hd.coupled else 1) for s in range(hd.streams)]
        self._since_samples = 0
        self._last_pkt = 960

    def _plc(self, h):
        """Потеря пакета: маскировка длиной последнего принятого пакета, по каждому потоку."""
        hd = self._head
        n = self._last_pkt
        h.grind('opus.plc')
        if hd.streams == 1:
            outs = self._decs[0].conceal(n)
        else:
            dec_out = []
            for d in self._decs:
                dec_out.extend(d.conceal(n))
            outs = [list(dec_out[idx]) if idx != 255 else [0.0] * n for idx in hd.mapping]
        k = 32768.0 * self._gain
        return 'f', [[v * k for v in ch] for ch in outs], n

    def _conceal(self):
        return self._plc(self._h)

    def decode(self, packet, out=None):
        """Пустой пакет -- потеря (RFC 6716: кадр длины 0): PLC, результат помечен concealed."""
        r = super().decode(packet, out)
        if len(packet) == 0:
            r.concealed = True
            r.settled = False
        return r

    def _decode_packet(self, packet, h):
        if not packet:
            return self._plc(h)
        hd = self._head
        if hd.streams == 1:
            toc, frames = _opus_split_packet(packet)
            outs = [[] for _ in range(self.channels)]
            for fr in frames:
                h.grind('opus.frame')                 # упорство на кадр (до 48 кадров в пакете)
                chans = self._decs[0].decode_frame(fr, toc)
                for c in range(self.channels):
                    outs[c].extend(chans[c])
        else:
            parts = _opus_split_multistream(packet, hd.streams)
            dec_out = []                             # декодированные каналы в порядке RFC 7845
            n = None
            for s, (toc, frames) in enumerate(parts):
                chs = [[] for _ in range(2 if s < hd.coupled else 1)]
                for fr in frames:
                    h.grind('opus.frame')
                    got = self._decs[s].decode_frame(fr, toc)
                    for c in range(len(chs)):
                        chs[c].extend(got[c])
                if n is None:
                    n = len(chs[0])
                elif len(chs[0]) != n:
                    raise MalformedError('Opus: multistream streams differ in duration')
                dec_out.extend(chs)
            outs = []
            for idx in hd.mapping:                   # 255 -- тишина
                outs.append(list(dec_out[idx]) if idx != 255 else [0.0] * n)
        k = 32768.0 * self._gain
        outs = [[v * k for v in ch] for ch in outs]
        n = len(outs[0]) if outs else 0
        if n:
            self._last_pkt = n
        self._since_samples += n
        self._settled = self._since_samples >= _OPUS_PREROLL_SAMPLES
        return 'f', outs, n


class OpusCodec(Codec):
    name = 'opus'
    stream_class = _OpusStream
