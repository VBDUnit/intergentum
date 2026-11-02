# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Потоковый декодер FLAC по пакетам контейнера и кодек в реестре."""
from .bitstream import (_flac__BitReader, _flac__FLAC_MARKER, _flac__RANGE, _flac__bits_to_format, _flac__decode_frame, _flac__parse_metadata)
from ...core.common import (DEFAULT, MalformedError)
from ...core.pcm import (_flac__wav_roles)
from ...registry import (Codec)
from ...stream.base import (_StreamDecoder)

# --------------------------------------------------------------------------- FLAC
class _FlacStream(_StreamDecoder):
    """FLAC по пакетам: config = блоки метаданных (с маркером fLaC или без; mp4 dfLa -- после
    4 байт version/flags тоже принимается). Пакет = кадр(ы) FLAC. Межкадрового состояния нет."""
    codec = 'flac'

    def __init__(self, config, limits=DEFAULT, state=None, on_error='raise'):
        super().__init__(limits, state, on_error)
        h = self._h
        h.touch('stream.open.flac')
        si = _flac__streaminfo_from_config(bytes(config), h)
        self._si = si
        self._bits = si['bits']
        self.sample_format = _flac__bits_to_format(si['bits'])
        self.sample_rate = si['sample_rate']
        self.channels = si['channels']
        self.max_channels = si['channels']
        self.channel_roles = list(_flac__wav_roles(si['channels']))
        mb = si['max_block'] or 65535
        if mb < 16:
            raise MalformedError('FLAC: STREAMINFO max block size %d < 16' % mb)
        self.max_packet_samples = mb
        self.preroll_packets = 0
        self.preroll_note = 'FLAC: межкадрового состояния нет, перемотка точна без разогрева.'
        if self.sample_rate == 0:
            raise MalformedError('FLAC: STREAMINFO sample rate 0')
        self._declare_shape()
        self._charge(mb * self.channels * 16, 'stream.state.flac')

    def _reset_state(self):
        pass

    def _decode_packet(self, packet, h):
        br = _flac__BitReader(packet, h, 0)
        outs = None
        total = 0
        lo, hi = _flac__RANGE[self.sample_format]
        while br.pos < br.end or br.nbits >= 8:
            br.align_byte()
            if br.pos >= br.end and br.nbits < 8:
                break
            bsz, chans = _flac__decode_frame(br, self._si, self.channels, self._bits, h)
            if total + bsz > self.max_packet_samples:
                raise MalformedError('FLAC: block larger than STREAMINFO max_block')
            for c in chans:
                for v in c:
                    if v < lo or v > hi:
                        raise MalformedError('FLAC: decoded sample out of range for bit depth')
            if outs is None:
                outs = [list(c) for c in chans]
            else:
                for c in range(self.channels):
                    outs[c].extend(chans[c])
            total += bsz
        if outs is None:
            return 'i', [[] for _ in range(self.channels)], 0
        return 'i', outs, total


def _flac__streaminfo_from_config(cfg, h):
    """Конфиг FLAC из контейнера -> STREAMINFO. Принимает: 'fLaC'+блоки (mkv CodecPrivate),
    голые блоки, mp4 dfLa (4 байта version/flags + блоки)."""
    h.fear_value(len(cfg), 1 << 20, 1024, 'flac.config')
    if cfg[:4] == _flac__FLAC_MARKER:
        data = cfg
    elif len(cfg) >= 8 and cfg[0] == 0 and cfg[1:4] == b'\x00\x00\x00' and (cfg[4] & 127) == 0:
        data = _flac__FLAC_MARKER + cfg[4:]
    else:
        data = _flac__FLAC_MARKER + cfg
    si, _off = _flac__parse_metadata(h, data)
    return si


class FlacCodec(Codec):
    name = 'flac'
    stream_class = _FlacStream
