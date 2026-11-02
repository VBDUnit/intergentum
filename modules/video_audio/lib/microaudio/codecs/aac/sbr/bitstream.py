# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Разбор SBR (ISO/IEC 14496-3 §4.4.2.8, §4.6.18.3): заголовок, таблицы частот, сетка, огибающие, шум."""
import math
from .tables import (_sbr_SBR_OFFSET, _sbr_decode_sbr, _sbr_start_min)
from ....core.common import (MalformedError, UnsupportedError, beast)


_sbr_FIXFIX = 0

_sbr_FIXVAR = 1

_sbr_VARFIX = 2

_sbr_VARVAR = 3

_sbr__MAX_NQ = 5

_sbr__MAX_NUM_ENV = 5

_sbr__MAX_KX = 32

_sbr__MAX_M = 64


def _sbr__offset_row(fs):
    """Строка sbr_offset по частоте ЯДРА (факт ISO)."""
    if fs == 16000:
        return 0
    if fs == 22050:
        return 1
    if fs == 24000:
        return 2
    if fs == 32000:
        return 3
    if fs in (44100, 48000, 64000):
        return 4
    if fs in (88200, 96000):
        return 5
    raise UnsupportedError('SBR: unsupported core sample rate %d' % fs)


def _sbr__stop_min(fs):
    """stopMin = round(f_start*256/fs) -- та же f_start, что у startMin."""
    f = 3000 if fs < 32000 else 4000 if fs < 64000 else 5000
    return int(f * 256.0 / fs + 0.5)


def _sbr_make_bands(start, stop, num_bands):
    """Геометрическое дробление [start, stop] на num_bands полос -> список ширин."""
    base = (float(stop) / start) ** (1.0 / num_bands)
    prod = float(start)
    previous = start
    out = []
    for _ in range(num_bands - 1):
        prod *= base
        present = int(prod + 0.5)
        out.append(present - previous)
        previous = present
    out.append(stop - previous)
    return out


def _sbr__max_qmf_subbands(fs):
    if fs <= 32000:
        return 48
    if fs == 44100:
        return 35
    return 32


def _sbr_f_master(fs, bs_start_freq, bs_stop_freq, bs_freq_scale, bs_alter_scale, state=None):
    """Мастер-таблица частотных границ -> (f_master, k0, k2)."""
    h = beast(state)
    h.stress(1, 'sbr.fmaster')
    row = _sbr_SBR_OFFSET[_sbr__offset_row(fs)]
    if bs_start_freq >= 16:
        raise MalformedError('SBR: bs_start_freq %d out of range' % bs_start_freq)
    k0 = _sbr_start_min(fs) + row[bs_start_freq]
    if bs_stop_freq < 14:
        k2 = _sbr__stop_min(fs)
        dk = sorted(_sbr_make_bands(_sbr__stop_min(fs), 64, 13))
        for i in range(bs_stop_freq):
            k2 += dk[i]
    elif bs_stop_freq == 14:
        k2 = 2 * k0
    elif bs_stop_freq == 15:
        k2 = 3 * k0
    else:
        raise MalformedError('SBR: bs_stop_freq %d invalid' % bs_stop_freq)
    if k2 > 64:
        k2 = 64
    if k2 <= k0:
        raise MalformedError('SBR: k2 (%d) <= k0 (%d)' % (k2, k0))
    if k2 - k0 > _sbr__max_qmf_subbands(fs):
        raise MalformedError('SBR: too many QMF subbands: %d' % (k2 - k0))
    if bs_freq_scale == 0:
        dk = bs_alter_scale + 1
        n_master = k2 - k0 + (dk & 2) >> dk << 1
        if n_master <= 0:
            raise MalformedError('SBR: n_master <= 0')
        vdk = [dk] * (n_master + 1)
        k2diff = k2 - k0 - n_master * dk
        if k2diff < 0:
            vdk[1] -= 1
            if k2diff < -1:
                vdk[2] -= 1
        elif k2diff > 0:
            i = n_master
            while k2diff:
                vdk[i] += 1
                i -= 1
                k2diff -= 1
        fm = [k0]
        for i in range(1, n_master + 1):
            fm.append(fm[-1] + vdk[i])
    else:
        half_bands = 7 - bs_freq_scale
        if 49 * k2 > 110 * k0:
            two_regions = True
            k1 = 2 * k0
        else:
            two_regions = False
            k1 = k2
        nb0 = int(half_bands * math.log(k1 / float(k0), 2) + 0.5) * 2
        if nb0 <= 0:
            raise MalformedError('SBR: num_bands_0 <= 0')
        vk0 = sorted(_sbr_make_bands(k0, k1, nb0))
        fm = [k0]
        for d in vk0:
            if d <= 0:
                raise MalformedError('SBR: non-positive band width')
            fm.append(fm[-1] + d)
        if two_regions:
            invwarp = 1.0 / 1.3 if bs_alter_scale else 1.0
            nb1 = int(half_bands * invwarp * math.log(k2 / float(k1), 2) + 0.5) * 2
            if nb1 <= 0:
                raise MalformedError('SBR: num_bands_1 <= 0')
            vk1 = sorted(_sbr_make_bands(k1, k2, nb1))
            if vk1[0] < vk0[-1]:
                change = vk0[-1] - vk1[0]
                room = vk1[-1] - vk1[0] >> 1
                if change > room:
                    change = room
                vk1[0] += change
                vk1[-1] -= change
            for d in vk1:
                if d <= 0:
                    raise MalformedError('SBR: non-positive band width (hi)')
                fm.append(fm[-1] + d)
        n_master = len(fm) - 1
    return (fm, k0, k2)


