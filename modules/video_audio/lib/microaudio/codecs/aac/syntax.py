# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""AAC: синтаксис raw_data_block -- ics_info, section_data, масштабные множители, pulse, TNS, элементы."""
from .huffman import (_aac_decode_scalefactor, _aac_decode_spectral_run)
from .tables import (_aac_SWB_OFFSET_LONG, _aac_SWB_OFFSET_SHORT)
from ...core.common import (MalformedError, UnsupportedError, beast)
from ...dsp.tools import (spectrum)


_aac_ONLY_LONG = 0

_aac_LONG_START = 1

_aac_EIGHT_SHORT = 2

_aac_LONG_STOP = 3

_aac_ID_SCE = 0

_aac_ID_CPE = 1

_aac_ID_CCE = 2

_aac_ID_LFE = 3

_aac_ID_DSE = 4

_aac_ID_PCE = 5

_aac_ID_FIL = 6

_aac_ID_END = 7


class _aac_IcsInfo:
    """Разобранный ics_info одного individual_channel_stream."""
    __slots__ = ('window_sequence', 'window_shape', 'max_sfb', 'num_window_groups', 'window_group_length', 'num_windows', 'scale_factor_grouping', 'swb_offset', 'num_swb')

    def is_short(self):
        return self.window_sequence == _aac_EIGHT_SHORT


def _aac_parse_ics_info(br, config, state=None):
    """ics_info(): окно, форма, max_sfb, группировка. -> IcsInfo. Само-вооружён."""
    h = beast(state)
    h.stress(1, 'aac.ics_info')
    ics = _aac_IcsInfo()
    br.read_bit()
    ws = br.read(2)
    ics.window_sequence = ws
    ics.window_shape = br.read_bit()
    if ws == _aac_EIGHT_SHORT:
        ics.max_sfb = br.read(4)
        ics.scale_factor_grouping = br.read(7)
        ics.num_windows = 8
        ngroups = 1
        wgl = [1]
        sfg = ics.scale_factor_grouping
        for i in range(7):
            if sfg & 1 << 6 - i:
                wgl[-1] += 1
            else:
                ngroups += 1
                wgl.append(1)
        ics.num_window_groups = ngroups
        ics.window_group_length = wgl
        offs = _aac_SWB_OFFSET_SHORT[config.sample_rate_index]
    else:
        ics.max_sfb = br.read(6)
        if br.read_bit():
            raise UnsupportedError('AAC-LC: prediction not supported')
        ics.scale_factor_grouping = 0
        ics.num_windows = 1
        ics.num_window_groups = 1
        ics.window_group_length = [1]
        offs = _aac_SWB_OFFSET_LONG[config.sample_rate_index]
    ics.swb_offset = offs
    ics.num_swb = len(offs) - 1
    if ics.max_sfb > ics.num_swb:
        raise MalformedError('AAC: max_sfb %d > num_swb %d' % (ics.max_sfb, ics.num_swb))
    return ics


def _aac_parse_section_data(br, ics, state=None):
    """section_data(): назначение кодбука на каждую sfb в каждой группе.
    -> list[group] из list[cb на sfb]. Само-вооружён + grind на циклах."""
    h = beast(state)
    h.stress(1, 'aac.section_data')
    sect_bits = 3 if ics.is_short() else 5
    esc_val = (1 << sect_bits) - 1
    max_sfb = ics.max_sfb
    result = []
    for _g in range(ics.num_window_groups):
        cb_per_sfb = [0] * max_sfb
        k = 0
        while k < max_sfb:
            sect_cb = br.read(4)
            length = 0
            incr = br.read(sect_bits)
            while incr == esc_val:
                length += incr
                if length > max_sfb:
                    raise MalformedError('AAC: section length escape overrun')
                incr = br.read(sect_bits)
            length += incr
            if length == 0 or k + length > max_sfb:
                raise MalformedError('AAC: section length %d overruns max_sfb at k=%d' % (length, k))
            for s in range(k, k + length):
                cb_per_sfb[s] = sect_cb
            k += length
        result.append(cb_per_sfb)
    return result


