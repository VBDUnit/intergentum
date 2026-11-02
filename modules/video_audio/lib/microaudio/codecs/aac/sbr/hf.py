# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""SBR: генерация ВЧ (патчи, LPC-выбеливание, chirp), деквантование, оценка огибающей, усиления и сборка ВЧ
(ISO/IEC 14496-3 §4.6.18.6-§4.6.18.7)."""
from .bitstream import (_sbr_FIXFIX, _sbr_FIXVAR, _sbr_VARFIX, _sbr_VARVAR)
import math as _math
import sys as _sys
from .tables import (_sbr_sbr_noise_table)
from ....core.common import (MalformedError, beast)
from ....dsp.tools import (gain)


_sbr_MAX_NUM_PATCHES = 6


def _sbr_hf_calc_npatches(sbr, state=None):
    """Построение карты патчей транспозиции (14496-3 sp04 p205).

    Возвращает (num_patches, patch_num_subbands[], patch_start_subband[]).
    sbr -- SbrState с таблицами частот; state -- существо вегетативки (одно на каскад)."""
    h = beast(state)
    h.stress(1, 'sbr.hf.npatches')
    fm = sbr.fm
    n_master = len(fm) - 1
    k0 = sbr.k0
    kx = sbr.kx
    m = sbr.m
    fs = sbr.fs
    goal_sb = ((1000 << 11) + (fs >> 1)) // fs
    num_patches = 0
    patch_nsub = []
    patch_start = []
    msb = k0
    usb = kx
    if goal_sb < kx + m:
        k = 0
        while k < n_master and fm[k] < goal_sb:
            k += 1
    else:
        k = n_master
    last_k = -1
    last_msb = -1
    sb = 0
    while True:
        odd = 0
        if k == last_k and msb == last_msb:
            raise MalformedError('SBR: patch construction failed')
        last_k = k
        last_msb = msb
        i = k
        first = True
        while first or sb > k0 - 1 + msb - odd:
            first = False
            sb = fm[i]
            odd = sb + k0 & 1
            i -= 1
            if i < 0 and sb <= k0 - 1 + msb - odd:
                break
        if num_patches > _sbr_MAX_NUM_PATCHES - 1:
            raise MalformedError('SBR: too many patches: %d' % num_patches)
        nsub = max(sb - usb, 0)
        start = k0 - odd - nsub
        if nsub > 0:
            patch_nsub.append(nsub)
            patch_start.append(start)
            usb = sb
            msb = sb
            num_patches += 1
        else:
            msb = kx
        if fm[k] - sb < 3:
            k = n_master
        if sb == kx + m:
            break
    if num_patches > 1 and patch_nsub[num_patches - 1] < 3:
        patch_nsub.pop()
        patch_start.pop()
        num_patches -= 1
    return (num_patches, patch_nsub, patch_start)


def _sbr__autocorrelate(xk):
    """Автокорреляция одной QMF-полосы xk[40] (список из 40 комплексных) -> phi[3][2][2].

    ISO/IEC 14496-3 §4.6.18.6.2 (ковариационный метод). Возвращаются только нужные элементы --
    словарём именованных ковариаций."""
    real_sum = 0.0
    for i in range(1, 38):
        real_sum += xk[i].real * xk[i].real + xk[i].imag * xk[i].imag
    phi_2_1 = complex(real_sum + xk[0].real * xk[0].real + xk[0].imag * xk[0].imag, 0.0)
    phi_1_0 = complex(real_sum + xk[38].real * xk[38].real + xk[38].imag * xk[38].imag, 0.0)
    rs = 0.0
    ims = 0.0
    for i in range(1, 38):
        rs += xk[i].real * xk[i + 1].real + xk[i].imag * xk[i + 1].imag
        ims += xk[i].real * xk[i + 1].imag - xk[i].imag * xk[i + 1].real
    phi_1_1 = complex(rs + xk[0].real * xk[1].real + xk[0].imag * xk[1].imag, ims + xk[0].real * xk[1].imag - xk[0].imag * xk[1].real)
    phi_0_0 = complex(rs + xk[38].real * xk[39].real + xk[38].imag * xk[39].imag, ims + xk[38].real * xk[39].imag - xk[38].imag * xk[39].real)
    rs = 0.0
    ims = 0.0
    for i in range(1, 38):
        rs += xk[i].real * xk[i + 2].real + xk[i].imag * xk[i + 2].imag
        ims += xk[i].real * xk[i + 2].imag - xk[i].imag * xk[i + 2].real
    phi_0_1 = complex(rs + xk[0].real * xk[2].real + xk[0].imag * xk[2].imag, ims + xk[0].real * xk[2].imag - xk[0].imag * xk[2].real)
    return {'phi00': phi_0_0, 'phi01': phi_0_1, 'phi10': phi_1_0, 'phi11': phi_1_1, 'phi21': phi_2_1}


def _sbr_hf_inverse_filter(x_low, k0, state=None):
    """LPP-коэффициенты выбеливания alpha0[k], alpha1[k] для k=0..k0-1.

    x_low[k] -- список из 40 комплексных (QMF полосы k, с 2 overlap-слотами впереди).
    Возвращает (alpha0, alpha1): списки комплексных длиной k0. ISO 14496-3 §4.6.18.6.2."""
    h = beast(state)
    h.stress(1, 'sbr.hf.invf')
    alpha0 = []
    alpha1 = []
    for k in range(k0):
        p = _sbr__autocorrelate(x_low[k])
        phi00, phi01 = (p['phi00'], p['phi01'])
        phi10, phi11, phi21 = (p['phi10'], p['phi11'], p['phi21'])
        dk = phi21.real * phi10.real - (phi11.real * phi11.real + phi11.imag * phi11.imag) / 1.000001
        if dk == 0.0:
            a1 = 0j
        else:
            tr = phi00.real * phi11.real - phi00.imag * phi11.imag - phi01.real * phi10.real
            ti = phi00.real * phi11.imag + phi00.imag * phi11.real - phi01.imag * phi10.real
            a1 = complex(tr / dk, ti / dk)
        if phi10.real == 0.0:
            a0 = 0j
        else:
            tr = phi00.real + a1.real * phi11.real + a1.imag * phi11.imag
            ti = phi00.imag + a1.imag * phi11.real - a1.real * phi11.imag
            a0 = complex(-tr / phi10.real, -ti / phi10.real)
        if a1.real * a1.real + a1.imag * a1.imag >= 16.0 or a0.real * a0.real + a0.imag * a0.imag >= 16.0:
            a0 = 0j
            a1 = 0j
        alpha0.append(a0)
        alpha1.append(a1)
    return (alpha0, alpha1)

_sbr__BW_TAB = (0.0, 0.75, 0.9, 0.98)


def _sbr_hf_chirp(invf_mode, invf_mode_prev, bw_prev, n_q, state=None):
    """Chirp-факторы bw_array[n_q] из invf_mode (14496-3 sp04 p214).

    invf_mode, invf_mode_prev -- списки режимов инв.фильтрации (текущий/прошлый кадр);
    bw_prev -- прошлые bw. Возвращает новый bw_array."""
    h = beast(state)
    h.stress(1, 'sbr.hf.chirp')
    bw = []
    for i in range(n_q):
        if invf_mode[i] + invf_mode_prev[i] == 1:
            new_bw = 0.6
        else:
            new_bw = _sbr__BW_TAB[invf_mode[i]]
        if new_bw < bw_prev[i]:
            new_bw = 0.75 * new_bw + 0.25 * bw_prev[i]
        else:
            new_bw = 0.90625 * new_bw + 0.09375 * bw_prev[i]
        bw.append(0.0 if new_bw < 0.015625 else new_bw)
    return bw

_sbr_ENV_ADJ_OFFSET = 2


def _sbr_hf_gen_band(x_high_k, x_low_p, a0, a1, bw, start, end):
    """Транспозиция одной полосы: X_high[k][i] из X_low[p] с LPP-фильтром и chirp bw.

    X_high[i] = X_low[i] + bw*alpha0*X_low[i-1] + bw^2*alpha1*X_low[i-2].
    x_high_k, x_low_p -- списки комплексных; пишем в x_high_k[start:end]. Индексация с
    ENV_ADJ_OFFSET уже учтена вызывающим (start/end в координатах буфера)."""
    a1b = complex(a1.real * bw * bw, a1.imag * bw * bw)
    a0b = complex(a0.real * bw, a0.imag * bw)
    for i in range(start, end):
        xm2 = x_low_p[i - 2]
        xm1 = x_low_p[i - 1]
        x0 = x_low_p[i]
        re = xm2.real * a1b.real - xm2.imag * a1b.imag + xm1.real * a0b.real - xm1.imag * a0b.imag + x0.real
        im = xm2.imag * a1b.real + xm2.real * a1b.imag + xm1.imag * a0b.real + xm1.real * a0b.imag + x0.imag
        x_high_k[i] = complex(re, im)


def _sbr_hf_generate(x_low, sbr, alpha0, alpha1, bw_array, t_env, patches, f_noise, state=None):
    """Полная генерация ВЧ: заполнить X_high[kx..kx+m] транспозицией по патчам.

    x_low[p] -- НЧ QMF-полосы (списки 40 комплексных, offset ENV_ADJ_OFFSET).
    patches = (num_patches, patch_nsub[], patch_start[]).
    f_noise -- таблица границ шумовых полос (f_tablenoise) для выбора chirp bw[g].
    Возвращает x_high: словарь {полоса k: список 40 комплексных}."""
    h = beast(state)
    h.stress(1, 'sbr.hf.gen')
    num_patches, patch_nsub, patch_start = patches
    kx = sbr.kx
    m = sbr.m
    n_q = sbr.n_q
    lo = 2 * t_env[0] + _sbr_ENV_ADJ_OFFSET
    hi = 2 * t_env[-1] + _sbr_ENV_ADJ_OFFSET
    x_high = {}
    for k in range(kx, kx + m):
        x_high[k] = [0j] * 40
    k = kx
    for j in range(num_patches):
        for x in range(patch_nsub[j]):
            p = patch_start[j] + x
            g = 0
            while g <= n_q and k >= f_noise[g]:
                g += 1
            g -= 1
            if g < 0:
                raise MalformedError('SBR: no noise subband for k=%d' % k)
            bw = bw_array[g] if g < len(bw_array) else 0.0
            _sbr_hf_gen_band(x_high[k], x_low[p], alpha0[p], alpha1[p], bw, lo, hi)
            k += 1
    return x_high


def _sbr_make_f_noise(f_low, n_low, n_q, state=None):
    """Таблица границ шумовых полос f_tablenoise[n_q+1] из f_low (14496-3).

    f_low -- НЧ-таблица частот (f_tablelow), n_low = n[0], n_q -- число шумовых полос."""
    h = beast(state)
    h.stress(1, 'sbr.hf.fnoise')
    f_noise = [f_low[0]]
    temp = 0
    for k in range(1, n_q + 1):
        temp += (n_low - temp) // (n_q + 1 - k)
        f_noise.append(f_low[temp])
    return f_noise

_sbr_NOISE_FLOOR_OFFSET = 6

_sbr__SQRT2 = _math.sqrt(2.0)

_sbr__EXP2_TAB = (1.0, _sbr__SQRT2)


def _sbr__exp2fi(x):
    """2^x для целого x (в т.ч. отрицательного)."""
    return float(2.0 ** x)


def _sbr_dequant_env_sce(env_q, freq_res, n_low, n_high, amp_res, state=None):
    """Деквантование огибающих для SCE (моно). 14496-3 §4.6.18.3.

    env_q -- список огибающих (каждая -- список квант. значений); freq_res -- бит
    разрешения на огибающую (0=low,1=high). Возвращает список линейных огибающих."""
    h = beast(state)
    h.stress(1, 'sbr.deq.env')
    out = []
    for e in range(len(env_q)):
        n = n_high if freq_res[e] else n_low
        row = []
        for k in range(n):
            q = env_q[e][k]
            if amp_res:
                fac = _sbr__exp2fi(q + 6)
            else:
                fac = _sbr__exp2fi((q >> 1) + 6) * _sbr__EXP2_TAB[q & 1]
            if fac > 1e+20:
                fac = 1.0
            row.append(fac)
        out.append(row)
    return out


def _sbr_dequant_noise_sce(noise_q, n_q, state=None):
    """Деквантование шумовых огибающих для SCE. noise_facs = 2^(6 - q)."""
    h = beast(state)
    h.stress(1, 'sbr.deq.noise')
    out = []
    for e in range(len(noise_q)):
        row = []
        for k in range(n_q):
            row.append(_sbr__exp2fi(_sbr_NOISE_FLOOR_OFFSET - noise_q[e][k]))
        out.append(row)
    return out


def _sbr_dequant_coupled(ch0, ch1, n_low, n_high, n_q, amp_res, state=None):
    """Деквант coupled-пары SBR (стерео HE-AAC v1), ISO 14496-3 §4.6.18.3.5.
    ch0 несёт уровень, ch1 -- баланс (панораму). a = 1 (amp_res=1) | 2 (amp_res=0),
    pan = 12 | 24.  E_L = 2^(E0/a + 7) / (1 + 2^((pan-E1)/a)),  E_R = E_L * 2^((pan-E1)/a).
    Шум: Q_L = 2^(6 - Q0 + 1) / (1 + 2^(12 - Q1)),  Q_R = Q_L * 2^(12 - Q1).
    -> (envL, envR, noiseL, noiseR) в той же форме, что у _sbr_dequant_*_sce."""
    h = beast(state)
    h.stress(1, 'sbr.deq.cpl')
    pan = 12 if amp_res else 24
    div = 1.0 if amp_res else 2.0
    envL = []
    envR = []
    for e in range(len(ch0.env)):
        n = n_high if ch0.freq_res[e] else n_low
        rl = []
        rr = []
        for k in range(n):
            t1 = 2.0 ** (ch0.env[e][k] / div + 7)
            t2 = 2.0 ** ((pan - ch1.env[e][k]) / div)
            if t1 > 1e20 or t2 > 1e20:          # враждебные коды: не даём уйти в бесконечность
                t1, t2 = 1.0, 1.0
            f = t1 / (1.0 + t2)
            rl.append(f)
            rr.append(f * t2)
        envL.append(rl)
        envR.append(rr)
    noiseL = []
    noiseR = []
    for e in range(len(ch0.noise)):
        rl = []
        rr = []
        for k in range(n_q):
            t1 = 2.0 ** (_sbr_NOISE_FLOOR_OFFSET - ch0.noise[e][k] + 1)
            t2 = 2.0 ** (12 - ch1.noise[e][k])
            f = t1 / (1.0 + t2)
            rl.append(f)
            rr.append(f * t2)
        noiseL.append(rl)
        noiseR.append(rr)
    return envL, envR, noiseL, noiseR


def _sbr_env_estimate(x_high, sbr, num_env, t_env, freq_res, interpol_freq, f_low, f_high, state=None):
    """Оценка энергии транспонированного ВЧ e_curr[e][m] (14496-3 §4.6.18.7.3).

    x_high[k] -- ВЧ QMF-полосы (списки 40 комплексных). t_env -- границы огибающих.
    Возвращает e_curr: список (по огибающим) списков длиной m."""
    h = beast(state)
    h.stress(1, 'sbr.envest')
    kx1 = sbr.kx
    m1 = sbr.m
    e_curr = []
    for e in range(num_env):
        row = [0.0] * m1
        ilb = t_env[e] * 2 + _sbr_ENV_ADJ_OFFSET
        iub = t_env[e + 1] * 2 + _sbr_ENV_ADJ_OFFSET
        if ilb >= 40:
            e_curr.append(row)
            continue
        if interpol_freq:
            recip = 0.5 / (t_env[e + 1] - t_env[e])
            for mm in range(m1):
                xk = x_high[mm + kx1]
                s = 0.0
                for i in range(ilb, iub):
                    s += xk[i].real * xk[i].real + xk[i].imag * xk[i].imag
                row[mm] = s * recip
        else:
            env_size = 2 * (t_env[e + 1] - t_env[e])
            table = f_high if freq_res[e + 1] else f_low
            n = sbr.n_high if freq_res[e + 1] else sbr.n_low
            for pp in range(n):
                den = env_size * (table[pp + 1] - table[pp])
                s = 0.0
                for k in range(table[pp], table[pp + 1]):
                    xk = x_high[k]
                    for i in range(ilb, iub):
                        s += xk[i].real * xk[i].real + xk[i].imag * xk[i].imag
                s /= den
                for k in range(table[pp], table[pp + 1]):
                    row[k - kx1] = s
        e_curr.append(row)
    return e_curr


def _sbr_sbr_mapping(sbr, env_facs, noise_facs, num_env, num_noise, freq_res, t_env, t_q, e_a, add_harmonic_flag, add_harmonic, s_index_prev, f_low, f_high, f_noise, state=None):
    """Раскладка деквантованных величин по QMF-полосам (14496-3 §4.6.18.7.2).

    Возвращает dict с e_origmapped, q_mapped, s_index_mapped, s_mapped (все [env][m]),
    и s_index_last (для следующего кадра). env_facs/noise_facs уже деквантованы
    (индексы огибающих 1..num_env)."""
    h = beast(state)
    h.stress(1, 'sbr.map')
    kx1 = sbr.kx
    m1 = sbr.m
    n1 = sbr.n_high
    n_q = sbr.n_q
    e_orig = [[0.0] * m1 for _ in range(num_env)]
    q_map = [[0.0] * m1 for _ in range(num_env)]
    s_index = [[0] * m1 for _ in range(num_env + 1)]
    s_index[0] = list(s_index_prev)
    s_mapped = [[0] * m1 for _ in range(num_env)]
    for e in range(num_env):
        fr = freq_res[e + 1]
        table = f_high if fr else f_low
        ilim = n1 if fr else sbr.n_low
        for i in range(ilim):
            for mm in range(table[i], table[i + 1]):
                e_orig[e][mm - kx1] = env_facs[e + 1][i]
        kk = 1 if num_noise > 1 and t_env[e] >= t_q[1] else 0
        for i in range(n_q):
            for mm in range(f_noise[i], f_noise[i + 1]):
                q_map[e][mm - kx1] = noise_facs[kk + 1][i]
        for i in range(n1):
            if add_harmonic_flag:
                m_mid = f_high[i] + f_high[i + 1] >> 1
                cond = e >= e_a[1] or s_index[0][m_mid - kx1] == 1
                s_index[e + 1][m_mid - kx1] = add_harmonic[i] * (1 if cond else 0)
        for i in range(ilim):
            present = 0
            for mm in range(table[i], table[i + 1]):
                if s_index[e + 1][mm - kx1]:
                    present = 1
                    break
            for mm in range(table[i], table[i + 1]):
                s_mapped[e][mm - kx1] = present
    s_index_last = list(s_index[num_env])
    return {'e_orig': e_orig, 'q_map': q_map, 's_index': s_index, 's_mapped': s_mapped, 's_index_last': s_index_last}

_sbr__LIM_WARP = (1.3271517423385681, 1.1850927709415822, 1.1198716040467591)


def _sbr_make_f_tablelim(sbr, f_low, n_low, patches, limiter_bands, state=None):
    """Таблица границ limiter bands f_tablelim + n_lim (14496-3 §4.6.18.3.2.3).

    Возвращает (f_tablelim, n_lim). limiter_bands=0 -> одна полоса [kx, kx+m]."""
    h = beast(state)
    h.stress(1, 'sbr.tablelim')
    kx1 = sbr.kx
    m1 = sbr.m
    if limiter_bands == 0:
        return ([kx1, kx1 + m1], 1)
    warp = _sbr__LIM_WARP[limiter_bands - 1]
    num_patches, patch_nsub, _ = patches
    patch_borders = [kx1]
    for k in range(num_patches):
        patch_borders.append(patch_borders[-1] + patch_nsub[k])
    tab = list(f_low[:n_low + 1])
    if num_patches > 1:
        tab.extend(patch_borders[1:num_patches])
    tab.sort()
    n_lim = n_low + num_patches - 1
    out = [tab[0]]
    i = 1
    pb = set(patch_borders)
    while len(out) - 1 < n_lim and i < len(tab):
        cur = out[-1]
        nxt = tab[i]
        if nxt >= cur * warp:
            out.append(nxt)
            i += 1
        elif nxt == cur or nxt not in pb:
            i += 1
            n_lim -= 1
        elif cur not in pb:
            out[-1] = nxt
            i += 1
            n_lim -= 1
        else:
            out.append(nxt)
            i += 1
    return (out, n_lim)

_sbr__FLT_MIN = _sys.float_info.min

_sbr__FLT_EPS = _sys.float_info.epsilon

_sbr__LIMGAIN = (0.70795, 1.0, 1.41254, 10000000000.0)

_sbr__MAXGAIN_BOOST = 1.584893192


def _sbr_sbr_gain_calc(sbr, mapped, e_curr, num_env, e_a, f_tablelim, n_lim, limiter_gains, state=None):
    """Расчёт усиления (14496-3 §4.6.18.7.5): gain[e][m], q_m, s_m под целевую огибающую,
    с ограничителем и boost. mapped -- результат sbr_mapping. Возвращает (gain,q_m,s_m)."""
    h = beast(state)
    h.stress(1, 'sbr.gain')
    kx1 = sbr.kx
    m1 = sbr.m
    e_orig = mapped['e_orig']
    q_map = mapped['q_map']
    s_index = mapped['s_index']
    s_mapped = mapped['s_mapped']
    gain = [[0.0] * m1 for _ in range(num_env)]
    q_m = [[0.0] * m1 for _ in range(num_env)]
    s_m = [[0.0] * m1 for _ in range(num_env)]
    for e in range(num_env):
        delta = 0 if e == e_a[1] or e == e_a[0] else 1
        for k in range(n_lim):
            lo = f_tablelim[k] - kx1
            hi = f_tablelim[k + 1] - kx1
            for mm in range(lo, hi):
                temp = e_orig[e][mm] / (1.0 + q_map[e][mm])
                q_m[e][mm] = _math.sqrt(temp * q_map[e][mm])
                s_m[e][mm] = _math.sqrt(temp * s_index[e + 1][mm])
                # gain (14496-3 §4.6.18.7.5): знаменатель ВСЕГДА (1+e_curr)(1+q_map).
                # синус ЕСТЬ -> числитель e_orig; синуса НЕТ (шум) -> числитель e_orig*q_map.
                # delta НЕ входит в gain (только в boost-сумму ниже).
                if s_mapped[e][mm]:
                    gain[e][mm] = _math.sqrt(e_orig[e][mm] / ((1.0 + e_curr[e][mm]) * (1.0 + q_map[e][mm])))
                else:
                    gain[e][mm] = _math.sqrt(e_orig[e][mm] * q_map[e][mm] / ((1.0 + e_curr[e][mm]) * (1.0 + q_map[e][mm])))
                gain[e][mm] += _sbr__FLT_MIN
            sum0 = sum1 = 0.0
            for mm in range(lo, hi):
                sum0 += e_orig[e][mm]
                sum1 += e_curr[e][mm]
            gain_max = _sbr__LIMGAIN[limiter_gains] * _math.sqrt((_sbr__FLT_EPS + sum0) / (_sbr__FLT_EPS + sum1))
            gain_max = min(100000.0, gain_max)
            for mm in range(lo, hi):
                q_m_max = q_m[e][mm] * gain_max / gain[e][mm]
                q_m[e][mm] = min(q_m[e][mm], q_m_max)
                gain[e][mm] = min(gain[e][mm], gain_max)
            sum0 = sum1 = 0.0
            for mm in range(lo, hi):
                sum0 += e_orig[e][mm]
                sum1 += e_curr[e][mm] * gain[e][mm] * gain[e][mm] + s_m[e][mm] * s_m[e][mm] + (q_m[e][mm] * q_m[e][mm] if delta and (not s_m[e][mm]) else 0.0)
            gain_boost = _math.sqrt((_sbr__FLT_EPS + sum0) / (_sbr__FLT_EPS + sum1))
            gain_boost = min(_sbr__MAXGAIN_BOOST, gain_boost)
            for mm in range(lo, hi):
                gain[e][mm] *= gain_boost
                q_m[e][mm] *= gain_boost
                s_m[e][mm] *= gain_boost
    return (gain, q_m, s_m)

_sbr__H_SMOOTH = (0.33333333333333, 0.30150283239582, 0.21816949906249, 0.11516383427084, 0.03183050093751)


def _sbr_hf_assemble(x_high, sbr, gain, q_m, s_m, num_env, t_env, e_a, smoothing_mode, reset, f_index_noise, f_index_sine, g_temp, q_temp, t_env_old, state=None):
    """Сборка ВЧ-сигнала Y (14496-3 §4.6.18.7.6): сглаживание gain, применение к X_high,
    добавление шума и синусоид с фазами.

    x_high[k] -- ВЧ QMF (списки 40 комплексных). g_temp/q_temp -- буферы сглаживания
    (списки списков, переносятся между кадрами). Возвращает
    (Y, f_index_noise, f_index_sine, s_index_last): Y[i][m] комплексные."""
    h = beast(state)
    h.stress(1, 'sbr.assemble')
    kx = sbr.kx
    m_max = sbr.m
    h_sl = 0 if smoothing_mode else 4
    noise_tab = _sbr_sbr_noise_table()
    idx_noise = f_index_noise
    idx_sine = f_index_sine
    if reset:
        for i in range(h_sl):
            g_temp[i + 2 * t_env[0]] = list(gain[0])
            q_temp[i + 2 * t_env[0]] = list(q_m[0])
    elif h_sl:
        for i in range(4):
            g_temp[i + 2 * t_env[0]] = list(g_temp[i + 2 * t_env_old])
            q_temp[i + 2 * t_env[0]] = list(q_temp[i + 2 * t_env_old])
    for e in range(num_env):
        for i in range(2 * t_env[e], 2 * t_env[e + 1]):
            g_temp[h_sl + i] = list(gain[e])
            q_temp[h_sl + i] = list(q_m[e])
    n_slots = 2 * t_env[num_env]
    Y = [[0j] * m_max for _ in range(n_slots)]
    for e in range(num_env):
        for i in range(2 * t_env[e], 2 * t_env[e + 1]):
            if h_sl and e != e_a[0] and (e != e_a[1]):
                g_filt = [0.0] * m_max
                q_filt = [0.0] * m_max
                for mm in range(m_max):
                    gf = qf = 0.0
                    for j in range(h_sl + 1):
                        gf += g_temp[i + h_sl - j][mm] * _sbr__H_SMOOTH[j]
                        qf += q_temp[i + h_sl - j][mm] * _sbr__H_SMOOTH[j]
                    g_filt[mm] = gf
                    q_filt[mm] = qf
            else:
                g_filt = g_temp[i + h_sl]
                q_filt = q_temp[i]
            slot = i + _sbr_ENV_ADJ_OFFSET
            yrow = Y[i]
            for mm in range(m_max):
                xv = x_high[kx + mm][slot]
                yrow[mm] = complex(xv.real * g_filt[mm], xv.imag * g_filt[mm])
            if e != e_a[0] and e != e_a[1]:
                sinus = e >= 0
                phi_sign0 = 1.0 - 2.0 * (idx_sine & 1)
                phi_sign1 = 1.0 - 2.0 * (idx_sine + 1 & 1)
                for mm in range(m_max):
                    idx_noise = idx_noise + 1 & 511
                    if s_m[e][mm] != 0.0:
                        if kx + mm + idx_sine & 1:
                            yrow[mm] = complex(yrow[mm].real, yrow[mm].imag + s_m[e][mm] * (1 - 2 * (kx + mm >> 0 & 0)))
                        else:
                            yrow[mm] = complex(yrow[mm].real + s_m[e][mm] * (1 - 2 * (idx_sine & 1)), yrow[mm].imag)
                    else:
                        nt = noise_tab[idx_noise]
                        yrow[mm] = complex(yrow[mm].real + q_filt[mm] * nt[0], yrow[mm].imag + q_filt[mm] * nt[1])
            else:
                for mm in range(m_max):
                    idx_noise = idx_noise + 1 & 511
                    if s_m[e][mm] != 0.0:
                        if idx_sine & 1:
                            yrow[mm] = complex(yrow[mm].real, yrow[mm].imag + s_m[e][mm])
                        else:
                            yrow[mm] = complex(yrow[mm].real + s_m[e][mm], yrow[mm].imag)
            idx_sine = idx_sine + 1 & 3
    return (Y, idx_noise, idx_sine)


def _sbr_build_time_grid(ch, num_slots, e_a_prev1, num_env_old, state=None):
    """Сетка огибающих во времени: t_env, t_q, e_a (14496-3 §4.6.18.6.3).

    ch -- разобранный SbrChannel (frame_class, num_env, rel_bord_*, var_bord_*, pointer).
    num_slots -- число QMF-слотов (16 для 1024). e_a_prev1 -- e_a[1] прошлого кадра.
    Возвращает (t_env[num_env+1], t_q[num_noise+1], e_a[2])."""
    h = beast(state)
    h.stress(1, 'sbr.grid.time')
    fc = ch.frame_class
    ne = ch.num_env
    abs_bord_trail = num_slots
    bs_pointer = ch.pointer
    t_env = [0] * (ne + 1)
    if fc == _sbr_FIXFIX:
        t_env[0] = 0
        t_env[ne] = abs_bord_trail
        step = (abs_bord_trail + (ne >> 1)) // ne
        for i in range(ne - 1):
            t_env[i + 1] = t_env[i] + step
    elif fc == _sbr_FIXVAR:
        abs_bord_trail += ch.var_bord_1
        t_env[0] = 0
        t_env[ne] = abs_bord_trail
        for i in range(len(ch.rel_bord_1)):
            t_env[ne - 1 - i] = t_env[ne - i] - ch.rel_bord_1[i]
    elif fc == _sbr_VARFIX:
        t_env[0] = ch.var_bord_0
        t_env[ne] = abs_bord_trail
        for i in range(len(ch.rel_bord_0)):
            t_env[i + 1] = t_env[i] + ch.rel_bord_0[i]
    else:
        t_env[0] = ch.var_bord_0
        abs_bord_trail += ch.var_bord_1
        t_env[ne] = abs_bord_trail
        for i in range(len(ch.rel_bord_0)):
            t_env[i + 1] = t_env[i] + ch.rel_bord_0[i]
        for i in range(len(ch.rel_bord_1)):
            t_env[ne - 1 - i] = t_env[ne - i] - ch.rel_bord_1[i]
    for i in range(1, ne + 1):
        if t_env[i - 1] >= t_env[i]:
            raise MalformedError('SBR: non-monotone time borders')
    num_noise = (1 if ne > 1 else 0) + 1
    t_q = [0] * (num_noise + 1)
    t_q[0] = t_env[0]
    t_q[num_noise] = t_env[ne]
    if num_noise > 1:
        if fc == _sbr_FIXFIX:
            idx = ne >> 1
        elif fc & 1:
            idx = ne - max(bs_pointer - 1, 1)
        elif bs_pointer == 0:
            idx = 1
        elif bs_pointer == 1:
            idx = ne - 1
        else:
            idx = bs_pointer - 1
        t_q[1] = t_env[idx]
    e_a = [0, 0]
    e_a[0] = -(1 if e_a_prev1 != num_env_old else 0)
    e_a[1] = -1
    if fc & 1 and bs_pointer:
        e_a[1] = ne + 1 - bs_pointer
    elif fc == _sbr_VARFIX and bs_pointer > 1:
        e_a[1] = bs_pointer - 1
    return (t_env, t_q, e_a)