def _sbr_f_derived(fm, k2, bs_xover_band, bs_noise_bands, state=None):
    """Производные таблицы: -> (n_low, n_high, kx, m, n_q, f_low, f_high)."""
    h = beast(state)
    h.stress(1, 'sbr.fderived')
    n_master = len(fm) - 1
    if bs_xover_band > n_master:
        raise MalformedError('SBR: bs_xover_band %d > n_master %d' % (bs_xover_band, n_master))
    n_high = n_master - bs_xover_band
    n_low = n_high + 1 >> 1
    f_high = fm[bs_xover_band:]
    kx = f_high[0]
    m = f_high[n_high] - f_high[0]
    if kx + m > _sbr__MAX_M or kx > _sbr__MAX_KX:
        raise MalformedError('SBR: frequency borders out of range (kx=%d m=%d)' % (kx, m))
    odd = n_high & 1
    f_low = [f_high[0]]
    for k in range(1, n_low + 1):
        f_low.append(f_high[2 * k - odd])
    n_q = int(bs_noise_bands * math.log(k2 / float(kx), 2) + 0.5)
    if n_q < 1:
        n_q = 1
    if n_q > _sbr__MAX_NQ:
        raise MalformedError('SBR: too many noise bands: %d' % n_q)
    return (n_low, n_high, kx, m, n_q, f_low, f_high)


class _sbr_SbrHeader:
    __slots__ = ('amp_res', 'start_freq', 'stop_freq', 'xover_band', 'freq_scale', 'alter_scale', 'noise_bands', 'limiter_bands', 'limiter_gains', 'interpol_freq', 'smoothing_mode')


class _sbr_SbrChannel:
    """Разобранные данные SBR одного канала (сетка, огибающие, шум, синусоиды)."""
    __slots__ = ('frame_class', 'num_env', 'num_noise', 'freq_res', 'pointer', 'var_bord_0', 'var_bord_1', 'rel_bord_0', 'rel_bord_1', 'df_env', 'df_noise', 'invf_mode', 'env', 'noise', 'add_harmonic_flag', 'add_harmonic', 'amp_res')

    def __init__(self):
        self.env = []
        self.noise = []
        self.add_harmonic_flag = 0
        self.add_harmonic = []


