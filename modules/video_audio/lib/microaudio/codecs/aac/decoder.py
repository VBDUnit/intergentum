# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""AAC: AudioSpecificConfig, заголовки ADTS, probe, покадровый декодер LC-ядра (AacDecoder)."""
from .dequant import (_aac_Lcg, _aac_dequantize)
from .imdct import (_aac_AacFilterbank)
from .stereo import (_aac_apply_intensity, _aac_apply_ms)
from .syntax import (_aac_ID_CPE, _aac_LONG_START, _aac_LONG_STOP, _aac_ONLY_LONG, _aac_parse_raw_data_block)
from .tns import (_aac_apply_tns)
from ...core.common import (AudioInfo, DEFAULT, MalformedError, Sound, Track, UnsupportedError, beast)
from ...core.pcm import (_aac__pack_s16)


_aac__AAC_RATES = (96000, 88200, 64000, 48000, 44100, 32000, 24000, 22050, 16000, 12000, 11025, 8000, 7350)

_aac__CHANNEL_CHANNELS = {1: 1, 2: 2, 3: 3, 4: 4, 5: 5, 6: 6, 7: 8}

_aac__AOT_LC = 2


class _aac__BitReader:
    """MSB-first битридер над bytes. Чтение за конец -> 0 (вызывающий проверяет
    границы там, где это «обрезанный файл»)."""
    __slots__ = ('data', 'bitpos', 'nbits')

    def __init__(self, data):
        self.data = data
        self.bitpos = 0
        self.nbits = len(data) * 8

    def read(self, n):
        if n <= 0:
            return 0
        if self.bitpos + n > self.nbits:
            raise MalformedError('AAC: bitstream read past end (truncated)')
        v = 0
        bp = self.bitpos
        data = self.data
        for _ in range(n):
            v = v << 1 | data[bp >> 3] >> 7 - (bp & 7) & 1
            bp += 1
        self.bitpos = bp
        return v

    def read_bit(self):
        return self.read(1)

    def byte_align(self):
        rem = self.bitpos & 7
        if rem:
            self.bitpos += 8 - rem

    def tell(self):
        return self.bitpos

    def seek(self, p):
        self.bitpos = p

    def remaining(self):
        return self.nbits - self.bitpos


def _aac__rate_index(rate):
    """samplingFrequencyIndex по частоте: точный для стандартных, ближайший для explicit."""
    for i, r in enumerate(_aac__AAC_RATES):
        if r == rate:
            return i
    best = 0
    bestd = abs(_aac__AAC_RATES[0] - rate)
    for i, r in enumerate(_aac__AAC_RATES):
        d = abs(r - rate)
        if d < bestd:
            bestd = d
            best = i
    return best


class _aac_AacConfig:
    """Разобранный AudioSpecificConfig. core_* -- параметры LC-ядра (для HE = половина
    заявленного). channels -- 1/2 в минимальном скоупе."""
    __slots__ = ('audio_object_type', 'sample_rate', 'channels', 'channel_config', 'sbr_present', 'core_rate', 'frame_length_1024', 'sample_rate_index', 'ps_present', 'ext_sample_rate')

    def __init__(self, aot, sample_rate, channels, channel_config, sbr_present, frame_length_1024, ps_present=False, ext_sample_rate=0):
        self.audio_object_type = aot
        self.sample_rate = sample_rate
        self.channels = channels
        self.channel_config = channel_config
        self.sbr_present = sbr_present
        self.core_rate = sample_rate
        self.frame_length_1024 = frame_length_1024
        self.sample_rate_index = _aac__rate_index(sample_rate)
        self.ps_present = ps_present
        self.ext_sample_rate = ext_sample_rate


def _aac__read_sample_rate(br):
    """samplingFrequencyIndex(4) [+24 explicit] -> Гц."""
    sfi = br.read(4)
    if sfi == 15:
        return br.read(24)
    if sfi >= len(_aac__AAC_RATES):
        raise MalformedError('AAC: reserved samplingFrequencyIndex %d' % sfi)
    return _aac__AAC_RATES[sfi]


