# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""AAC: M/S и intensity-стерео (ISO/IEC 14496-3 §4.6.8)."""
from .syntax import (_aac_INTENSITY_HCB, _aac_INTENSITY_HCB2, _aac_NOISE_HCB)
from ...core.common import (beast)


_aac__MS_NONE = 0

_aac__MS_PER_BAND = 1

_aac__MS_ALL = 2


def _aac_apply_ms(lwins, rwins, ics, ms_mask, ms_used, cb_left, cb_right, state=None):
    """Mid/Side по-полосно (in-place). ms_mask: 0 нет, 1 по маске, 2 все полосы."""
    h = beast(state)
    h.stress(1, 'aac.ms')
    if ms_mask == _aac__MS_NONE:
        return
    swb = ics.swb_offset
    win0 = 0
    for g in range(ics.num_window_groups):
        wgl = ics.window_group_length[g]
        for sfb in range(ics.max_sfb):
            if ms_mask == _aac__MS_PER_BAND and (not ms_used[g][sfb]):
                continue
            if cb_left[g][sfb] >= _aac_NOISE_HCB or cb_right[g][sfb] >= _aac_NOISE_HCB:
                continue
            lo = swb[sfb]
            hi = swb[sfb + 1]
            h.stress(hi - lo, 'aac.ms')
            for w in range(win0, win0 + wgl):
                lw = lwins[w]
                rw = rwins[w]
                for i in range(lo, hi):
                    m = lw[i]
                    s = rw[i]
                    lw[i] = m + s
                    rw[i] = m - s
        win0 += wgl


def _aac_apply_intensity(lwins, rwins, ics, cb_right, sf_right, ms_mask, ms_used, state=None):
    """Intensity: правый канал = масштабированный левый. Левый не трогаем."""
    h = beast(state)
    h.stress(1, 'aac.intensity')
    swb = ics.swb_offset
    win0 = 0
    for g in range(ics.num_window_groups):
        wgl = ics.window_group_length[g]
        for sfb in range(ics.max_sfb):
            cb = cb_right[g][sfb]
            if cb != _aac_INTENSITY_HCB and cb != _aac_INTENSITY_HCB2:
                continue
            c = 1 if cb == _aac_INTENSITY_HCB else -1
            if ms_mask == _aac__MS_PER_BAND and ms_used[g][sfb]:
                c = -c
            elif ms_mask == _aac__MS_ALL:
                c = -c
            scale = c * 2.0 ** (-sf_right[g][sfb] / 4.0)
            lo = swb[sfb]
            hi = swb[sfb + 1]
            h.stress(hi - lo, 'aac.intensity')
            for w in range(win0, win0 + wgl):
                lw = lwins[w]
                rw = rwins[w]
                for i in range(lo, hi):
                    rw[i] = scale * lw[i]
        win0 += wgl
