# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""AAC: временное шумоформирование, TNS (ISO/IEC 14496-3 §4.6.9)."""
import math
from ...core.common import (MalformedError, beast)


_aac_TNS_MAX_ORDER_LONG = 12

_aac_TNS_MAX_ORDER_SHORT = 7

_aac__HALF_PI = math.pi / 2.0


def _aac__tns_coef(value, coef_res, coef_compress):
    """Обратное квантование одного коэффициента отражения."""
    crb = coef_res + 3
    clen = crb - coef_compress
    half = 1 << clen - 1
    tmp = value - (1 << clen) if value >= half else value
    grid = 1 << crb - 1
    if tmp >= 0:
        iq = (grid - 0.5) / _aac__HALF_PI
    else:
        iq = (grid + 0.5) / _aac__HALF_PI
    return math.sin(tmp / iq)


def _aac__tns_lpc(refl, order):
    """Коэффициенты отражения -> LPC a[0..order] (a[0]=1). Рекурсия Левинсона."""
    a = [0.0] * (order + 1)
    a[0] = 1.0
    for m in range(1, order + 1):
        b = list(a)
        k = refl[m - 1]
        for i in range(1, m):
            b[i] = a[i] + k * a[m - i]
        for i in range(1, m):
            a[i] = b[i]
        a[m] = k
    return a


def _aac__ar_filter(win, start, size, inc, lpc, order):
    """y[n] = x[n] - sum_{j=1..order} a[j]*y[n-j], по направлению inc (+1 / -1)."""
    state = [0.0] * order
    idx = start
    for _ in range(size):
        y = win[idx]
        for j in range(order):
            y -= state[j] * lpc[j + 1]
        for j in range(order - 1, 0, -1):
            state[j] = state[j - 1]
        if order:
            state[0] = y
        win[idx] = y
        idx += inc


def _aac_apply_tns(windows, ics, tns, state=None):
    """Применить TNS к вещественным окнам (in-place). tns -- из parse_tns_data():
    список по окнам, каждое -- список фильтров. Само-вооружён."""
    h = beast(state)
    h.stress(1, 'aac.tns')
    if not tns:
        return windows
    short = ics.is_short()
    max_order = _aac_TNS_MAX_ORDER_SHORT if short else _aac_TNS_MAX_ORDER_LONG
    swb = ics.swb_offset
    num_swb = ics.num_swb
    max_sfb = ics.max_sfb
    nwin = len(windows)
    for w in range(min(len(tns), nwin)):
        win = windows[w]
        wlen = len(win)
        bottom = num_swb
        for filt in tns[w]:
            top = bottom
            length = filt['length']
            bottom = top - length
            if bottom < 0:
                bottom = 0
            order = filt['order']
            if order == 0:
                continue
            if order > max_order:
                raise MalformedError('AAC: TNS order %d > max %d for this block' % (order, max_order))
            lo = bottom if bottom < max_sfb else max_sfb
            hi = top if top < max_sfb else max_sfb
            start = swb[lo]
            end = swb[hi]
            if end > wlen:
                end = wlen
            size = end - start
            if size <= 0:
                continue
            h.stress(size, 'aac.tns')
            refl = [_aac__tns_coef(c, filt['coef_res'], filt['coef_compress']) for c in filt['coefs']]
            lpc = _aac__tns_lpc(refl, order)
            if filt['direction']:
                _aac__ar_filter(win, end - 1, size, -1, lpc, order)
            else:
                _aac__ar_filter(win, start, size, 1, lpc, order)
    return windows
