# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""microaudio.codecs.opus.decoder -- декодер Opus: кадр -> отсчёты 48 кГц.

RFC 6716 §4.5: переходы режимов, redundancy с перекрёстным затуханием, сбросы состояний, переход
Hybrid -> SILK-only. Разбор -- silk_parse / celt_parse / celt_bands (final range всех векторов
RFC 8251 -- бит в бит), синтез -- silk_synth / celt_synth, маскировка потерь -- там же.
"""
from .rangedec import (_opus_RangeDecoder)
from .silk_parse import (_silk_parse_layer)
from .silk_synth import (_silk_Decoder)
from .celt_parse import (_celt_parse_frame)
from .celt_bands import (_celt_decode_shapes)
from .celt_synth import (_celt_Synth, _celt_synth_frame, _CELT_WINDOW, _celt_plc_frame)

_OPUS_END_BAND = {'nb': 13, 'mb': 17, 'wb': 17, 'swb': 19, 'fb': 21}
_OPUS_LMS = {120: 0, 240: 1, 480: 2, 960: 3}


class _opus_Decoder:
    """Состояние декодера одного потока Opus. Выход -- channels_out каналов float (шкала ±1), 48 кГц."""

    def __init__(self, channels_out=2):
        self.C = channels_out
        self.silk = _silk_Decoder()
        self.celt = _celt_Synth(channels_out)
        self.prev_mode = None
        self.prev_red_to_celt = False          # у прошлого кадра была redundancy SILK -> CELT (в конце)
        self.last_n = 960
        self.last_C = 1

    def reset(self):
        self.silk.reset()
        self.celt.reset()
        self.prev_mode = None
        self.prev_red_to_celt = False

    def _celt(self, dec, nbytes, LM, C, start, end):
        f = _celt_parse_frame(dec, nbytes, LM, C, start, end)
        _celt_decode_shapes(dec, f, nbytes, synth=True, seed=self.celt.seed)
        self.celt.seed = dec.final_range
        return _celt_synth_frame(self.celt, f, self.C)

    def _silk_to_out(self, L, R):
        if self.C == 1:
            return [[(a + b) * 0.5 for a, b in zip(L, R)]]
        return [list(L), list(R)]

    def decode_frame(self, frame, toc):
        """Один кадр Opus (байты без TOC) -> список каналов вывода (float)."""
        n = toc.frame_samples
        mode = toc.mode
        if len(frame) <= 1:                                   # потеря / DTX -> PLC
            return self.conceal(n)
        self.last_n = n
        self.last_C = 2 if toc.stereo else 1
        dec = _opus_RangeDecoder(frame)
        stereo = bool(toc.stereo)
        C = 2 if stereo else 1
        ms = n // 48
        nbytes = len(frame)
        out = None
        red = False
        red_pos = 0
        red_bytes = 0
        if mode in ('silk', 'hybrid'):
            if self.prev_mode == 'celt':
                self.silk.reset()                            # RFC §4.5.2
            silk_bw = toc.bandwidth if mode == 'silk' else 'wb'
            layer = _silk_parse_layer(dec, silk_bw, ms, stereo)
            L, R = self.silk.decode(layer, silk_bw, stereo)
            out = self._silk_to_out(L, R)
            total = 8 * nbytes
            if mode == 'silk':
                red = dec.tell() + 17 <= total
            else:
                red = dec.tell() + 37 <= total and bool(dec.symbol((4095, 1)))
            if red:
                red_pos = dec.symbol((1, 1))
                red_bytes = dec.uniform(256) + 2 if mode == 'hybrid' else nbytes - ((dec.tell() + 7) >> 3)
                if red_bytes > nbytes - ((dec.tell() + 7) >> 3):
                    red = False                               # §4.5.1.3: невалидно -- redundancy отбрасываем
                    red_bytes = 0
                else:
                    dec.shrink(nbytes - red_bytes)
        red_end = _OPUS_END_BAND[toc.bandwidth]
        red_audio = None
        if red and red_pos == 1:                             # CELT -> SILK: redundancy до основного кадра
            rd = _opus_RangeDecoder(frame[nbytes - red_bytes:])
            red_audio = self._celt(rd, red_bytes, 1, C, 0, red_end)
        if mode in ('hybrid', 'celt'):
            if self.prev_mode is not None and mode != self.prev_mode and not self.prev_red_to_celt:
                self.celt.reset()
            LM = _OPUS_LMS[n] if mode == 'celt' else (2 if ms == 10 else 3)
            start = 17 if mode == 'hybrid' else 0
            cout = self._celt(dec, nbytes - red_bytes, LM, C, start, _OPUS_END_BAND[toc.bandwidth])
            if out is None:
                out = cout
            else:
                out = [[a + b for a, b in zip(out[c], cout[c])] for c in range(self.C)]
        elif mode == 'silk' and self.prev_mode == 'hybrid' and not (red and red_pos == 1):
            # Hybrid -> SILK-only -- 2.5-мс CELT-кадр из FF FF гасит хвост MDCT
            flush = self._celt(_opus_RangeDecoder(b'\xff\xff'), 2, 0, C, 0, _OPUS_END_BAND[toc.bandwidth])
            for c in range(self.C):
                for i in range(min(120, n)):
                    out[c][i] += flush[c][i]
        w = _CELT_WINDOW
        if red_audio is not None:                   # redundancy CELT->SILK заменяет начало кадра
            for c in range(self.C):
                for i in range(120):
                    out[c][i] = red_audio[c][i]
                for i in range(120):
                    f2 = w[i] * w[i]
                    out[c][120 + i] = f2 * out[c][120 + i] + (1.0 - f2) * red_audio[c][120 + i]
        red_to_celt = False
        if red and red_pos == 0:                             # SILK -> CELT: redundancy в конце кадра
            self.celt.reset()
            rd = _opus_RangeDecoder(frame[nbytes - red_bytes:])
            ra = self._celt(rd, red_bytes, 1, C, 0, red_end)
            for c in range(self.C):
                for i in range(120):
                    f2 = w[i] * w[i]
                    out[c][n - 120 + i] = f2 * ra[c][120 + i] + (1.0 - f2) * out[c][n - 120 + i]
            red_to_celt = True
        self.prev_mode = mode
        self.prev_red_to_celt = red_to_celt
        return out


    def conceal(self, n=None):
        """Потерянный кадр: режим прошлого кадра (CELT, если была redundancy SILK->CELT),
        длительность последнего принятого; куски по 20 мс (или 10 / 5 мс)."""
        n = n or self.last_n
        mode = 'celt' if self.prev_red_to_celt else self.prev_mode
        if mode is None:
            return [[0.0] * n for _ in range(self.C)]
        out = [[] for _ in range(self.C)]
        left = n
        while left > 0:
            if left >= 960:
                m = 960
            elif left >= 480:
                m = 480
            elif mode != 'silk' and left >= 240:
                m = 240
            else:
                m = max(120, left)
            if mode == 'celt':
                LM = {120: 0, 240: 1, 480: 2, 960: 3}[m]
                ch = _celt_plc_frame(self.celt, LM, self.last_C, 0, self.celt.last_end)
            elif mode == 'silk':
                ch = self.silk.conceal(m, self.C)
            else:                                            # hybrid: PLC SILK + шумовой PLC CELT с полосы 17
                ch = self.silk.conceal(m, self.C)
                LM = {480: 2, 960: 3}.get(m, 3)
                cp = _celt_plc_frame(self.celt, LM, self.last_C, 17, self.celt.last_end)
                ch = [[a + b for a, b in zip(ch[c], cp[c])] for c in range(self.C)]
            for c in range(self.C):
                out[c].extend(ch[c])
            left -= m
        return out