_aac_EXT_SBR_DATA = 13

_aac_EXT_SBR_DATA_CRC = 14


class _aac_RawDataBlock(list):
    """Элементы кадра + флаги НАЙДЕННЫХ, но не прочитанных слоёв.

    Ведёт себя как список (len/индекс/итерация) -- обратно совместим.
    Принцип «не молчать»: если в кадре есть слой, который мы не разбираем (сейчас --
    SBR), вызывающий обязан узнать об этом, а не получить тихий обрезок спектра."""
    __slots__ = ('has_sbr', 'sbr_crc', 'ext_types', 'sbr_payload')

    def __init__(self, *a):
        list.__init__(self, *a)
        self.has_sbr = False
        self.sbr_crc = False
        self.ext_types = set()
        self.sbr_payload = None


def _aac_parse_fill_element(br, block=None, state=None):
    """FIL: cnt(4)[+8-1], затем cnt байт extension_payload.

    Полезная нагрузка не разбирается, но первый ниббл (extension_type) читается --
    так мы узнаём, что в кадре лежит SBR, а не молча его глотаем.
    -> extension_type (или -1, если payload пуст)."""
    h = beast(state)
    h.stress(1, 'aac.fil')
    cnt = br.read(4)
    if cnt == 15:
        cnt += br.read(8) - 1
    if cnt <= 0:
        return -1
    h.stress(cnt + 1, 'aac.fil')
    bits = cnt * 8
    ext_type = br.read(4)
    bits -= 4
    if block is not None:
        block.ext_types.add(ext_type)
        if ext_type == _aac_EXT_SBR_DATA:
            block.has_sbr = True
        elif ext_type == _aac_EXT_SBR_DATA_CRC:
            block.has_sbr = True
            block.sbr_crc = True
    # биты payload захватываются: нужны для синтеза HE-AAC
    payload = [br.read_bit() for _ in range(bits)]
    if block is not None and ext_type in (_aac_EXT_SBR_DATA, _aac_EXT_SBR_DATA_CRC):
        block.sbr_payload = payload
    return ext_type


def _aac_skip_dse(br, state=None):
    """DSE: instance_tag(4), align_flag(1), cnt(8)[+8], [align], cnt байт -- пропуск."""
    h = beast(state)
    br.read(4)
    align = br.read_bit()
    cnt = br.read(8)
    if cnt == 255:
        cnt += br.read(8)
    if align:
        br.byte_align()
    h.stress(cnt + 1, 'aac.dse')
    for _ in range(cnt):
        br.read(8)
    return cnt

_aac_ZERO_HCB = 0

_aac_NOISE_HCB = 13

_aac_INTENSITY_HCB2 = 14

_aac_INTENSITY_HCB = 15

_aac__SF_OFFSET = 60

_aac__NOISE_OFFSET = 90

_aac__NOISE_PCM_BITS = 9

_aac__SF_MIN = 0

_aac__SF_MAX = 255


def _aac_parse_scale_factors(br, ics, section_cb, global_gain, state=None):
    """scale_factor_data(): дифференциальный Хаффман-декод скейлфакторов.

    Три аккумулятора (ISO/IEC 14496-3 §4.6.2.3): обычный sf (старт global_gain), intensity-позиция
    (старт 0), шумовая энергия PNS (старт global_gain-90; ПЕРВАЯ шумовая полоса кодируется
    9-битным PCM минус 256, последующие -- дифф-Хаффманом).
    -> list[group][sfb]. Само-вооружён, grind на циклах."""
    h = beast(state)
    h.stress(1, 'aac.scalefactors')
    sf = global_gain
    is_pos = 0
    noise_nrg = global_gain - _aac__NOISE_OFFSET
    noise_pcm_flag = True
    out = []
    for g in range(ics.num_window_groups):
        row = [0] * ics.max_sfb
        for sfb in range(ics.max_sfb):
            cb = section_cb[g][sfb]
            if cb == _aac_ZERO_HCB:
                continue
            if cb == _aac_INTENSITY_HCB or cb == _aac_INTENSITY_HCB2:
                is_pos += _aac_decode_scalefactor(br) - _aac__SF_OFFSET
                row[sfb] = is_pos
                continue
            if cb == _aac_NOISE_HCB:
                if noise_pcm_flag:
                    noise_pcm_flag = False
                    noise_nrg += br.read(_aac__NOISE_PCM_BITS) - 256
                else:
                    noise_nrg += _aac_decode_scalefactor(br) - _aac__SF_OFFSET
                row[sfb] = noise_nrg
                continue
            if cb > 11:
                raise MalformedError('AAC: unknown codebook %d' % cb)
            sf += _aac_decode_scalefactor(br) - _aac__SF_OFFSET
            if sf < _aac__SF_MIN or sf > _aac__SF_MAX:
                raise MalformedError('AAC: scalefactor %d out of range' % sf)
            row[sfb] = sf
        out.append(row)
    return out