def _sbr_parse_sbr_header(br, state=None):
    h = beast(state)
    h.stress(1, 'sbr.header')
    hd = _sbr_SbrHeader()
    hd.amp_res = br.read_bit()
    hd.start_freq = br.read(4)
    hd.stop_freq = br.read(4)
    hd.xover_band = br.read(3)
    br.read(2)
    extra1 = br.read_bit()
    extra2 = br.read_bit()
    if extra1:
        hd.freq_scale = br.read(2)
        hd.alter_scale = br.read_bit()
        hd.noise_bands = br.read(2)
    else:
        hd.freq_scale, hd.alter_scale, hd.noise_bands = (2, 1, 2)
    if extra2:
        hd.limiter_bands = br.read(2)
        hd.limiter_gains = br.read(2)
        hd.interpol_freq = br.read_bit()
        hd.smoothing_mode = br.read_bit()
    else:
        hd.limiter_bands, hd.limiter_gains = (2, 2)
        hd.interpol_freq, hd.smoothing_mode = (1, 1)
    return hd


def _sbr__ptr_bits(num_env):
    n = num_env + 1
    b = 0
    while 1 << b < n:
        b += 1
    return b


def _sbr_parse_grid(br, ch, amp_res_header, state=None):
    """sbr_grid(): сетка огибающих во времени."""
    h = beast(state)
    h.stress(1, 'sbr.grid')
    fc = br.read(2)
    ch.frame_class = fc
    ch.amp_res = amp_res_header
    ch.rel_bord_0 = []
    ch.rel_bord_1 = []
    ch.pointer = 0
    ch.var_bord_0 = 0
    ch.var_bord_1 = 0
    if fc == _sbr_FIXFIX:
        ch.num_env = 1 << br.read(2)
        if ch.num_env > _sbr__MAX_NUM_ENV:
            raise MalformedError('SBR: bs_num_env %d too large' % ch.num_env)
        if ch.num_env == 1:
            ch.amp_res = 0
        fr = br.read_bit()
        ch.freq_res = [fr] * ch.num_env
    elif fc == _sbr_FIXVAR:
        ch.var_bord_1 = br.read(2)
        n_rel = br.read(2)
        ch.num_env = n_rel + 1
        for _ in range(n_rel):
            ch.rel_bord_1.append(2 * br.read(2) + 2)
        ch.pointer = br.read(_sbr__ptr_bits(ch.num_env))
        fr = [br.read_bit() for _ in range(ch.num_env)]
        ch.freq_res = list(reversed(fr))
    elif fc == _sbr_VARFIX:
        ch.var_bord_0 = br.read(2)
        n_rel = br.read(2)
        ch.num_env = n_rel + 1
        for _ in range(n_rel):
            ch.rel_bord_0.append(2 * br.read(2) + 2)
        ch.pointer = br.read(_sbr__ptr_bits(ch.num_env))
        ch.freq_res = [br.read_bit() for _ in range(ch.num_env)]
    else:
        ch.var_bord_0 = br.read(2)
        ch.var_bord_1 = br.read(2)
        n_rel0 = br.read(2)
        n_rel1 = br.read(2)
        ch.num_env = n_rel0 + n_rel1 + 1
        if ch.num_env > _sbr__MAX_NUM_ENV:
            raise MalformedError('SBR: bs_num_env %d too large' % ch.num_env)
        for _ in range(n_rel0):
            ch.rel_bord_0.append(2 * br.read(2) + 2)
        for _ in range(n_rel1):
            ch.rel_bord_1.append(2 * br.read(2) + 2)
        ch.pointer = br.read(_sbr__ptr_bits(ch.num_env))
        ch.freq_res = [br.read_bit() for _ in range(ch.num_env)]
    ch.num_noise = 2 if ch.num_env > 1 else 1


