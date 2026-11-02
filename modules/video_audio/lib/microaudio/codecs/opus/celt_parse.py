# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""microaudio.codecs.opus.celt_parse -- разбор кадра CELT (символы битстрима, до форм полос включительно).

RFC 6716 §4.3: порядок символов (Table 56), PDF (Tables 56-63), §4.3.1-§4.3.3 (энергии, tf, spread,
boost, распределение бит); детали -- по нормативной реализации (приложение A).
"""
import math
from .celt_bands import (_celt_decode_shapes)
from .celt_tables import (_CELT_EDGES, _CELT_ALLOC, _CELT_TRIM_PDF, _CELT_TAPSET_PDF, _CELT_TF_ADJ,
                          _CELT_LAPLACE_INTER, _CELT_LAPLACE_INTRA, _CELT_SMALL_ENERGY_ICDF, _CELT_CAPS,
                          _CELT_LOGN, _CELT_LOG2_FRAC, _CELT_EXP2_Q14, _CELT_PULSE_OFFSETS, _CELT_PULSE_CACHE)

_CELT_SPREAD_ICDF = (25, 23, 2, 0)          # RFC Table 56: PDF {7, 2, 21, 2}/32 в форме icdf (ftb = 5)
_CELT_FINE_OFFSET = 21                       # смещение точной энергии, 1/8 бита
_CELT_MAX_FINE = 8                           # не более 8 бит точной энергии на канал
_CELT_NROWS = 11                             # RFC Table 57: строк качества


class _celt_Frame:
    """Разобранные параметры кадра CELT."""
    __slots__ = ('LM', 'C', 'start', 'end', 'total_bits', 'silence', 'pf_period', 'pf_gain', 'pf_tapset',
                 'transient', 'intra', 'coarse', 'tf_res', 'tf_select', 'spread', 'boost', 'trim',
                 'alloc_budget', 'anti_rsv', 'coded_bands', 'intensity', 'dual', 'balance', 'pulses',
                 'fine_quant', 'fine_prio', 'fine', 'caps', 'tell_after_trim', 'tell_before_fine', 'anti_collapse',
                 'final_fine', 'norm', 'masks', 'seed_out')


def _celt_laplace(dec, fs, decay):
    """Значение по распределению Лапласа (вероятность нуля fs/32768, затухание decay/16384)."""
    fm = dec.target(32768)
    fl = 0
    val = 0
    if fm >= fs:
        val = 1
        fl = fs
        nxt = (((32768 - 32 - fs) * (16384 - decay)) >> 15) + 1
        while nxt > 1 and fm >= fl + 2 * nxt:
            nxt *= 2
            fl += nxt
            nxt = (((nxt - 2) * decay) >> 15) + 1
            val += 1
        if nxt <= 1:
            di = (fm - fl) >> 1
            val += di
            fl += 2 * di
        if fm < fl + nxt:
            val = -val
        else:
            fl += nxt
    else:
        nxt = fs
    dec.commit(fl, min(fl + nxt, 32768), 32768)
    return val


def _celt_parse_frame(dec, frame_len, LM, C, start, end):
    """Разбор кадра CELT до форм полос. frame_len -- байт кадра (для Hybrid -- без redundancy);
    LM -- 0..3; C -- каналов в кадре; start/end -- полосы (Hybrid: start = 17)."""
    f = _celt_Frame()
    f.LM, f.C, f.start, f.end = LM, C, start, end
    total = frame_len * 8
    f.total_bits = total
    # --- заголовок
    tell = dec.tell()
    if tell >= total:
        f.silence = 1
    elif tell == 1:
        f.silence = dec.flag(15)
    else:
        f.silence = 0
    if f.silence:
        dec.bits_total += total - dec.tell()           # позиция -> конец кадра: дальнейшие проверки ложны
    f.pf_period, f.pf_gain, f.pf_tapset = 0, 0, 0
    if start == 0 and dec.tell() + 16 <= total:
        if dec.flag(1):
            octave = dec.uniform(6)
            f.pf_period = (16 << octave) + dec.raw(4 + octave) - 1
            f.pf_gain = dec.raw(3) + 1                  # усиление = 3*(g+1)/32 (RFC §4.3.7.1)
            if dec.tell() + 2 <= total:
                f.pf_tapset = dec.symbol_icdf((2, 1, 0), 2)
    f.transient = dec.flag(3) if (LM > 0 and dec.tell() + 3 <= total) else 0
    f.intra = dec.flag(3) if dec.tell() + 3 <= total else 0
    # --- грубая энергия
    model = (_CELT_LAPLACE_INTRA if f.intra else _CELT_LAPLACE_INTER)[LM]
    coarse = [[0] * 21 for _ in range(C)]
    for i in range(start, end):
        p0, dc = model[min(i, 20)]
        for c in range(C):
            room = total - dec.tell()
            if room >= 15:
                q = _celt_laplace(dec, p0 << 7, dc << 6)
            elif room >= 2:
                q = dec.symbol_icdf(_CELT_SMALL_ENERGY_ICDF, 2)
                q = (q >> 1) ^ -(q & 1)
            elif room >= 1:
                q = -dec.flag(1)
            else:
                q = -1
            coarse[c][i] = q
    f.coarse = coarse
    # --- tf
    budget = total
    tell = dec.tell()
    first_logp = 2 if f.transient else 4
    rest_logp = 4 if f.transient else 5
    reserve = LM > 0 and tell + first_logp + 1 <= budget
    if reserve:
        budget -= 1
    state = 0
    changed = 0
    tf_flags = [0] * 21
    logp = first_logp
    for i in range(start, end):
        if dec.tell() + logp <= budget:
            state ^= dec.flag(logp)
            changed |= state
        tf_flags[i] = state
        logp = rest_logp
    adj = _CELT_TF_ADJ
    sel = 0
    if reserve and adj[(f.transient, 0)][LM][changed] != adj[(f.transient, 1)][LM][changed]:
        sel = dec.flag(1)
    f.tf_select = sel
    f.tf_res = [adj[(f.transient, sel)][LM][tf_flags[i]] for i in range(21)]
    # --- spread
    f.spread = dec.symbol_icdf(_CELT_SPREAD_ICDF, 5) if dec.tell() + 4 <= total else 2
    # --- caps и boost (RFC §4.3.3)
    E = _CELT_EDGES
    caps = [((_CELT_CAPS[21 * (2 * LM + C - 1) + i] + 64) * C * ((E[i + 1] - E[i]) << LM)) >> 2 for i in range(21)]
    f.caps = caps
    total8 = total << 3
    boost = [0] * 21
    dyn_logp = 6
    total_boost = 0
    for i in range(start, end):
        width = C * ((E[i + 1] - E[i]) << LM)
        quanta = min(width << 3, max(6 << 3, width))
        loop_logp = dyn_logp
        b = 0
        while dec.tell_eighths() + (loop_logp << 3) < total8 and b < caps[i]:
            if not dec.flag(loop_logp):
                break
            b += quanta
            total8 -= quanta
            loop_logp = 1
        boost[i] = b
        total_boost += b
        if b > 0:
            dyn_logp = max(2, dyn_logp - 1)
    f.boost = boost
    # --- trim (RFC §4.3.3)
    f.trim = dec.symbol(_CELT_TRIM_PDF) if dec.tell_eighths() + 48 <= total8 else 5
    f.tell_after_trim = dec.tell_eighths()
    # --- распределение
    bits = (frame_len * 8 << 3) - dec.tell_eighths() - 1
    anti = 8 if (f.transient and LM >= 2 and bits >= (LM + 2) << 3) else 0
    bits -= anti
    f.anti_rsv = anti
    f.alloc_budget = bits
    _celt_allocate(dec, f, bits)
    f.tell_before_fine = dec.tell_eighths()
    # --- точная энергия: сырые биты, полоса за полосой, канал за каналом
    fine = [[0] * 21 for _ in range(C)]
    for i in range(start, end):
        q = f.fine_quant[i]
        if q > 0:
            for c in range(C):
                fine[c][i] = dec.raw(q)
    f.fine = fine
    return f


def _celt_allocate(dec, f, total):
    """RFC 6716 §4.3.3: ядро распределения бит. Заполняет f.pulses (биты формы, 1/8), f.fine_quant,
    f.fine_prio, f.coded_bands, f.intensity, f.dual, f.balance. Читает флаги skip, intensity, dual."""
    LM, C, start, end = f.LM, f.C, f.start, f.end
    E = _CELT_EDGES
    caps = f.caps
    boost = f.boost
    stereo = 1 if C == 2 else 0
    total = max(total, 0)
    skip_rsv = 8 if total >= 8 else 0
    total -= skip_rsv
    int_rsv = dual_rsv = 0
    if stereo:
        int_rsv = _CELT_LOG2_FRAC[end - start]
        if int_rsv > total:
            int_rsv = 0
        else:
            total -= int_rsv
            dual_rsv = 8 if total >= 8 else 0
            total -= dual_rsv
    thresh = [0] * 21
    trim_off = [0] * 21
    for j in range(start, end):
        w = E[j + 1] - E[j]
        thresh[j] = max(C << 3, (3 * w << LM << 3) >> 4)
        trim_off[j] = (C * w * (f.trim - 5 - LM) * (end - j - 1) * (1 << (LM + 3))) >> 6   # вниз
        if (w << LM) == 1:
            trim_off[j] -= C << 3

    def row_bits(r, j):
        w = E[j + 1] - E[j]
        return (C * w * _CELT_ALLOC[j][r] << LM) >> 2

    lo, hi = 1, _CELT_NROWS - 1
    while lo <= hi:                                            # бисекция строк
        mid = (lo + hi) >> 1
        psum = 0
        done = False
        for j in range(end - 1, start - 1, -1):
            b = row_bits(mid, j)
            if b > 0:
                b = max(0, b + trim_off[j])
            b += boost[j]
            if b >= thresh[j] or done:
                done = True
                psum += min(b, caps[j])
            elif b >= C << 3:
                psum += C << 3
        if psum > total:
            hi = mid - 1
        else:
            lo = mid + 1
    hi = lo
    lo -= 1
    skip_start = start
    low = [0] * 21
    delta = [0] * 21
    for j in range(start, end):
        x1 = row_bits(lo, j)
        x2 = caps[j] if hi >= _CELT_NROWS else row_bits(hi, j)
        if x1 > 0:
            x1 = max(0, x1 + trim_off[j])
        if x2 > 0:
            x2 = max(0, x2 + trim_off[j])
        if lo > 0:
            x1 += boost[j]
        x2 += boost[j]
        if boost[j] > 0:
            skip_start = j
        low[j] = x1
        delta[j] = max(0, x2 - x1)
    ilo, ihi = 0, 64
    for _ in range(6):                                         # интерполяция 1/64
        mid = (ilo + ihi) >> 1
        psum = 0
        done = False
        for j in range(end - 1, start - 1, -1):
            t = low[j] + ((mid * delta[j]) >> 6)
            if t >= thresh[j] or done:
                done = True
                psum += min(t, caps[j])
            elif t >= C << 3:
                psum += C << 3
        if psum > total:
            ihi = mid
        else:
            ilo = mid
    bits = [0] * 21
    psum = 0
    done = False
    for j in range(end - 1, start - 1, -1):
        t = low[j] + ((ilo * delta[j]) >> 6)
        if t < thresh[j] and not done:
            t = (C << 3) if t >= C << 3 else 0
        else:
            done = True
        t = min(t, caps[j])
        bits[j] = t
        psum += t
    coded = end
    while True:                                                # цикл skip, сверху вниз
        j = coded - 1
        if j <= skip_start:
            total += skip_rsv
            break
        left = total - psum
        per = left // (E[coded] - E[start])
        left -= (E[coded] - E[start]) * per
        rem = max(left - (E[j] - E[start]), 0)
        band_bits = bits[j] + per * (E[coded] - E[j]) + rem
        if band_bits >= max(thresh[j], (C << 3) + 8):
            if dec.flag(1):
                break
            psum += 8
            band_bits -= 8
        psum -= bits[j] + int_rsv
        if int_rsv > 0:
            int_rsv = _CELT_LOG2_FRAC[j - start]
        psum += int_rsv
        if band_bits >= C << 3:
            psum += C << 3
            bits[j] = C << 3
        else:
            bits[j] = 0
        coded -= 1
    intensity = 0
    dual = 0
    if int_rsv > 0:
        intensity = start + dec.uniform(coded + 1 - start)
    if intensity <= start:
        total += dual_rsv
        dual_rsv = 0
    if dual_rsv > 0:
        dual = dec.flag(1)
    left = total - psum                                        # перераспределение остатка
    per = left // (E[coded] - E[start])
    left -= (E[coded] - E[start]) * per
    for j in range(start, coded):
        bits[j] += per * (E[j + 1] - E[j])
    for j in range(start, coded):
        t = min(left, E[j + 1] - E[j])
        bits[j] += t
        left -= t
    fine_q = [0] * 21
    prio = [0] * 21
    carry = 0
    for j in range(start, coded):                             # деление на форму и точную энергию
        N0 = E[j + 1] - E[j]
        N = N0 << LM
        bit = bits[j] + carry
        if N > 1:
            excess = max(bit - caps[j], 0)
            bits[j] = bit - excess
            den = C * N + (1 if (C == 2 and N > 2 and not dual and j < intensity) else 0)
            nclogn = den * (_CELT_LOGN[j] + (LM << 3))
            offset = (nclogn >> 1) - den * _CELT_FINE_OFFSET
            if N == 2:
                offset += den << 3 >> 2
            if bits[j] + offset < den * 2 << 3:
                offset += nclogn >> 2
            elif bits[j] + offset < den * 3 << 3:
                offset += nclogn >> 3
            fq = max(0, bits[j] + offset + (den << 2))
            fq = (fq // den) >> 3
            if C * fq > (bits[j] >> 3):
                fq = bits[j] >> stereo >> 3
            fq = min(fq, _CELT_MAX_FINE)
            prio[j] = 1 if fq * (den << 3) >= bits[j] + offset else 0
            bits[j] -= C * fq << 3
        else:
            excess = max(0, bit - (C << 3))
            bits[j] = bit - excess
            fq = 0
            prio[j] = 1
        if excess > 0:
            extra = min(excess >> (stereo + 3), _CELT_MAX_FINE - fq)
            fq += extra
            extra_bits = extra * C << 3
            prio[j] = 1 if extra_bits >= excess - carry else 0
            excess -= extra_bits
        carry = excess
        fine_q[j] = fq
    for j in range(coded, end):                               # пропущенные полосы -- всё в точную энергию
        fine_q[j] = bits[j] >> stereo >> 3
        bits[j] = 0
        prio[j] = 1 if fine_q[j] < 1 else 0
    f.pulses = bits
    f.fine_quant = fine_q
    f.fine_prio = prio
    f.coded_bands = coded
    f.intensity = intensity
    f.dual = dual
    f.balance = carry