def _aac_parse_pulse_data(br, state=None):
    """pulse_data(): number_pulse(2), pulse_start_sfb(6), затем пары offset(5)/amp(4)."""
    h = beast(state)
    h.stress(1, 'aac.pulse')
    n = br.read(2) + 1
    start_sfb = br.read(6)
    offs = []
    amps = []
    for _ in range(n):
        offs.append(br.read(5))
        amps.append(br.read(4))
    return {'n': n, 'start_sfb': start_sfb, 'offsets': offs, 'amps': amps}

_aac__TNS_MAX_ORDER_LONG = 12

_aac__TNS_MAX_ORDER_SHORT = 7


def _aac_parse_tns_data(br, ics, state=None):
    """tns_data(): фильтры на окно (структура; применение -- tns.py)."""
    h = beast(state)
    h.stress(1, 'aac.tns.parse')
    short = ics.is_short()
    n_filt_bits = 1 if short else 2
    length_bits = 4 if short else 6
    order_bits = 3 if short else 5
    max_order = _aac__TNS_MAX_ORDER_SHORT if short else _aac__TNS_MAX_ORDER_LONG
    windows = []
    for _w in range(ics.num_windows):
        n_filt = br.read(n_filt_bits)
        coef_res = br.read_bit() if n_filt else 0
        filts = []
        for _f in range(n_filt):
            length = br.read(length_bits)
            order = br.read(order_bits)
            if order > max_order:
                raise MalformedError('AAC: TNS order %d > max %d' % (order, max_order))
            direction = 0
            coef_compress = 0
            coefs = []
            if order:
                direction = br.read_bit()
                coef_compress = br.read_bit()
                coef_len = coef_res + 3 - coef_compress
                for _i in range(order):
                    coefs.append(br.read(coef_len))
            filts.append({'length': length, 'order': order, 'direction': direction, 'coefs': coefs, 'coef_res': coef_res, 'coef_compress': coef_compress})
        windows.append(filts)
    return windows


class _aac_IcsData:
    """Разобранный канальный поток: спектр (по группам) + метаданные."""
    __slots__ = ('ics', 'global_gain', 'section_cb', 'scalefactors', 'spectrum', 'tns', 'pulse')


def _aac__spectral_width(ics, g, sfb):
    off = ics.swb_offset
    return (off[sfb + 1] - off[sfb]) * ics.window_group_length[g]


def _aac_parse_ics(br, config, common_ics=None, state=None):
    """individual_channel_stream(): global_gain, [ics_info], section_data,
    scale_factor_data, [pulse], [tns], [gain_control], spectral_data.

    common_ics: для CPE второй канал делит ics_info с первым (common_window).
    Само-вооружён. Возвращает IcsData со спектром по группам."""
    h = beast(state)
    h.stress(1, 'aac.ics')
    d = _aac_IcsData()
    d.global_gain = br.read(8)
    d.ics = common_ics if common_ics is not None else _aac_parse_ics_info(br, config, state)
    ics = d.ics
    d.section_cb = _aac_parse_section_data(br, ics, state)
    d.scalefactors = _aac_parse_scale_factors(br, ics, d.section_cb, d.global_gain, state)
    d.pulse = None
    if br.read_bit():
        if ics.is_short():
            raise MalformedError('AAC: pulse_data in short block')
        d.pulse = _aac_parse_pulse_data(br, state)
    d.tns = None
    if br.read_bit():
        d.tns = _aac_parse_tns_data(br, ics, state)
    if br.read_bit():
        raise UnsupportedError('AAC-LC: gain control not supported')
    spectrum = []
    for g in range(ics.num_window_groups):
        coeffs = []
        for sfb in range(ics.max_sfb):
            cb = d.section_cb[g][sfb]
            w = _aac__spectral_width(ics, g, sfb)
            if cb == _aac_ZERO_HCB or cb == _aac_INTENSITY_HCB or cb == _aac_INTENSITY_HCB2 or (cb == _aac_NOISE_HCB):
                coeffs.extend([0] * w)
            else:
                coeffs.extend(_aac_decode_spectral_run(br, cb, w, state))
        spectrum.append(coeffs)
    d.spectrum = spectrum
    return d