def _aac_parse_asc(data, state=None, limits=DEFAULT):
    """AudioSpecificConfig (сырые байты из esds / CodecPrivate) -> AacConfig (ISO 14496-3 §1.6.2).

    Ядро -- только LC. SBR/PS: явная иерархическая сигнализация (AOT 5 = SBR, AOT 29 = SBR+PS:
    за частотой ядра идут extensionSamplingFrequency и AOT ядра) и обратно-совместимая
    (хвост после GASpecificConfig: syncExtensionType 0x2b7 -> AOT 5 + sbrPresentFlag,
    затем 0x548 -> psPresentFlag). sample_rate/core_rate -- частота ЯДРА; ext_sample_rate --
    частота выхода SBR (0 = не объявлена)."""
    h = beast(state, limits)
    h.touch('aac.asc')
    if len(data) < 2:
        raise MalformedError('AAC: AudioSpecificConfig too short')
    h.fear_value(len(data), 64, 1, 'aac.asc.size')   # честный ASC -- единицы байт
    br = _aac__BitReader(data)
    aot = br.read(5)
    if aot == 31:
        aot = 32 + br.read(6)
    sample_rate = _aac__read_sample_rate(br)
    channel_config = br.read(4)
    sbr_present = False
    ps_present = False
    ext_rate = 0
    core_aot = aot
    if aot in (5, 29):
        sbr_present = True
        ps_present = aot == 29
        ext_rate = _aac__read_sample_rate(br)
        core_aot = br.read(5)
        if core_aot == 31:
            core_aot = 32 + br.read(6)
    if core_aot != _aac__AOT_LC:
        raise UnsupportedError('AAC: only LC core (audioObjectType 2) supported, got %d' % core_aot)
    frame_length_flag = br.read_bit()
    depends_on_core = br.read_bit()
    if depends_on_core:
        br.read(14)
    br.read_bit()   # extensionFlag (для LC = 0)
    if channel_config == 0:
        raise UnsupportedError('AAC: channelConfiguration 0 (program_config_element) not supported')
    if channel_config not in _aac__CHANNEL_CHANNELS:
        raise UnsupportedError('AAC: channelConfiguration %d not supported (need 1..7)' % channel_config)
    channels = _aac__CHANNEL_CHANNELS[channel_config]
    if channels > 2:
        raise UnsupportedError('AAC: multichannel (%d ch) out of scope, mono/stereo only' % channels)
    # обратно-совместимая сигнализация в хвосте (только если явной не было)
    if not sbr_present:
        try:
            if br.remaining() >= 16 and br.read(11) == 0x2B7:
                ext_aot = br.read(5)
                if ext_aot == 5 and br.read_bit():
                    sbr_present = True
                    ext_rate = _aac__read_sample_rate(br)
                    if br.remaining() >= 12 and br.read(11) == 0x548 and br.read_bit():
                        ps_present = True
        except MalformedError:
            pass   # обрезанный хвост -- сигнализации нет, неявный SBR ловится по потоку
    return _aac_AacConfig(core_aot, sample_rate, channels, channel_config, sbr_present,
                          frame_length_1024=frame_length_flag == 0, ps_present=ps_present,
                          ext_sample_rate=ext_rate)

_aac__ADTS_HEADER = 7

_aac__ADTS_HEADER_CRC = 9


def _aac__parse_adts_header(data, pos=0):
    """Разбор одного ADTS-заголовка. -> dict полей или MalformedError."""
    if pos + _aac__ADTS_HEADER > len(data):
        raise MalformedError('AAC: ADTS header truncated')
    b = data
    if b[pos] != 255 or b[pos + 1] & 240 != 240:
        raise MalformedError('AAC: ADTS syncword missing')
    if b[pos + 1] & 6 != 0:
        raise MalformedError('AAC: ADTS layer must be 0')
    protection_absent = b[pos + 1] & 1
    profile = b[pos + 2] >> 6 & 3
    sfi = b[pos + 2] >> 2 & 15
    channel_config = (b[pos + 2] & 1) << 2 | b[pos + 3] >> 6 & 3
    frame_length = (b[pos + 3] & 3) << 11 | b[pos + 4] << 3 | b[pos + 5] >> 5 & 7
    aot = profile + 1
    if aot != _aac__AOT_LC:
        raise UnsupportedError('AAC: ADTS profile %d (only LC) ' % profile)
    if sfi >= len(_aac__AAC_RATES):
        raise MalformedError('AAC: ADTS reserved samplingFrequencyIndex %d' % sfi)
    if frame_length < (_aac__ADTS_HEADER if protection_absent else _aac__ADTS_HEADER_CRC):
        raise MalformedError('AAC: ADTS frame_length too small')
    header_len = _aac__ADTS_HEADER if protection_absent else _aac__ADTS_HEADER_CRC
    return {'sample_rate': _aac__AAC_RATES[sfi], 'channel_config': channel_config, 'channels': _aac__CHANNEL_CHANNELS.get(channel_config, channel_config), 'frame_length': frame_length, 'header_len': header_len, 'aot': aot}


def _aac_adts_to_config(hdr):
    """ADTS-заголовок -> AacConfig (для единого пути декода)."""
    ch = hdr['channels']
    if ch > 2:
        raise UnsupportedError('AAC: multichannel out of scope')
    return _aac_AacConfig(hdr['aot'], hdr['sample_rate'], ch, hdr['channel_config'], sbr_present=False, frame_length_1024=True)


