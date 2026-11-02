# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Разбор SILK-слоя кадра Opus (только символы битстрима) по RFC 6716 §4.2.2-§4.2.7.8; таблицы --
silk_tables. Синтез сигнала -- silk_synth.
"""
from ...core.common import (MalformedError)
from .silk_tables import (_SILK_LBRR_FLAGS_PDF, _SILK_STEREO_PDF, _SILK_MID_ONLY_PDF, _SILK_FRAME_TYPE_PDF,
                          _SILK_GAIN_MSB_PDF, _SILK_GAIN_LSB_PDF, _SILK_GAIN_DELTA_PDF, _SILK_NLSF_S1_PDF,
                          _SILK_NLSF_S2_PDF, _SILK_NLSF_S2_SELECT_NBMB, _SILK_NLSF_S2_SELECT_WB,
                          _SILK_NLSF_EXT_PDF, _SILK_NLSF_INTERP_PDF, _SILK_LAG_HIGH_PDF, _SILK_LAG_LOW_PDF,
                          _SILK_LAG_SCALE_MIN, _SILK_LAG_DELTA_PDF, _SILK_CONTOUR_PDF, _SILK_PERIODICITY_PDF,
                          _SILK_LTP_FILTER_PDF, _SILK_LTP_SCALE_PDF, _SILK_SEED_PDF, _SILK_SHELL_BLOCKS,
                          _SILK_RATE_LEVEL_PDF, _SILK_PULSE_COUNT_PDF, _SILK_SPLIT_PDF_16, _SILK_SPLIT_PDF_8,
                          _SILK_SPLIT_PDF_4, _SILK_SPLIT_PDF_2, _SILK_LSB_PDF, _SILK_SIGN_PDF)

_SILK_SPLIT_BY_SIZE = {16: _SILK_SPLIT_PDF_16, 8: _SILK_SPLIT_PDF_8, 4: _SILK_SPLIT_PDF_4, 2: _SILK_SPLIT_PDF_2}


class _silk_FrameParams:
    """Разобранные параметры одного SILK-кадра (индексы, как в битстриме)."""
    __slots__ = ('lbrr', 'channel', 'stereo_idx', 'mid_only', 'signal_type', 'qoffset_type', 'gain_idx',
                 'gain_independent', 'nlsf_i1', 'nlsf_i2', 'interp', 'lag_absolute', 'lag_parts', 'lag_delta',
                 'contour', 'periodicity', 'ltp_filters', 'ltp_scale', 'seed', 'rate_level', 'pulses',
                 'lsb_count', 'excitation')


def _silk_shell(dec, total, size, out, pos):
    """§4.2.7.8.3: рекурсивное деление блока пополам (прямой обход), PDF по размеру части и числу импульсов."""
    if total == 0:
        return
    if size == 1:
        out[pos] += total
        return
    left = dec.symbol(_SILK_SPLIT_BY_SIZE[size][total - 1])
    half = size >> 1
    _silk_shell(dec, left, half, out, pos)
    _silk_shell(dec, total - left, half, out, pos + half)


def _silk_parse_frame(dec, *, bandwidth, frame_ms, lbrr, channel, stereo, vad, side_active,
                      first_of_type, prev_coded, prev_voiced, first_interval, prev_lbrr_coded):
    """Один SILK-кадр (§4.2.7, порядок -- Table 5).
    bandwidth: 'nb' | 'mb' | 'wb'; frame_ms: 10 | 20; lbrr: LBRR-кадр; channel: 0 mid/моно, 1 side;
    vad: флаг VAD этого кадра (для обычных); side_active: для mid стерео -- кодируется ли side;
    first_of_type: первый кадр своего вида (LBRR/обычный) в этом канале в Opus-кадре;
    prev_coded / prev_voiced: предыдущий кадр того же вида в этом канале; first_interval: первый
    20-мс интервал; prev_lbrr_coded: для LBRR -- кодирован ли предыдущий LBRR-кадр канала."""
    p = _silk_FrameParams()
    p.lbrr = lbrr
    p.channel = channel
    p.stereo_idx = None
    p.mid_only = 0
    # §4.2.7.1: стерео-веса -- только в mid стерео-кадра
    if stereo and channel == 0:
        n = dec.symbol(_SILK_STEREO_PDF[0])
        i0 = dec.symbol(_SILK_STEREO_PDF[1])
        i1 = dec.symbol(_SILK_STEREO_PDF[2])
        i2 = dec.symbol(_SILK_STEREO_PDF[1])
        i3 = dec.symbol(_SILK_STEREO_PDF[2])
        p.stereo_idx = (n, i0, i1, i2, i3)
        # §4.2.7.2: mid-only -- когда side не кодируется (VAD side = 0 / LBRR side не кодирован)
        if not side_active:
            p.mid_only = dec.symbol(_SILK_MID_ONLY_PDF)
    # §4.2.7.3: тип кадра; неактивный -- только обычный кадр со снятым VAD
    active = lbrr or vad
    ftype = dec.symbol(_SILK_FRAME_TYPE_PDF[1 if active else 0])
    p.signal_type = ftype >> 1                 # 0 неактивный, 1 невокализ., 2 вокализ. (Table 10)
    p.qoffset_type = ftype & 1
    # §4.2.7.4: усиления подкадров
    nsub = 4 if frame_ms == 20 else 2
    independent = first_of_type or not prev_coded
    p.gain_independent = independent
    gains = []
    for k in range(nsub):
        if k == 0 and independent:
            msb = dec.symbol(_SILK_GAIN_MSB_PDF[p.signal_type])
            lsb = dec.symbol(_SILK_GAIN_LSB_PDF)
            gains.append(('abs', msb * 8 + lsb))
        else:
            gains.append(('delta', dec.symbol(_SILK_GAIN_DELTA_PDF)))
    p.gain_idx = gains
    # §4.2.7.5.1-2: NLSF, две стадии
    band_key = 'wb' if bandwidth == 'wb' else 'nbmb'
    p.nlsf_i1 = i1n = dec.symbol(_SILK_NLSF_S1_PDF[(band_key, 1 if p.signal_type == 2 else 0)])
    select = (_SILK_NLSF_S2_SELECT_WB if bandwidth == 'wb' else _SILK_NLSF_S2_SELECT_NBMB)[i1n]
    res = []
    for letter in select:
        v = dec.symbol(_SILK_NLSF_S2_PDF[letter]) - 4
        if v == -4:
            v -= dec.symbol(_SILK_NLSF_EXT_PDF)
        elif v == 4:
            v += dec.symbol(_SILK_NLSF_EXT_PDF)
        res.append(v)
    p.nlsf_i2 = res
    # §4.2.7.5.5: вес интерполяции -- только в 20-мс кадрах
    p.interp = dec.symbol(_SILK_NLSF_INTERP_PDF) if frame_ms == 20 else None
    p.lag_absolute = p.lag_parts = p.lag_delta = p.contour = p.periodicity = p.ltp_filters = None
    p.ltp_scale = None
    if p.signal_type == 2:
        # §4.2.7.6.1: основной лаг -- абсолютно или относительно предыдущего кадра
        absolute = first_of_type or not prev_coded or not prev_voiced
        delta = None
        if not absolute:
            delta = dec.symbol(_SILK_LAG_DELTA_PDF)
            if delta == 0:
                absolute = True
        if absolute:
            hi = dec.symbol(_SILK_LAG_HIGH_PDF)
            lo = dec.symbol(_SILK_LAG_LOW_PDF[bandwidth])
            p.lag_parts = (hi, lo)
        p.lag_absolute = absolute
        p.lag_delta = delta
        # контур по подкадрам (Table 32)
        ckey = ('nb' if bandwidth == 'nb' else 'mbwb', frame_ms)
        p.contour = dec.symbol(_SILK_CONTOUR_PDF[ckey])
        # §4.2.7.6.2: индекс периодичности и фильтры по подкадрам
        p.periodicity = per = dec.symbol(_SILK_PERIODICITY_PDF)
        p.ltp_filters = [dec.symbol(_SILK_LTP_FILTER_PDF[per]) for _ in range(nsub)]
        # §4.2.7.6.3: масштаб LTP
        if first_interval or (lbrr and not prev_lbrr_coded):
            p.ltp_scale = dec.symbol(_SILK_LTP_SCALE_PDF)
    # §4.2.7.7: сид LCG
    p.seed = dec.symbol(_SILK_SEED_PDF)
    # §4.2.7.8: возбуждение
    nblocks = _SILK_SHELL_BLOCKS[(bandwidth, frame_ms)]
    p.rate_level = rl = dec.symbol(_SILK_RATE_LEVEL_PDF[1 if p.signal_type == 2 else 0])
    counts = []
    nlsb = []
    for _ in range(nblocks):                   # §4.2.7.8.2: число импульсов + дополнительные младшие биты
        level = rl
        extra = 0
        while True:
            c = dec.symbol(_SILK_PULSE_COUNT_PDF[level])
            if c < 17:
                break
            extra += 1
            level = 10 if extra >= 10 else 9
        counts.append(c)
        nlsb.append(extra)
    p.pulses = counts
    p.lsb_count = nlsb
    exc = [0] * (16 * nblocks)
    for b in range(nblocks):                   # §4.2.7.8.3: положения импульсов
        _silk_shell(dec, counts[b], 16, exc, 16 * b)
    for b in range(nblocks):                   # §4.2.7.8.4: младшие биты, от старших к младшим
        if nlsb[b]:
            for j in range(16 * b, 16 * b + 16):
                m = exc[j]
                for _ in range(nlsb[b]):
                    m = 2 * m + dec.symbol(_SILK_LSB_PDF)
                exc[j] = m
    for b in range(nblocks):                   # §4.2.7.8.5: знаки ненулевых коэффициентов
        pdf = _SILK_SIGN_PDF[(p.signal_type * 2 + p.qoffset_type) * 7 + min(counts[b], 6)]
        for j in range(16 * b, 16 * b + 16):
            if exc[j] and dec.symbol(pdf) == 0:
                exc[j] = -exc[j]
    p.excitation = exc
    return p


def _silk_parse_layer(dec, bandwidth, opus_frame_ms, stereo):
    """SILK-слой Opus-кадра (§4.2.2-§4.2.6): заголовок, флаги LBRR, LBRR-кадры, обычные кадры.
    Возвращает словарь: vad, lbrr_flags, lbrr_frames, frames (списки по интервалам и каналам)."""
    if opus_frame_ms == 10:
        nframes, silk_ms = 1, 10
    else:
        nframes, silk_ms = opus_frame_ms // 20, 20
    nch = 2 if stereo else 1
    vad = []
    lbrr_any = []
    for c in range(nch):                        # §4.2.3: VAD по кадрам, затем флаг LBRR -- для каждого канала
        vad.append([dec.flag(1) for _ in range(nframes)])
        lbrr_any.append(dec.flag(1))
    lbrr_flags = []
    for c in range(nch):                        # §4.2.4: флаги LBRR по кадрам (только для > 20 мс)
        if not lbrr_any[c]:
            lbrr_flags.append([0] * nframes)
        elif nframes == 1:
            lbrr_flags.append([1])
        else:
            v = dec.symbol(_SILK_LBRR_FLAGS_PDF[nframes])
            lbrr_flags.append([(v >> i) & 1 for i in range(nframes)])
    lbrr_frames = [[None] * nch for _ in range(nframes)]
    for i in range(nframes):                    # §4.2.5: LBRR-кадры, mid и side по интервалам
        for c in range(nch):
            if not lbrr_flags[c][i]:
                continue
            if c == 1 and lbrr_frames[i][0] is not None and lbrr_frames[i][0].mid_only:
                continue
            prev = lbrr_frames[i - 1][c] if i > 0 else None
            lbrr_frames[i][c] = _silk_parse_frame(
                dec, bandwidth=bandwidth, frame_ms=silk_ms, lbrr=True, channel=c, stereo=stereo, vad=1,
                side_active=bool(nch == 2 and lbrr_flags[1][i]), first_of_type=(i == 0),
                prev_coded=(i > 0 and lbrr_flags[c][i - 1] == 1), prev_voiced=(prev is not None and prev.signal_type == 2),
                first_interval=(i == 0), prev_lbrr_coded=(i > 0 and lbrr_flags[c][i - 1] == 1))
    frames = [[None] * nch for _ in range(nframes)]
    for i in range(nframes):                    # §4.2.6: обычные кадры
        for c in range(nch):
            if c == 1 and frames[i][0].mid_only:
                continue                        # §4.2.7.2: side не кодирован
            prev = frames[i - 1][c] if i > 0 else None
            frames[i][c] = _silk_parse_frame(
                dec, bandwidth=bandwidth, frame_ms=silk_ms, lbrr=False, channel=c, stereo=stereo, vad=vad[c][i],
                side_active=bool(nch == 2 and vad[1][i]), first_of_type=(i == 0),
                prev_coded=(prev is not None), prev_voiced=(prev is not None and prev.signal_type == 2),
                first_interval=(i == 0), prev_lbrr_coded=False)
    return {'vad': vad, 'lbrr_flags': lbrr_flags, 'lbrr_frames': lbrr_frames, 'frames': frames,
            'nframes': nframes, 'silk_ms': silk_ms}
