# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""AAC: обратное квантование спектра, импульсы, PNS (ISO/IEC 14496-3 §4.6.1, §4.6.3, §4.6.13)."""
import math
from .syntax import (_aac_INTENSITY_HCB, _aac_INTENSITY_HCB2, _aac_NOISE_HCB, _aac_ZERO_HCB)
from .tables import (_aac_iquant)
from ...core.common import (MalformedError, beast)
from ...dsp.tools import (gain, spectrum)


_aac__SF_GAIN = [2.0 ** ((s - 100) / 4.0) for s in range(256)]

_aac__NRG_MIN = -100

_aac__NRG_MAX = 155

_aac__NRG_GAIN = [2.0 ** (n / 4.0) for n in range(_aac__NRG_MIN, _aac__NRG_MAX + 1)]


class _aac_Lcg:
    """Линейный конгруэнтный ГПСЧ для PNS. Стандарт не задаёт генератор шума
    (реализационно-зависим), поэтому берём детерминированный -- воспроизводимые тесты."""
    __slots__ = ('state',)

    def __init__(self, seed=523124044):
        self.state = seed & 4294967295

    def next_signed(self):
        self.state = self.state * 1664525 + 1013904223 & 4294967295
        v = self.state
        return v - 4294967296 if v >= 2147483648 else v


def _aac_apply_pulses(coeffs, ics, pulse):
    """Импульсы добавляются к КВАНТОВАННОМУ спектру (только длинные блоки)."""
    k = ics.swb_offset[pulse['start_sfb']]
    n = len(coeffs)
    for i in range(pulse['n']):
        k += pulse['offsets'][i]
        if k >= n:
            raise MalformedError('AAC: pulse offset %d beyond spectrum' % k)
        if coeffs[k] > 0:
            coeffs[k] += pulse['amps'][i]
        else:
            coeffs[k] -= pulse['amps'][i]


def _aac__fill_noise(win, start, width, nrg, rng):
    """PNS: шум единичной энергии в полосе, масштабированный на 2^(nrg/4)."""
    if nrg < _aac__NRG_MIN:
        nrg = _aac__NRG_MIN
    elif nrg > _aac__NRG_MAX:
        nrg = _aac__NRG_MAX
    energy = 0.0
    for i in range(width):
        v = float(rng.next_signed())
        win[start + i] = v
        energy += v * v
    if energy <= 0.0:
        return
    scale = _aac__NRG_GAIN[nrg - _aac__NRG_MIN] / math.sqrt(energy)
    for i in range(width):
        win[start + i] *= scale


def _aac_dequantize(ics, section_cb, scalefactors, spectrum, pulse=None, rng=None, state=None):
    """Квантованный спектр по группам -> вещественные окна.

    -> list окон: 1 окно по 1024 (длинный блок) или 8 окон по 128 (короткие).
    Само-вооружён; заряд авансом по известному размеру."""
    h = beast(state)
    h.stress(1, 'aac.dequant')
    if rng is None:
        rng = _aac_Lcg()
    short = ics.is_short()
    win_len = 128 if short else 1024
    nwin = 8 if short else 1
    total = win_len * nwin
    h.stress(total, 'aac.dequant')
    h.charge(total * 8, 'aac.dequant')
    windows = [[0.0] * win_len for _ in range(nwin)]
    swb = ics.swb_offset
    if pulse is not None:
        if short:
            raise MalformedError('AAC: pulse_data in short block')
        _aac_apply_pulses(spectrum[0], ics, pulse)
    win0 = 0
    for g in range(ics.num_window_groups):
        coeffs = spectrum[g]
        wgl = ics.window_group_length[g]
        sf_row = scalefactors[g]
        cb_row = section_cb[g]
        pos = 0
        for sfb in range(ics.max_sfb):
            cb = cb_row[sfb]
            start = swb[sfb]
            width = swb[sfb + 1] - start
            if cb == _aac_ZERO_HCB or cb == _aac_INTENSITY_HCB or cb == _aac_INTENSITY_HCB2:
                pos += width * wgl
                continue
            if cb == _aac_NOISE_HCB:
                nrg = sf_row[sfb]
                for w in range(wgl):
                    _aac__fill_noise(windows[win0 + w], start, width, nrg, rng)
                pos += width * wgl
                continue
            sf = sf_row[sfb]
            if sf < 0 or sf > 255:
                raise MalformedError('AAC: scalefactor %d out of range' % sf)
            gain = _aac__SF_GAIN[sf]
            for w in range(wgl):
                win = windows[win0 + w]
                base = start
                for b in range(width):
                    q = coeffs[pos]
                    pos += 1
                    if q:
                        win[base + b] = _aac_iquant(q) * gain
        win0 += wgl
    return windows