def _aac_sniff(data):
    """ADTS .aac по syncword + layer==0 (MP3-кадр имеет layer!=0). Сырой AU из MP4
    sniff'ом не ловится -- он приходит с ASC отдельно через AacDecoder."""
    if not isinstance(data, (bytes, bytearray, memoryview)):
        return None
    if len(data) < _aac__ADTS_HEADER:
        return None
    if data[0] == 255 and data[1] & 240 == 240 and (data[1] & 6 == 0):
        try:
            _aac__parse_adts_header(data, 0)
            return 'aac'
        except (MalformedError, UnsupportedError):
            return None
    return None


def _aac__scan_adts_frames(data, h):
    """Скан числа ADTS-кадров (для оценки длительности в probe). Мутный цикл -> grind."""
    pos = 0
    n = len(data)
    frames = 0
    while pos + _aac__ADTS_HEADER <= n:
        if data[pos] != 255 or data[pos + 1] & 240 != 240:
            break
        flen = (data[pos + 3] & 3) << 11 | data[pos + 4] << 3 | data[pos + 5] >> 5 & 7
        if flen < _aac__ADTS_HEADER:
            break
        frames += 1
        pos += flen
        h.grind('aac.scan')
    return frames


def _aac__peek_first_frame_sbr(data, cfg, state=None):
    """Разобрать ПЕРВЫЙ кадр и сказать, есть ли в нём непрочитанный SBR-слой.
    Дёшево (один кадр). Ошибки разбора глотаем -- это не задача детектора."""
    try:
        fh = _aac__parse_adts_header(data, 0)
        au = data[fh['header_len']:fh['frame_length']]
        rdb = _aac_parse_raw_data_block(_aac__BitReader(au), cfg, state)
        return bool(getattr(rdb, 'has_sbr', False))
    except (MalformedError, UnsupportedError):
        return False                  # первый кадр не разобрался -- SBR в нём не виден


def _aac_probe(data, limits=DEFAULT, state=None):
    """Дешёвые метаданные ADTS без полного декода.

    subtype честно сообщает про слои: "aac-lc" или "aac-he-core" (есть SBR-payload,
    который мы пока не синтезируем -- частота ниже приведена для ЯДРА)."""
    h = beast(state, limits)
    h.touch('aac.probe')
    hdr = _aac__parse_adts_header(data, 0)
    frames = _aac__scan_adts_frames(data, h)
    samples_per_ch = frames * 1024
    ch = hdr['channels']
    rate = hdr['sample_rate']
    bps = 2
    duration_ms = samples_per_ch / rate * 1000.0 if rate else 0.0
    sbr = _aac__peek_first_frame_sbr(data, _aac_adts_to_config(hdr), h)
    return AudioInfo(format='aac', track_count=ch, sample_rate=rate, sample_format='s16', duration_ms=duration_ms, declared_samples=samples_per_ch, native_output_bytes=samples_per_ch * ch * bps, subtype='aac-he-core' if sbr else 'aac-lc')

_aac__FRAME_SAMPLES = 1024


def _aac__roles(channels):
    if channels == 1:
        return ['mono']
    if channels == 2:
        return ['left', 'right']
    return ['ch%d' % i for i in range(channels)]


