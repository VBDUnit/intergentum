# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Кодирование кусками: open_encoder(format, ...) -> AudioEncoder, encode_iter(blocks, format, ...).

Длинная запись не держится целиком ни на входе, ни на выходе: блоки PCM входят, байты выходят по мере
готовности. Выход совпадает с encode(Sound) байт в байт:
  WAV -- при заданном total_samples; без него в шапке стоят размеры-заглушки, а header() после finish()
         даёт точную шапку (44 байта) -- её пишут на место первых 44 байт, если приёмник умеет;
  MP3 -- всегда (тот же кодер: те же решения о блоках, психомодель, резервуар; кадр отдаётся, как
         только в его слот больше никто не пишет -- задержка ~2 кадра).
ВЕГЕТАТИВКА: touch на открытие; каждый блок оплачивается по числу отсчётов; живой хвост PCM и
неотданные кадры -- кортизол (снимается по мере отдачи и в finish).
"""
import struct
from ..core.common import (ArgumentError, DEFAULT, MalformedError, Sound, Track, UnsupportedError, beast,
                           bytes_per_sample, get_format, interleave)
from ..core.formats import convert
from ..codecs.wav import (_wav_WAVE_FORMAT_FLOAT, _wav_WAVE_FORMAT_PCM)
from ..codecs.mp3.encoder import (_mp3__BR_IDX, _mp3__BR_IDX_V2, _mp3__BitWriter, _mp3__GranuleAnalyzer,
                                  _mp3__INT_START_BAND, _mp3__INV_SQRT2, _mp3__P23_MAX, _mp3__PsyModel,
                                  _mp3__SF_IDX_ENC, _mp3__SR_IDX_V2, _mp3__VBR_THR, _mp3__choose_gain,
                                  _mp3__decide_ms, _mp3__detect_attack, _mp3__encode_R_intensity,
                                  _mp3__encode_coeffs, _mp3__encode_granule_to, _mp3__intensity_transform,
                                  _mp3__write_header, _mp3__write_sideinfo, _mp3__write_sideinfo_lsf)

_ZERO576 = (0.0,) * 576


def _enc_tracks(block):
    """AudioBlock / Sound / список Track -> список Track."""
    if isinstance(block, Track):
        return [block]
    tr = getattr(block, 'tracks', None)
    if tr is not None:
        return list(tr)
    if isinstance(block, (list, tuple)) and all(isinstance(t, Track) for t in block):
        return list(block)
    raise ArgumentError('block must be AudioBlock, Sound or a list of Track')


# --------------------------------------------------------------------------- WAV
class _WavStreamEnc:
    def __init__(self, rate, channels, sample_format, total, h):
        sf = get_format(sample_format)
        self.h = h
        self.rate = rate
        self.channels = channels
        self.fmt = sample_format
        self.bps = sf.bytes_per_sample
        self.audio_format = _wav_WAVE_FORMAT_FLOAT if sf.kind == 'float' else _wav_WAVE_FORMAT_PCM
        self.bits = sf.bits
        self.total = total
        self.written = 0
        self._head_done = False

    def _header(self, data_size):
        block_align = self.channels * self.bps
        fmt_chunk = struct.pack('<HHIIHH', self.audio_format, self.channels, self.rate, self.rate * block_align,
                                block_align, self.bits)
        if data_size is None:
            riff = 0xFFFFFFFF
            ds = 0xFFFFFFFF
        else:
            pad = data_size & 1
            riff = 4 + (8 + len(fmt_chunk)) + (8 + data_size) + pad
            ds = data_size
        return b'RIFF' + struct.pack('<I', riff) + b'WAVE' + b'fmt ' + struct.pack('<I', len(fmt_chunk)) + fmt_chunk + \
            b'data' + struct.pack('<I', ds)

    def write(self, tracks):
        out = b''
        if not self._head_done:
            self._head_done = True
            out = self._header(None if self.total is None else self.total * self.channels * self.bps)
        n = tracks[0].sample_count
        if self.total is not None and self.written + n > self.total:
            raise ArgumentError('WAV stream: more samples than total_samples')
        data = interleave(self.h, [t.samples for t in tracks], self.bps)
        self.written += n
        return out + bytes(data)

    def finish(self):
        out = b''
        if not self._head_done:
            self._head_done = True
            out = self._header(None if self.total is None else self.total * self.channels * self.bps)
        if self.total is not None and self.written != self.total:
            raise ArgumentError('WAV stream: wrote %d samples, total_samples was %d' % (self.written, self.total))
        size = self.written * self.channels * self.bps
        if size & 1:
            out += b'\x00'
        return out

    def header(self):
        return self._header(self.written * self.channels * self.bps)


# --------------------------------------------------------------------------- MP3
class _Mp3StreamEnc:
    """Тот же кодер, что _mp3_encode, по гранулам: решение о типе блока ждёт 2 гранулы вперёд,
    психомодель -- 448 отсчётов вперёд, кадр отдаётся, когда в его слот резервуар больше не пишет."""

    def __init__(self, rate, nch, options, h):
        options = options or {}
        if not isinstance(options, dict):
            raise ArgumentError('MP3 encode: options must be a dict')
        for key in ('bitrate', 'vbr'):
            v = options.get(key)
            if v is not None and (isinstance(v, bool) or not isinstance(v, int)):
                raise ArgumentError('MP3 encode: %s must be an int' % key)
        if nch not in (1, 2):
            raise UnsupportedError('MP3 encode: only mono (1) or stereo (2 channels)')
        self.lsf = rate in _mp3__SR_IDX_V2
        if rate != 44100 and not self.lsf:
            raise UnsupportedError('MP3 encode: sample rate %d is not supported (44100 / 22050 / 24000 / 16000)' % rate)
        self.h = h
        self.rate = rate
        self.nch = nch
        self.sfreq = _mp3__SF_IDX_ENC[rate]
        if self.lsf:
            lbr = int(options.get('bitrate', 128 if nch == 2 else 64))
            if lbr not in _mp3__BR_IDX_V2:
                raise UnsupportedError('MP3 encode: bitrate %d is not in the MPEG-2 Layer III table' % lbr)
            self.br = lbr
            self.sideinfo_len = 9 if nch == 1 else 17
            self.fl_base = 72 * lbr * 1000 // rate
            self.rem = 72 * lbr * 1000 % rate
            self.bitrate_idx = _mp3__BR_IDX_V2[lbr]
            self.channel_mode = 3 if nch == 1 else 0
            self.vbr_q = None
        else:
            br = int(options.get('bitrate', 320))
            if br not in _mp3__BR_IDX:
                raise UnsupportedError('MP3 encode: bitrate %d is not in the MPEG-1 Layer III table' % br)
            vq = options.get('vbr', None)
            self.vbr_q = max(0, min(9, int(vq))) if vq is not None else None
            self.short_sh = bool(options.get('short_shaping', False))
            self.force_int = bool(options.get('intensity', False)) and nch == 2
            self.joint = nch == 2
            self.channel_mode = 3 if nch == 1 else 1
            self.br = br
            self.sideinfo_len = 17 if nch == 1 else 32
            self.fl_base = 144 * br * 1000 // 44100
            self.rem = 144 * br * 1000 % 44100
            self.bitrate_idx = _mp3__BR_IDX[br]
            self.thr_scale = _mp3__VBR_THR[self.vbr_q] if self.vbr_q is not None else 1.0
            self.slot320 = 144 * 320 * 1000 // 44100 - 4 - self.sideinfo_len
            self.vbr_slots = sorted(((144 * b * 1000 // 44100 - 4 - self.sideinfo_len, idx) for b, idx in _mp3__BR_IDX.items()))
            self.psy = [_mp3__PsyModel() for _ in range(nch)]
        self.pcm = [[] for _ in range(nch)]          # PCM с абсолютного отсчёта pcm_base
        self.pcm_base = 0
        self.total = 0                                # отсчётов на канал принято
        self.ws = []                                  # детектор атак: исходные флаги по гранулам
        self.wsm = []                                 # после правила «одиночная длинная между короткими»
        self.pe = 1e-09
        self.bt = []
        self.analyzers = [_mp3__GranuleAnalyzer() for _ in range(nch)]
        self.xr = {}                                  # гранула -> [xr по каналам]
        self.g_an = 0                                 # следующая гранула для анализатора
        self.fr = 0                                   # следующий кадр
        self.M = bytearray()
        self.M_base = 0
        self.reservoir = 0
        self.pad_acc = 0
        self.main_base = 0
        self.pending = []                             # кадры (fr, mdb, grans, mode_ext, slot, pad, fstart, bidx)
        self.final = False
        self.ngran = None
        self._charged = 0

    # --- PCM
    def _sample(self, ch, i):
        if self.ngran is not None and i >= self.ngran_pad_target:
            return 0.0
        j = i - self.pcm_base
        p = self.pcm[ch]
        return p[j] if 0 <= j < len(p) else 0.0

    def _pcm_slice(self, ch, a, b):
        j0 = a - self.pcm_base
        p = self.pcm[ch]
        out = p[max(0, j0):max(0, b - self.pcm_base)]
        if j0 < 0:
            raise MalformedError('MP3 stream: PCM window already dropped')
        if len(out) < b - a:
            out = list(out) + [0.0] * (b - a - len(out))
        return out

    def feed(self, chans):
        n = len(chans[0])
        for c in range(self.nch):
            self.pcm[c].extend(chans[c])
        self.total += n
        self.h.charge(n * self.nch * 24, 'mp3.stream.pcm')
        self._charged += n * self.nch * 24
        return self._work()

    def finish(self):
        self.final = True
        target = self.total + (-self.total % 576)
        self.ngran_pad_target = target
        self.ngran = target // 576
        return self._work()

    # --- конвейер
    def _avail_gran(self):
        """Гранул с полными данными (до конца файла -- все)."""
        if self.final:
            return self.ngran
        return self.total // 576

    def _attack(self, upto):
        while len(self.ws) < upto:
            g = len(self.ws)
            self.h.stress(1)
            a, self.pe = _mp3__detect_attack(self._pcm_slice_comb(g), self.pe)
            self.ws.append(a)

    def _pcm_slice_comb(self, g):
        a = g * 576
        if self.nch == 2:
            L = self._pcm_slice(0, a, a + 576)
            R = self._pcm_slice(1, a, a + 576)
            return [L[i] + R[i] for i in range(576)]
        return self._pcm_slice(0, a, a + 576)

    def _decide(self):
        """block_type -- как _mp3__decide_block_types, по мере готовности соседей."""
        avail = self._avail_gran()
        if self.lsf:
            while len(self.bt) < avail:
                self.bt.append(0)
            return
        self._attack(avail)
        ws = self.ws
        n = self.ngran
        while True:
            g = len(self.wsm)
            if n is None:
                if g + 1 >= len(ws):
                    break
                self.wsm.append(ws[g] or (g >= 1 and self.wsm[g - 1] and ws[g + 1]))
            else:
                if g >= n:
                    break
                v = ws[g]
                if 1 <= g <= n - 2 and not v and self.wsm[g - 1] and ws[g + 1]:
                    v = True
                self.wsm.append(v)
        wsm = self.wsm
        while True:
            g = len(self.bt)
            if n is None:
                if g + 1 >= len(wsm):
                    break
            elif g >= n:
                break
            if wsm[g]:
                b = 2
            elif (n is None or g + 1 < n) and wsm[g + 1]:
                b = 1
            elif g > 0 and wsm[g - 1]:
                b = 3
            else:
                b = 0
            if g == 0 and b == 2:
                b = 0
            self.bt.append(b)

    def _analyze(self):
        while self.g_an < len(self.bt):
            g = self.g_an
            a = g * 576
            row = []
            for c in range(self.nch):
                self.h.stress(1)
                row.append(self.analyzers[c].analyze(self._pcm_slice(c, a, a + 576), self.bt[g]))
            self.xr[g] = row
            self.g_an += 1

    def _gran_ready(self, g):
        """Гранула g готова к кодированию: xr есть, психоокно (1024 от начала гранулы) в PCM."""
        if g not in self.xr:
            if self.final and g >= self.ngran:
                return True                              # добивочная нулевая гранула
            return False
        if self.final:
            return True
        return self.total >= g * 576 + 1024

    def _work(self):
        self._decide()
        self._analyze()
        out = bytearray()
        gpf = 1 if self.lsf else 2
        while True:
            g0 = self.fr * gpf
            if self.final:
                ng = self.ngran
                if not self.lsf and ng % 2:
                    ng += 1
                if g0 >= ng:
                    break
            if not all(self._gran_ready(g0 + k) for k in range(gpf)):
                break
            if self.lsf:
                self._frame_lsf()
            else:
                self._frame_v1()
            out += self._emit(False)
        if self.final:
            out += self._emit(True)
            self.h.release(self._charged)
            self._charged = 0
        self._trim_pcm()
        return bytes(out)

    def _trim_pcm(self):
        g = self.fr * (1 if self.lsf else 2)
        keep_from = g * 576
        cut = keep_from - self.pcm_base
        if cut > 4096:
            for c in range(self.nch):
                del self.pcm[c][:cut]
            self.pcm_base += cut
            self.h.release(min(self._charged, cut * self.nch * 24))
            self._charged = max(0, self._charged - cut * self.nch * 24)
        for k in [k for k in self.xr if k < g - 2]:
            del self.xr[k]

    def _xr(self, g, c):
        row = self.xr.get(g)
        return row[c] if row is not None else [0.0] * 576

    def _xr_lists(self, g):
        return [[self._xr(gi, c) for gi in range(g + 2)] for c in range(self.nch)]

    def _frame_v1(self):
        h = self.h
        nch = self.nch
        fr = self.fr
        mdb = self.reservoir if self.reservoir < 511 else 511
        gstart = self.main_base - mdb
        if self.vbr_q is None:
            self.pad_acc += self.rem
            if self.pad_acc >= 44100:
                padding = 1
                self.pad_acc -= 44100
            else:
                padding = 0
            slot = self.fl_base + padding - 4 - self.sideinfo_len
            avail_bits = (slot + mdb) * 8
        else:
            padding = 0
            slot = self.slot320
            avail_bits = (self.slot320 + mdb) * 8
        md = _mp3__BitWriter()
        grans2d = [[None] * nch for _ in range(2)]
        bt_of = lambda g: self.bt[g] if g < len(self.bt) else 0
        use_int = False
        if self.force_int:
            use_int = bt_of(2 * fr) == 0 and bt_of(2 * fr + 1) == 0
        use_ms = False
        if not use_int and self.joint:
            g = 2 * fr
            xl = {g: self._xr(g, 0), g + 1: self._xr(g + 1, 0)}
            xrr = {g: self._xr(g, 1), g + 1: self._xr(g + 1, 1)}
            use_ms = _mp3__decide_ms(_GranView(xl, self._ngran_total()), _GranView(xrr, self._ngran_total()), g)
        mode_ext_fr = 1 if use_int else 2 if use_ms else 0
        used = 0
        units = 2 * nch
        done = 0
        vbr = self.vbr_q is not None
        for gi in range(2):
            gidx = 2 * fr + gi
            bt = bt_of(gidx)
            if use_int:
                L = self._xr(gidx, 0)
                R = self._xr(gidx, 1)
                Lc, ipos = _mp3__intensity_transform(L, R, _mp3__INT_START_BAND)
                budget = min((avail_bits - used) // (units - done), _mp3__P23_MAX)
                gdL = _mp3__encode_granule_to(md, Lc, 0, budget, h, self.psy[0], _PcmView(self, 0), gidx,
                                              self._npcm(), self.sfreq, self.thr_scale, vbr, self.short_sh)
                used += gdL['part2_3_length']
                grans2d[gi][0] = gdL
                done += 1
                budget = min((avail_bits - used) // (units - done), _mp3__P23_MAX)
                gR, _ix, _b, _si = _mp3__choose_gain(R, 0, h, budget)
                bitsR, siR = _mp3__encode_R_intensity(md, R, _mp3__INT_START_BAND, gR, ipos)
                used += bitsR
                grans2d[gi][1] = dict(part2_3_length=bitsR, big_values=siR['big_values'], global_gain=gR,
                                      scalefac_compress=3, window_switching=0, block_type=0, mixed_block=0,
                                      table_select=siR['table_select'], subblock_gain=[0, 0, 0],
                                      region0_count=siR['region0_count'], region1_count=siR['region1_count'],
                                      preflag=0, scalefac_scale=0, count1table_select=siR['count1table_select'])
                done += 1
                continue
            if use_ms:
                L = self._xr(gidx, 0)
                R = self._xr(gidx, 1)
                frame_xr = ([(L[i] + R[i]) * _mp3__INV_SQRT2 for i in range(576)],
                            [(L[i] - R[i]) * _mp3__INV_SQRT2 for i in range(576)])
            else:
                frame_xr = [self._xr(gidx, c) for c in range(nch)]
            for c in range(nch):
                budget = min((avail_bits - used) // (units - done), _mp3__P23_MAX)
                gd = _mp3__encode_granule_to(md, frame_xr[c], bt, budget, h, self.psy[c], _PcmView(self, c), gidx,
                                             self._npcm(), self.sfreq, self.thr_scale, vbr, self.short_sh)
                used += gd['part2_3_length']
                grans2d[gi][c] = gd
                done += 1
        blob = md.getvalue()
        if self.vbr_q is None:
            bidx_fr, slot_fr, pad_fr = self.bitrate_idx, slot, padding
        else:
            need = len(blob)
            bidx_fr = 14
            slot_fr = self.slot320
            for sl, idx in self.vbr_slots:
                if sl + mdb >= need:
                    bidx_fr = idx
                    slot_fr = sl
                    break
            pad_fr = 0
        self._place(gstart, blob)
        self.reservoir = mdb + slot_fr - len(blob)
        self.pending.append((mdb, grans2d, mode_ext_fr, slot_fr, pad_fr, self.main_base, bidx_fr))
        self.main_base += slot_fr
        self.fr += 1

    def _frame_lsf(self):
        h = self.h
        nch = self.nch
        fr = self.fr
        self.pad_acc += self.rem
        if self.pad_acc >= self.rate:
            padding = 1
            self.pad_acc -= self.rate
        else:
            padding = 0
        slot = self.fl_base + padding - 4 - self.sideinfo_len
        mdb = self.reservoir if self.reservoir < 255 else 255
        gstart = self.main_base - mdb
        avail_bits = (slot + mdb) * 8
        md = _mp3__BitWriter()
        grans = [None] * nch
        used = 0
        for c in range(nch):
            xr = self._xr(fr, c)
            budget = min((avail_bits - used) // (nch - c), _mp3__P23_MAX)
            g, ix, _bits, _si = _mp3__choose_gain(xr, self.sfreq, h, budget)
            bits, si = _mp3__encode_coeffs(md, ix, self.sfreq)
            used += bits
            grans[c] = dict(part2_3_length=bits, big_values=si['big_values'], global_gain=g, scalefac_compress=0,
                            window_switching=0, block_type=0, mixed_block=0, table_select=si['table_select'],
                            subblock_gain=[0, 0, 0], region0_count=si['region0_count'],
                            region1_count=si['region1_count'], preflag=0, scalefac_scale=0,
                            count1table_select=si['count1table_select'])
        blob = md.getvalue()
        self._place(gstart, blob)
        self.reservoir = mdb + slot - len(blob)
        self.pending.append((mdb, grans, None, slot, padding, self.main_base, self.bitrate_idx))
        self.main_base += slot
        self.fr += 1

    def _place(self, gstart, blob):
        a = gstart - self.M_base
        end = a + len(blob)
        if len(self.M) < end:
            self.M.extend(b'\x00' * (end - len(self.M)))
        self.M[a:end] = blob

    def _ngran_total(self):
        return self.ngran if self.ngran is not None else 1 << 62

    def _npcm(self):
        return self.ngran_pad_target if self.ngran is not None else 1 << 62

    def _emit(self, final):
        out = bytearray()
        limit = self.main_base if final else self.main_base - 511
        if final and len(self.M) < self.main_base - self.M_base:
            self.M.extend(b'\x00' * (self.main_base - self.M_base - len(self.M)))
        while self.pending:
            mdb, grans, mode_ext_fr, slot, padding, fstart, bidx = self.pending[0]
            if fstart + slot > limit:
                break
            self.pending.pop(0)
            hb = _mp3__BitWriter()
            sb = _mp3__BitWriter()
            if self.lsf:
                _mp3__write_header(hb, bidx, _mp3__SR_IDX_V2[self.rate], padding, self.channel_mode, 0, version=2)
                _mp3__write_sideinfo_lsf(sb, mdb, grans, self.nch)
            else:
                _mp3__write_header(hb, bidx, 0, padding, self.channel_mode, mode_ext_fr if self.joint else 0)
                _mp3__write_sideinfo(sb, mdb, [[0, 0, 0, 0] for _ in range(self.nch)], grans, self.nch)
            a = fstart - self.M_base
            body = bytes(self.M[a:a + slot])
            if len(body) < slot:
                body += b'\x00' * (slot - len(body))
            out += hb.getvalue() + sb.getvalue() + body
            drop = a + slot
            if drop > 0:
                del self.M[:drop]
                self.M_base += drop
        return out


class _GranView:
    """Только чтение: гранулы по индексу и длина -- для _mp3__decide_ms."""
    __slots__ = ('d', 'n')

    def __init__(self, d, n):
        self.d = d
        self.n = n

    def __len__(self):
        return self.n

    def __getitem__(self, g):
        return self.d[g]


class _PcmView:
    """PCM канала по абсолютным индексам (срезы) -- для психоокна _mp3__encode_granule_to."""
    __slots__ = ('e', 'c')

    def __init__(self, e, c):
        self.e = e
        self.c = c

    def __getitem__(self, sl):
        a = sl.start
        b = sl.stop
        e = self.e
        if e.ngran is not None:
            b = min(b, e.ngran_pad_target)
        if b <= a:
            return []
        return e._pcm_slice(self.c, a, b)


# --------------------------------------------------------------------------- публичное
class AudioEncoder:
    """Кодировщик кусками. write(block) -> bytes (может быть пустым), finish() -> bytes (хвост),
    header() -> bytes | None (WAV: точная шапка для перезаписи первых 44 байт; MP3 -- None)."""

    def __init__(self, format, sample_rate, channels, sample_format='s16', options=None, total_samples=None,
                 limits=DEFAULT, state=None):
        h = beast(state, limits)
        h.touch('encode.stream')
        for nm, v in (('sample_rate', sample_rate), ('channels', channels)):
            if not isinstance(v, int) or isinstance(v, bool) or v < 1:
                raise ArgumentError('%s must be int >= 1' % nm)
        if total_samples is not None and (not isinstance(total_samples, int) or isinstance(total_samples, bool)
                                          or total_samples < 0):
            raise ArgumentError('total_samples must be None or int >= 0')
        h.require_shape(channels, sample_rate, total_samples or 0, sample_format)
        self._h = h
        self._limits = limits
        self.format = format
        self.sample_rate = sample_rate
        self.channels = channels
        self.sample_format = sample_format
        self._done = False
        if format == 'wav':
            if options not in (None, {}) and not isinstance(options, dict):
                raise ArgumentError('options must be a dict')
            self._enc = _WavStreamEnc(sample_rate, channels, sample_format, total_samples, h)
        elif format == 'mp3':
            self._enc = _Mp3StreamEnc(sample_rate, channels, options, h)
        else:
            raise UnsupportedError(f'encode: format {format!r} not supported for streaming')

    def write(self, block):
        if self._done:
            raise ArgumentError('encoder is finished')
        h = self._h
        tracks = _enc_tracks(block)
        if len(tracks) != self.channels:
            raise ArgumentError('block has %d channels, encoder %d' % (len(tracks), self.channels))
        n = tracks[0].sample_count
        for t in tracks:
            if t.sample_rate != self.sample_rate:
                raise ArgumentError('block sample rate %d != encoder %d' % (t.sample_rate, self.sample_rate))
            if t.sample_count != n:
                raise ArgumentError('block tracks differ in length')
        h.stress(n * self.channels, 'encode.stream')
        if self.format == 'wav':
            for t in tracks:
                if t.sample_format != self.sample_format:
                    raise ArgumentError('block format %s != encoder %s' % (t.sample_format, self.sample_format))
            return self._enc.write(tracks)
        chans = []
        for t in tracks:
            if t.sample_format != 's16':
                t = convert(t, 's16', self._limits)
            s16 = struct.unpack('<%dh' % (len(t.samples) // 2), bytes(t.samples))
            chans.append([v / 32768.0 for v in s16])
        return self._enc.feed(chans)

    def finish(self):
        if self._done:
            return b''
        self._done = True
        return self._enc.finish()

    def header(self):
        return self._enc.header() if self.format == 'wav' else None


def open_encoder(format, *, sample_rate, channels, sample_format='s16', options=None, total_samples=None,
                 limits=DEFAULT, state=None):
    """Кодировщик кусками: 'wav' или 'mp3' (те же опции, что у encode()).
    total_samples (WAV): длина на канал -- шапка сразу точная, выход = encode() байт в байт; None --
    шапка-заглушка, точная -- header() после finish()."""
    return AudioEncoder(format, sample_rate, channels, sample_format, options, total_samples, limits, state)


def encode_iter(blocks, format, options=None, *, total_samples=None, limits=DEFAULT, state=None):
    """Итератор блоков (AudioBlock, Sound, список Track) -> итератор байт. Частота, каналы и формат --
    по первому блоку."""
    enc = None
    for blk in blocks:
        tracks = _enc_tracks(blk)
        if enc is None:
            t0 = tracks[0]
            enc = AudioEncoder(format, t0.sample_rate, len(tracks), t0.sample_format, options, total_samples,
                               limits, state)
        b = enc.write(tracks)
        if b:
            yield b
    if enc is None:
        raise ArgumentError('encode_iter: no blocks')
    b = enc.finish()
    if b:
        yield b