def _sbr_parse_dtdf(br, ch, state=None):
    h = beast(state)
    h.stress(1, 'sbr.dtdf')
    ch.df_env = [br.read_bit() for _ in range(ch.num_env)]
    ch.df_noise = [br.read_bit() for _ in range(ch.num_noise)]


def _sbr_parse_invf(br, ch, n_q, state=None):
    h = beast(state)
    h.stress(1, 'sbr.invf')
    ch.invf_mode = [br.read(2) for _ in range(n_q)]


def _sbr__map_prev_env(prev, r_prev, r_cur, f_low, f_high, nb):
    """База time-дельты при смене разрешения (ISO 14496-3 §4.6.18.3.3):
    r_cur=0,r_prev=1: E(g(k)) где f_high[g(k)] == f_low[k];
    r_cur=1,r_prev=0: E(g(k)) где f_low[g(k)] <= f_high[k] < f_low[g(k)+1]."""
    if r_prev == r_cur or f_low is None or f_high is None:
        return prev
    out = [0] * nb
    if r_cur == 0:
        pos = {}
        for i, f in enumerate(f_high):
            pos.setdefault(f, i)
        for k in range(nb):
            g = pos.get(f_low[k], 0)
            out[k] = prev[g] if g < len(prev) else 0
    else:
        g = 0
        for k in range(nb):
            fk = f_high[k]
            while g + 1 < len(f_low) - 1 and f_low[g + 1] <= fk:
                g += 1
            out[k] = prev[g] if g < len(prev) else 0
    return out


def _sbr_parse_envelope(br, ch, n_low, n_high, coupling, ch_idx, env_prev=None, state=None, f_low=None, f_high=None, fres_prev=1):
    """sbr_envelope(): дельта-кодированные энергии огибающих. f_low/f_high/fres_prev -- для
    отображения базы time-дельты при смене разрешения (§4.6.18.3.3)."""
    h = beast(state)
    h.stress(1, 'sbr.envelope')
    amp_res = ch.amp_res
    delta = 2 if ch_idx == 1 and coupling else 1
    if coupling and ch_idx == 1:
        if amp_res:
            bits, t_book, f_book = (5, 't_env_bal_30', 'f_env_bal_30')
        else:
            bits, t_book, f_book = (6, 't_env_bal_15', 'f_env_bal_15')
    elif amp_res:
        bits, t_book, f_book = (6, 't_env_30', 'f_env_30')
    else:
        bits, t_book, f_book = (7, 't_env_15', 'f_env_15')
    counts = (n_low, n_high)
    ch.env = []
    for i in range(ch.num_env):
        nb = counts[ch.freq_res[i]]
        row = [0] * nb
        if ch.df_env[i]:
            # time-дельта: база -- предыдущая огибающая. i>0 -- в этом кадре; i==0 --
            # последняя огибающая прошлого кадра (перенос состояния, 14496-3 4.6.18.3.3).
            if i > 0:
                prev = _sbr__map_prev_env(ch.env[i - 1], ch.freq_res[i - 1], ch.freq_res[i], f_low, f_high, nb)
            elif env_prev is not None:
                prev = _sbr__map_prev_env(env_prev, fres_prev, ch.freq_res[i], f_low, f_high, nb)
            else:
                prev = [0] * nb
            for j in range(nb):
                v = _sbr_decode_sbr(br, t_book) * delta
                row[j] = (prev[j] if j < len(prev) else 0) + v
        else:
            row[0] = delta * br.read(bits)
            for j in range(1, nb):
                row[j] = row[j - 1] + delta * _sbr_decode_sbr(br, f_book)
        ch.env.append(row)