class _aac_AacDecoder:
    """Стейтфул декодер AAC-LC: шов с контейнерной либой (MP4/MOV).

    Банк фильтров хранит перекрытие между access unit'ами, поэтому AU обязаны
    подаваться ПО ПОРЯДКУ. Обрезка priming/edit-list -- задача контейнера; здесь
    отдаётся сырой PCM как есть.

    HE-AAC: декодируется только LC-ядро. `sample_rate` == `core_rate` == половина
    заявленной. Признак SBR берётся из ASC (явная сигнализация, AOT=5) И из потока
    (неявная: FIL/extension_type=13) -- см. `sbr_present`/`sbr_payload_seen`.
    Принцип «не молчать»: контейнер обязан прочитать флаг и решить, что делать
    с непрочитанным ВЧ-слоем (карантин/эскалация), а не считать ядро полным сигналом."""
    __slots__ = ('config', 'sample_rate', 'channels', 'sbr_present', 'core_rate', 'sbr_payload_seen', '_fb', '_rng', '_limits')

    def __init__(self, asc_bytes, limits=DEFAULT, state=None):
        cfg = _aac_parse_asc(asc_bytes, state, limits)
        if not cfg.frame_length_1024:
            raise UnsupportedError('AAC: 960-sample frames not supported')
        self.config = cfg
        self.sample_rate = cfg.sample_rate
        self.channels = cfg.channels
        self.sbr_present = cfg.sbr_present
        self.sbr_payload_seen = False
        self.core_rate = cfg.core_rate
        self._limits = limits
        self._fb = [_aac_AacFilterbank() for _ in range(cfg.channels)]
        self._rng = _aac_Lcg()

    def _au_channels(self, au_bytes, state):
        """AU -> список (IcsData, окна) в порядке каналов. Все инструменты применены."""
        br = _aac__BitReader(au_bytes)
        elems = _aac_parse_raw_data_block(br, self.config, state)
        return self._elems_channels(elems, state)

    def _elems_channels(self, elems, state):
        """Уже разобранный raw_data_block -> (IcsData, окна) по каналам (без повторного разбора)."""
        if getattr(elems, 'has_sbr', False):
            self.sbr_payload_seen = True
            self.sbr_present = True
        out = []
        for e in elems:
            if e.elem_id == _aac_ID_CPE:
                c0, c1 = e.channels
                w0 = _aac_dequantize(c0.ics, c0.section_cb, c0.scalefactors, c0.spectrum, c0.pulse, self._rng, state)
                w1 = _aac_dequantize(c1.ics, c1.section_cb, c1.scalefactors, c1.spectrum, c1.pulse, self._rng, state)
                _aac_apply_ms(w0, w1, c0.ics, e.ms_mask, e.ms_used, c0.section_cb, c1.section_cb, state)
                _aac_apply_intensity(w0, w1, c1.ics, c1.section_cb, c1.scalefactors, e.ms_mask, e.ms_used, state)
                pairs = ((c0, w0), (c1, w1))
            else:
                c0 = e.channels[0]
                w0 = _aac_dequantize(c0.ics, c0.section_cb, c0.scalefactors, c0.spectrum, c0.pulse, self._rng, state)
                pairs = ((c0, w0),)
            for ch, wins in pairs:
                if ch.tns:
                    _aac_apply_tns(wins, ch.ics, ch.tns, state)
                out.append((ch, wins))
        return out

    def _synthesize(self, chans, state):
        """Спектральные окна -> PCM (единицы int16) по каналам."""
        if len(chans) != self.channels:
            raise MalformedError('AAC: AU has %d channels, config says %d' % (len(chans), self.channels))
        pcm = []
        for i, (ch, wins) in enumerate(chans):
            fb = self._fb[i]
            ws = ch.ics.window_sequence
            sh = ch.ics.window_shape
            if ws == _aac_ONLY_LONG:
                pcm.append(fb.long_block(wins[0], sh, state))
            elif ws == _aac_LONG_START:
                pcm.append(fb.start_block(wins[0], sh, state))
            elif ws == _aac_LONG_STOP:
                pcm.append(fb.stop_block(wins[0], sh, state))
            else:
                pcm.append(fb.short_block(wins, sh, state))
        return pcm

    def decode_au(self, au_bytes, state=None) -> Sound:
        """Один access unit (сырой, из MP4/esds-пути) -> Sound с 1024 отсчётами/канал.

        Если в кадре найден непрочитанный слой (SBR), это отражено в Sound.extra --
        вызывающий обязан это увидеть, а не считать ядро полным сигналом."""
        h = beast(state, self._limits)
        h.stress(1, 'aac.decode_au')
        h.grind('aac.decode_au')
        chans = self._au_channels(au_bytes, h)
        pcm = self._synthesize(chans, h)
        roles = _aac__roles(self.channels)
        tracks = []
        for c in range(self.channels):
            buf = h.alloc_bytes(_aac__FRAME_SAMPLES * 2)
            _aac__pack_s16(pcm[c], buf, 0)
            tracks.append(Track(buf, self.sample_rate, 's16', roles[c]))
        extra = {'core_rate': self.core_rate}
        if self.sbr_present:
            extra['sbr_present'] = True
            extra['unread_layers'] = ('sbr',)
        return Sound(tracks=tracks, source_format='aac', extra=extra)

    def decode_au_pcm(self, au_bytes, state=None):
        """Как decode_au, но отдаёт списки float (единицы int16) без упаковки --
        для внутреннего накопления и для контейнера, которому нужна точность."""
        h = beast(state, self._limits)
        h.stress(1, 'aac.decode_au')
        h.grind('aac.decode_au')
        return self._synthesize(self._au_channels(au_bytes, h), h)


def _aac__bits_reader(bits):
    """Мини-битридер над списком бит [0/1] (для SBR/PS payload). read_bit/read/tell."""
    class _BR:
        __slots__ = ('b', 'p')
        def __init__(s):
            s.b = bits; s.p = 0
        def read_bit(s):
            if s.p >= len(s.b):
                return 0
            v = s.b[s.p]; s.p += 1; return v
        def read(s, n):
            v = 0
            for _ in range(n):
                v = (v << 1) | s.read_bit()
            return v
        def tell(s):
            return s.p
    return _BR()