class _aac_ChannelPair:
    """Результат разбора элемента: 1 (SCE/LFE) или 2 (CPE) канальных потока."""
    __slots__ = ('elem_id', 'channels', 'common_window', 'ms_mask', 'ms_used')


def _aac_parse_sce(br, config, state=None):
    """single_channel_element: instance_tag(4) + один ics."""
    h = beast(state)
    h.stress(1, 'aac.sce')
    br.read(4)
    cp = _aac_ChannelPair()
    cp.elem_id = _aac_ID_SCE
    cp.channels = [_aac_parse_ics(br, config, None, state)]
    cp.common_window = False
    cp.ms_mask = 0
    cp.ms_used = None
    return cp


def _aac_parse_cpe(br, config, state=None):
    """channel_pair_element: tag(4), common_window(1), [ics_info + ms_mask], 2 ics."""
    h = beast(state)
    h.stress(1, 'aac.cpe')
    br.read(4)
    cp = _aac_ChannelPair()
    cp.elem_id = _aac_ID_CPE
    common = br.read_bit()
    cp.common_window = bool(common)
    cp.ms_mask = 0
    cp.ms_used = None
    shared = None
    if common:
        shared = _aac_parse_ics_info(br, config, state)
        cp.ms_mask = br.read(2)
        if cp.ms_mask == 3:
            raise MalformedError('AAC: ms_mask_present == 3 (reserved)')
        if cp.ms_mask == 1:
            used = []
            for g in range(shared.num_window_groups):
                used.append([br.read_bit() for _ in range(shared.max_sfb)])
            cp.ms_used = used
    ch0 = _aac_parse_ics(br, config, shared, state)
    ch1 = _aac_parse_ics(br, config, shared, state)
    cp.channels = [ch0, ch1]
    return cp


def _aac_parse_raw_data_block(br, config, state=None):
    """raw_data_block(): цикл элементов до ID_END. -> RawDataBlock (список элементов
    + флаги найденных, но не прочитанных слоёв: has_sbr/sbr_crc/ext_types).
    Само-вооружён + grind на цикле элементов."""
    h = beast(state)
    h.stress(1, 'aac.raw_data_block')
    elems = _aac_RawDataBlock()
    while True:
        if br.remaining() < 3:
            raise MalformedError('AAC: raw_data_block truncated (no END)')
        eid = br.read(3)
        if eid == _aac_ID_END:
            break
        if eid == _aac_ID_SCE:
            elems.append(_aac_parse_sce(br, config, state))
        elif eid == _aac_ID_CPE:
            elems.append(_aac_parse_cpe(br, config, state))
        elif eid == _aac_ID_LFE:
            elems.append(_aac_parse_sce(br, config, state))
        elif eid == _aac_ID_FIL:
            _aac_parse_fill_element(br, elems, state)
        elif eid == _aac_ID_DSE:
            _aac_skip_dse(br, state)
        elif eid == _aac_ID_PCE:
            raise UnsupportedError('AAC: program_config_element not supported')
        elif eid == _aac_ID_CCE:
            raise UnsupportedError('AAC: coupling channel not supported')
        else:
            raise MalformedError('AAC: unknown syntactic element %d' % eid)
    br.byte_align()
    return elems