def _sbr_parse_noise(br, ch, n_q, coupling, ch_idx, noise_prev=None, state=None):
    h = beast(state)
    h.stress(1, 'sbr.noise')
    delta = 2 if ch_idx == 1 and coupling else 1
    if coupling and ch_idx == 1:
        t_book, f_book = ('t_noise_bal_30', 'f_env_bal_30')
    else:
        t_book, f_book = ('t_noise_30', 'f_env_30')
    ch.noise = []
    for i in range(ch.num_noise):
        row = [0] * n_q
        if ch.df_noise[i]:
            # time-дельта: база -- предыдущая noise-огибающая. Для i>0 -- в этом кадре;
            # для i==0 -- ПОСЛЕДНЯЯ огибающая прошлого кадра (перенос состояния, 14496-3).
            if i > 0:
                prev = ch.noise[i - 1]
            elif noise_prev is not None:
                prev = noise_prev
            else:
                prev = [0] * n_q
            for j in range(n_q):
                row[j] = (prev[j] if j < len(prev) else 0) + delta * _sbr_decode_sbr(br, t_book)
        else:
            row[0] = delta * br.read(5)
            for j in range(1, n_q):
                row[j] = row[j - 1] + delta * _sbr_decode_sbr(br, f_book)
        ch.noise.append(row)


def _sbr_parse_sinusoidal(br, ch, n_high, state=None):
    h = beast(state)
    h.stress(1, 'sbr.sinus')
    ch.add_harmonic_flag = br.read_bit()
    ch.add_harmonic = [br.read_bit() for _ in range(n_high)] if ch.add_harmonic_flag else [0] * n_high


class _sbr_SbrState:
    """Состояние SBR между кадрами: заголовок читается не в каждом кадре."""
    __slots__ = ('header', 'fs', 'core_rate', 'fm', 'k0', 'k2', 'n_low', 'n_high', 'kx', 'm', 'n_q', 'f_low', 'f_high', 'coupling', 'env_prev', 'noise_prev', 'freq_res_prev', 'env_prev1', 'noise_prev1', 'freq_res_prev1', 'ok', 'hdr_fresh')

    def __init__(self, core_rate):
        self.core_rate = core_rate
        self.fs = 2 * core_rate
        self.header = None
        self.coupling = 0
        # перенос состояния между кадрами для time-дельты (14496-3): последняя огибающая
        # предыдущего кадра -- база для df=1 первой огибающей текущего. Без этого noise/env
        # первой time-дельта-огибающей стартовали бы с 0 (паразитный шум).
        self.env_prev = None       # список (n_high) последней env-огибающей прошлого кадра
        self.noise_prev = None     # список (n_q) последней noise-огибающей прошлого кадра
        self.freq_res_prev = 1     # freq_res последней env-огибающей прошлого кадра
        self.env_prev1 = None      # то же для второго канала пары (CPE): у каждого своя база
        self.noise_prev1 = None
        self.freq_res_prev1 = 1
        self.ok = [True, True, True, True]   # базы дельт env0/noise0/env1/noise1 достоверны
        self.hdr_fresh = True                # заголовок пришёл после последнего reset

    def reset_deltas(self):
        """Сброс баз дельта-кодирования во времени (перемотка). Заголовок/таблицы частот --
        конфигурация, а не сигнал: сохраняются до прихода нового заголовка."""
        self.env_prev = self.noise_prev = self.env_prev1 = self.noise_prev1 = None
        self.freq_res_prev = self.freq_res_prev1 = 1
        self.ok = [False, False, False, False]
        self.hdr_fresh = False

    def apply_header(self, hd, state=None):
        self.header = hd
        self.hdr_fresh = True
        self.fm, self.k0, self.k2 = _sbr_f_master(self.fs, hd.start_freq, hd.stop_freq, hd.freq_scale, hd.alter_scale, state)
        self.n_low, self.n_high, self.kx, self.m, self.n_q, self.f_low, self.f_high = _sbr_f_derived(self.fm, self.k2, hd.xover_band, hd.noise_bands, state)


class _sbr_SbrFrame:
    """Разобранный SBR одного кадра: 1 или 2 канала + карта полос."""
    __slots__ = ('channels', 'kx', 'm', 'n_q', 'n_low', 'n_high', 'f_low', 'f_high', 'coupling', 'amp_res', 'ps_payload')


def _sbr__skip_extended_data(br, h):
    """bs_extended_data: длина + байты расширения (напр. PS). Возвращает список
    захваченных бит расширения (для PS-синтеза) или None, если расширения нет."""
    if not br.read_bit():
        return None
    cnt = br.read(4)
    if cnt == 15:
        cnt += br.read(8)
    h.stress(cnt + 1, 'sbr.ext')
    bits = [br.read_bit() for _ in range(cnt * 8)]
    return bits


def _sbr__chain_ok(ok, dfs):
    """Достоверность базы дельта-цепочки после кадра: df=0 (частотная дельта) -- база
    восстановлена; df=1 (по времени) -- наследует достоверность предыдущей."""
    for df in dfs:
        ok = ok if df else True
    return ok


def _sbr_parse_sbr_extension_data(br, sbr_state, is_cpe, crc, avail_bits, state=None):
    """sbr_extension_data(): полный разбор SBR-слоя FIL-элемента.

    avail_bits -- сколько бит осталось в payload (после extension_type).
    -> (SbrFrame | None, потрачено_бит). Хвост -- bs_fill_bits, вызывающий домотает."""
    h = beast(state)
    h.stress(1, 'sbr.ext_data')
    start = br.tell()
    if crc:
        br.read(10)
    if br.read_bit():
        sbr_state.apply_header(_sbr_parse_sbr_header(br, state), state)
    if sbr_state.header is None:
        return (None, br.tell() - start)
    st = sbr_state
    amp_res = st.header.amp_res
    fr = _sbr_SbrFrame()
    fr.kx, fr.m, fr.n_q = (st.kx, st.m, st.n_q)
    fr.n_low, fr.n_high = (st.n_low, st.n_high)
    fr.f_low, fr.f_high = (st.f_low, st.f_high)
    if is_cpe:
        if br.read_bit():
            br.read(4)
            br.read(4)
        coupling = br.read_bit()
        fr.coupling = coupling
        ch0, ch1 = (_sbr_SbrChannel(), _sbr_SbrChannel())
        if coupling:
            _sbr_parse_grid(br, ch0, amp_res, state)
            ch1.frame_class = ch0.frame_class
            ch1.num_env = ch0.num_env
            ch1.num_noise = ch0.num_noise
            ch1.freq_res = list(ch0.freq_res)
            ch1.amp_res = ch0.amp_res
            ch1.pointer = ch0.pointer
            ch1.var_bord_0, ch1.var_bord_1 = (ch0.var_bord_0, ch0.var_bord_1)
            ch1.rel_bord_0, ch1.rel_bord_1 = (list(ch0.rel_bord_0), list(ch0.rel_bord_1))
            _sbr_parse_dtdf(br, ch0, state)
            _sbr_parse_dtdf(br, ch1, state)
            _sbr_parse_invf(br, ch0, st.n_q, state)
            ch1.invf_mode = list(ch0.invf_mode)
            _sbr_parse_envelope(br, ch0, st.n_low, st.n_high, 1, 0, st.env_prev, state, st.f_low, st.f_high, st.freq_res_prev)
            _sbr_parse_noise(br, ch0, st.n_q, 1, 0, st.noise_prev, state)
            _sbr_parse_envelope(br, ch1, st.n_low, st.n_high, 1, 1, st.env_prev1, state, st.f_low, st.f_high, st.freq_res_prev1)
            _sbr_parse_noise(br, ch1, st.n_q, 1, 1, st.noise_prev1, state)
            st.env_prev = list(ch0.env[-1]) if ch0.env else None
            st.noise_prev = list(ch0.noise[-1]) if ch0.noise else None
            st.env_prev1 = list(ch1.env[-1]) if ch1.env else None
            st.noise_prev1 = list(ch1.noise[-1]) if ch1.noise else None
            st.freq_res_prev = ch0.freq_res[-1] if ch0.freq_res else 1
            st.freq_res_prev1 = ch1.freq_res[-1] if ch1.freq_res else 1
        else:
            _sbr_parse_grid(br, ch0, amp_res, state)
            _sbr_parse_grid(br, ch1, amp_res, state)
            _sbr_parse_dtdf(br, ch0, state)
            _sbr_parse_dtdf(br, ch1, state)
            _sbr_parse_invf(br, ch0, st.n_q, state)
            _sbr_parse_invf(br, ch1, st.n_q, state)
            # ISO 14496-3 sbr_channel_pair_element (без coupling): envelope(0), envelope(1),
            # noise(0), noise(1) -- порядок ОТЛИЧАЕТСЯ от coupled (env0, noise0, env1, noise1).
            _sbr_parse_envelope(br, ch0, st.n_low, st.n_high, 0, 0, st.env_prev, state, st.f_low, st.f_high, st.freq_res_prev)
            _sbr_parse_envelope(br, ch1, st.n_low, st.n_high, 0, 1, st.env_prev1, state, st.f_low, st.f_high, st.freq_res_prev1)
            _sbr_parse_noise(br, ch0, st.n_q, 0, 0, st.noise_prev, state)
            _sbr_parse_noise(br, ch1, st.n_q, 0, 1, st.noise_prev1, state)
            st.env_prev = list(ch0.env[-1]) if ch0.env else None
            st.noise_prev = list(ch0.noise[-1]) if ch0.noise else None
            st.env_prev1 = list(ch1.env[-1]) if ch1.env else None
            st.noise_prev1 = list(ch1.noise[-1]) if ch1.noise else None
            st.freq_res_prev = ch0.freq_res[-1] if ch0.freq_res else 1
            st.freq_res_prev1 = ch1.freq_res[-1] if ch1.freq_res else 1
        _sbr_parse_sinusoidal(br, ch0, st.n_high, state)
        _sbr_parse_sinusoidal(br, ch1, st.n_high, state)
        st.ok = [_sbr__chain_ok(st.ok[0], ch0.df_env), _sbr__chain_ok(st.ok[1], ch0.df_noise),
                 _sbr__chain_ok(st.ok[2], ch1.df_env), _sbr__chain_ok(st.ok[3], ch1.df_noise)]
        fr.channels = [ch0, ch1]
    else:
        if br.read_bit():
            br.read(4)
        fr.coupling = 0
        ch0 = _sbr_SbrChannel()
        _sbr_parse_grid(br, ch0, amp_res, state)
        _sbr_parse_dtdf(br, ch0, state)
        _sbr_parse_invf(br, ch0, st.n_q, state)
        _sbr_parse_envelope(br, ch0, st.n_low, st.n_high, 0, 0, st.env_prev, state, st.f_low, st.f_high, st.freq_res_prev)
        _sbr_parse_noise(br, ch0, st.n_q, 0, 0, st.noise_prev, state)
        _sbr_parse_sinusoidal(br, ch0, st.n_high, state)
        # последняя огибающая -- база time-дельты следующего кадра
        st.env_prev = list(ch0.env[-1]) if ch0.env else None
        st.noise_prev = list(ch0.noise[-1]) if ch0.noise else None
        st.freq_res_prev = ch0.freq_res[-1] if ch0.freq_res else 1
        st.ok[0] = _sbr__chain_ok(st.ok[0], ch0.df_env)
        st.ok[1] = _sbr__chain_ok(st.ok[1], ch0.df_noise)
        fr.channels = [ch0]
    fr.ps_payload = _sbr__skip_extended_data(br, h)
    fr.amp_res = amp_res
    used = br.tell() - start
    if used > avail_bits:
        raise MalformedError('SBR: overread payload (%d > %d bits)' % (used, avail_bits))
    return (fr, used)
