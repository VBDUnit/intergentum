# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""microvideo: звук через microaudio (пакетом или одним файлом microaudio.py —
имя одно). Нет библиотеки — сессия работает без звука, audio_status с причиной.

Устройство
----------
* AudioBeing — протокол существа microaudio поверх НАШЕГО существа: одно существо
  на сессию, их вызовы — траты нашего. Единица их серотонина = наша
  единица. Их паника — их LimitExceededError (по ней библиотека
  понимает, что нужен reset); на границе сессии — наша различимая паника.
* ExternalAudioDecoder — потоковый вход microaudio (open_stream): пакет ->
  отсчёты; reset(packet_index=n) при перемотке; разогрев preroll_packets.
* AudioCursor — непрерывная шкала отсчётов дорожки: отрезок [a, b) по номерам
  отсчётов. Границы кадров видео — от АБСОЛЮТНОГО времени точной дробью:
  [round(pts*R), round((pts+dur)*R)) — соседние кадры делят границу, сумма
  отсчётов не уплывает (без накопления ошибки).
"""
import bisect
import contextlib
from fractions import Fraction

from .host import get_host
from . import h264dec as _H
from .mv_part import register_decoder
from .mv_types import (AudioFrame, AudioFormat, UnsupportedError, MalformedError,
                      SerotoninExhaustedError, CortisolExhaustedError, DecodeError)
from .mv_video import Decoder


def audio_library():
    """microaudio — от двери хоста; None — звука нет."""
    return get_host().audio_library()


def translate_audio(e):
    """Исключение microaudio -> microvideo (граница; паника различима по гормону)."""
    name = type(e).__name__
    if name == "LimitExceededError":
        if getattr(e, "hormone", None) == "cortisol":
            return CortisolExhaustedError(str(e))
        return SerotoninExhaustedError(str(e))
    if name == "MalformedError":
        return MalformedError("audio: %s" % e)
    if name == "UnsupportedError":
        return UnsupportedError("audio: %s" % e)
    return DecodeError("audio: %s: %s" % (name, e))


# ═══ СУЩЕСТВО: протокол microaudio поверх нашего ═══════════════════════════
class AudioBeing:
    """Протокол существа microaudio (stress/touch/grind/fear_*/charge/release/
    scope/alloc_*/require_shape/absorb; поля serotonin/cortisol/grind_counter/
    op_counter) — поверх НАШЕГО существа сессии. Существо одно."""

    def __init__(self, h, ac):
        self._h = h
        self._ac = ac
        self._unit = h.limits.serotonin_scale
        self.grind_counter = 0
        self.op_counter = 0
        self.limits = ac.DEFAULT

    # поля — для снимка в асинхронном пути
    @property
    def serotonin(self):
        return self._h.serotonin // self._unit

    @property
    def cortisol(self):
        return self._h.cortisol

    @property
    def _cort_cap(self):
        return self._h.cortisol_ceiling

    def _panic(self, e, op):
        hormone = "cortisol" if isinstance(e, _H.CortisolBurnout) else "serotonin"
        raise self._ac.LimitExceededError(str(e), hormone=hormone, op=op) from e

    def _drain(self, k, op="work"):
        if k <= 0:
            return
        try:
            self._h._bleed(int(k) * self._unit, op)
        except (_H.SerotoninBurnout, _H.CortisolBurnout) as e:
            self._panic(e, op)

    def _mem_panic(self, msg, op):
        raise self._ac.LimitExceededError("cortisol cap exceeded during %s: %s" % (op, msg),
                                          hormone="cortisol", op=op)

    def stress(self, n=1, op="work"):
        if n > 0:
            self._drain((n + self._ac.SAMPLE_DIVISOR - 1) // self._ac.SAMPLE_DIVISOR, op)

    def touch(self, op="op"):
        self.op_counter += 1
        try:
            self._h.touch(op)
        except (_H.SerotoninBurnout, _H.CortisolBurnout) as e:
            self._panic(e, op)

    def grind(self, op="grind"):
        """Шаг упорства на пакет: их мягкая накрутка + НАШ шаг упорства (одно
        существо — один счётчик крупных операций)."""
        self.grind_counter += 1
        self.fear_grind(self.grind_counter, op)
        try:
            self._h._pulse(op)
        except (_H.SerotoninBurnout, _H.CortisolBurnout) as e:
            self._panic(e, op)

    def fear_grind(self, k, op="grind"):
        d = k // self._ac.GRIND_DIVISOR if k > 0 else 0
        if d > 0:
            self._drain(d * d, op)

    def fear_bits(self, value, slack=None, op="size"):
        b = int(value).bit_length() - (self._ac.BIT_SLACK if slack is None else slack)
        if b > 0:
            self._drain(b * b, op)

    def fear_value(self, value, soft, scale=1, op="size", power=2):
        if value > soft:
            d = (value - soft) // scale
            if d > 0:
                self._drain(d ** power, op)

    def charge(self, n, op="memory"):
        if n < 0:
            raise self._ac.MalformedError("negative charge")
        self.fear_bits(n, self._ac.MEM_BIT_SLACK, op)
        try:
            self._h.charge(n, op)
        except (_H.SerotoninBurnout, _H.CortisolBurnout) as e:
            self._panic(e, op)

    def release(self, n):
        self._h.release(n)

    def absorb(self, serotonin, cortisol_delta, grind_steps=0, op_steps=0, op="absorb"):
        if grind_steps > 0:
            self.grind_counter += grind_steps
        if op_steps > 0:
            self.op_counter += op_steps
        if serotonin > 0:
            self._drain(serotonin, op)
        if cortisol_delta > 0:
            self.charge(cortisol_delta, op)
        elif cortisol_delta < 0:
            self.release(-cortisol_delta)

    def alloc_bytes(self, n):
        self.charge(n, "alloc.bytes")
        return bytearray(n)

    def alloc_array(self, typecode, n):
        import array
        size = array.array(typecode).itemsize
        self.charge(n * size, "alloc.array")
        return array.array(typecode, bytes(n * size))

    def alloc_intlist(self, n):
        self.charge(n * self._ac.INT_COST, "alloc.intlist")
        return [0] * n

    @contextlib.contextmanager
    def scope(self):
        base = self._h.cortisol
        try:
            yield
        finally:
            if self._h.cortisol > base:
                self._h.release(self._h.cortisol - base)

    def require_shape(self, channels, sample_rate, samples_per_track, sample_format):
        return self._ac.Homeostasis.require_shape(self, channels, sample_rate,
                                                  samples_per_track, sample_format)


# ═══ ДЕКОДЕР ═══════════════════════════════════════════════════════════════
class AudioDecoder(Decoder):
    """Общее для звука: смена формата, задержка декодера, разогрев."""


_AAC_LEGACY = {"A_AAC/MPEG4/MAIN": 1, "A_AAC/MPEG4/LC": 2, "A_AAC/MPEG4/SSR": 3,
               "A_AAC/MPEG4/LTP": 4, "A_AAC/MPEG2/MAIN": 1, "A_AAC/MPEG2/LC": 2,
               "A_AAC/MPEG2/SSR": 3, "A_AAC/MPEG4/LC/SBR": 2, "A_AAC/MPEG2/LC/SBR": 2}
_AAC_RATES = [96000, 88200, 64000, 48000, 44100, 32000, 24000, 22050, 16000, 12000, 11025, 8000, 7350]


def _legacy_asc(codec_id, rate, channels):
    """Старые коды MKV без CodecPrivate: AudioSpecificConfig собираем сами."""
    aot = _AAC_LEGACY.get(codec_id)
    if aot is None or rate not in _AAC_RATES:
        return b""
    sbr = codec_id.endswith("/SBR")
    core = rate // 2 if sbr and rate // 2 in _AAC_RATES else rate
    fi = _AAC_RATES.index(core)
    v = (aot << 11) | (fi << 7) | (min(channels, 7) << 3)
    return v.to_bytes(2, "big")


@register_decoder
class ExternalAudioDecoder(AudioDecoder):
    """Декодер из microaudio (потоковый вход): AAC, MP3, FLAC, PCM, Opus."""
    codecs = ("aac", "mp3", "flac", "pcm", "opus")

    @classmethod
    def supports(cls, track):
        if audio_library() is None:
            return False, "no audio library (microaudio) from the host"
        return True, None

    def __init__(self, track, options, being=None, limits=None):
        AudioDecoder.__init__(self, track, options, being, limits)
        ac = audio_library()
        self._ac = ac
        self.ab = AudioBeing(self.being, ac)
        self._codec = track.codec
        self._cfg = self._config(track)
        try:
            self._dec = ac.open_stream(self._codec, self._cfg, state=self.ab)
        except self._ac.AudioError as e:
            raise translate_audio(e) from e

    def _config(self, t):
        ac = self._ac
        c = t.codec
        if c == "aac":
            cfg = bytes(t.config)
            if not cfg:
                cfg = _legacy_asc(t.extra.get("codec_id", ""), t.format.sample_rate, t.format.channels)
            if not cfg:
                raise UnsupportedError("AAC without AudioSpecificConfig")
            return cfg
        if c == "mp3":
            return None
        if c == "flac":
            return bytes(t.config)
        if c == "opus":
            # microaudio принимает оба вида: OpusHead (CodecPrivate MKV/WebM) и
            # dOps (MP4) — перевод не нужен
            if not t.config:
                raise UnsupportedError("Opus without a header (OpusHead / dOps)")
            return bytes(t.config)
        if c == "pcm":
            f = t.format
            fourcc = t.extra.get("fourcc", "")
            cid = t.extra.get("codec_id", "")
            bits = int((f.sample_type or "s16").lstrip("suf") or 16)
            is_float = cid == "A_PCM/FLOAT/IEEE" or fourcc in ("fl32", "fl64")
            big = cid == "A_PCM/INT/BIG" or fourcc in ("twos", "in24", "in32", "fl32", "fl64")
            if fourcc in ("in24",):
                bits = 24
            if fourcc in ("in32", "fl32"):
                bits = 32
            if fourcc == "fl64":
                bits = 64
            return ac.PcmConfig(bits, f.channels, f.sample_rate, float=is_float, big_endian=big,
                                signed=bits != 8)
        raise UnsupportedError("audio: codec %s" % c)

    def probe(self, first_packet):
        try:
            return self._ac.probe_stream(self._codec, self._cfg,
                                         first_packet=bytes(first_packet) if first_packet is not None else None,
                                         state=self.ab)
        except self._ac.AudioError as e:
            raise translate_audio(e) from e

    def decode_packet(self, data):
        try:
            return self._dec.decode(bytes(data))
        except self._ac.AudioError as e:
            raise translate_audio(e) from e

    def reset_to(self, k):
        try:
            self._dec.reset(packet_index=k)
        except self._ac.AudioError as e:
            raise translate_audio(e) from e

    @property
    def preroll(self):
        return self._dec.preroll_packets

    @property
    def delay(self):
        # Opus: delay_samples = pre-skip, и его срезает КОНТЕЙНЕР (MKV —
        # CodecDelay, MP4 — edit list; оба мы уже применяем). Вычесть ещё раз —
        # двойной сдвиг на 312 отсчётов. Задержка декодера — только где её не
        # срезает контейнер (HE-AAC v2: 384).
        if self._codec == "opus":
            return 0
        return self._dec.delay_samples or 0

    def _close(self):
        try:
            self._dec.close()
        except self._ac.AudioError as e:
            raise translate_audio(e) from e


# ═══ КУРСОР ОТСЧЁТОВ ═════════════════════════════════════════════════════════
class AudioCursor:
    """Непрерывная шкала отсчётов звуковой дорожки. get(a, b) — отсчёты [a, b)
    (номера на шкале: отсчёт n звучит в момент n / R). Перемотка — reset на
    пакет не позже a с разогревом preroll_packets; разогрев отбрасывается."""

    def __init__(self, session, track, dec):
        self._s = session
        self._t = track
        self._dec = dec
        demux = session._demux
        self._times = demux.packet_times(track.index)
        self._n = len(self._times)
        first = next(demux.packets(track.index, 0, 1), None)
        info = dec.probe(first.data if first is not None else None)
        self.rate = info.sample_rate or track.format.sample_rate
        self.channels = info.channels or track.format.channels
        self.sample_format = info.sample_format
        self.roles = tuple(getattr(info, "channel_roles", ()) or ())
        self.bps = {"u8": 1, "s16": 2, "s24": 3, "s32": 4, "f32": 4, "f64": 8}.get(self.sample_format, 2)
        # позиция первого отсчёта пакета на шкале (время контейнера, минус задержка декодера)
        self._pos = [round(t * self.rate) for t in self._times]
        scale_ns = session.info.extra.get("timecode_scale_ns", 0)
        self._clock_slack = 1 + (scale_ns * self.rate + 999_999_999) // 1_000_000_000
        self._next = None                 # следующий пакет к подаче
        self._buf = None                  # отсчёты по каналам (bytearray), начиная с _b0
        self._b0 = 0
        self._held = 0
        self._decoded_end = None

    def _reset(self, a):
        k = bisect.bisect_right(self._pos, a) - 1
        k = max(0, k)
        k0 = max(0, k - (self._dec.preroll or 0))
        self._dec.reset_to(k0)
        self._next = k0
        if self._held:
            self._s.being.release(self._held)
            self._held = 0
        self._buf = [bytearray() for _ in range(self.channels)]
        self._b0 = self._pos[k0] - self._dec.delay if self._n else 0
        self._in_gap = False

    def _feed(self, start, end):
        """Подать следующий пакет; False — пакеты кончились."""
        if self._next is None or self._next >= self._n:
            return False
        k = self._next
        target = self._pos[k] - self._dec.delay
        buf_end = self._b0 + len(self._buf[0]) // self.bps
        # Соседние PTS в MKV округлены до тика. Не вставлять дырки на округлении.
        # Настоящий разрыв заполняется только до конца запрошенного окна.
        if self._in_gap or target > buf_end + self._clock_slack:
            being = self._s.being
            if buf_end < start <= target:
                for channel in self._buf:
                    channel.clear()
                being.release(self._held)
                self._held = 0
                self._b0 = buf_end = start
            count = min(end, target) - buf_end
            size = count * self.bps
            being.tax(count, being.limits.byte_tax, "audio-gap")
            being.charge(size * len(self._buf), "audio-gap")
            self._held += size * len(self._buf)
            silence = (b"\x80" if self.sample_format == "u8" else b"\x00") * size
            for channel in self._buf:
                channel += silence
            if end <= target:
                self._in_gap = end < target
                return True
            self._in_gap = False
            buf_end = target
        pkt = next(self._s._demux.packets(self._t.index, k, k + 1))
        chunk = self._dec.decode_packet(pkt.data)
        self._next = k + 1
        n = chunk.sample_count
        skip = min(n, buf_end - target) if target < buf_end - self._clock_slack else 0
        n -= skip
        if n:
            tracks = chunk.tracks
            if len(tracks) != len(self._buf):              # смена числа каналов (PS)
                while len(self._buf) < len(tracks):
                    self._buf.append(bytearray(self._buf[0]))  # моно -> стерео: дублируем прошлое
                self.channels = len(tracks)
            nb = n * self.bps * len(tracks)
            self._s.being.charge(nb, "audio-buffer")
            self._held += nb
            for c, tr in enumerate(tracks):
                self._buf[c] += bytes(tr.samples)[skip * self.bps:(skip + n) * self.bps]
        return True

    def end_time(self):
        """Конец дорожки без длительности контейнера: декод хвоста с разогревом."""
        if not self._pos:
            return Fraction(0)
        if self._decoded_end is None:
            self._reset(self._pos[-1])
            last = self._pos[-1] - self._dec.delay
            while self._next < self._n:
                position = self._next
                self._feed(last, last + 1)
                if self._next == position:
                    break
            end = self._b0 + len(self._buf[0]) // self.bps
            self._decoded_end = Fraction(max(0, end), self.rate)
        return self._decoded_end

    def get(self, a, b):
        """Отсчёты [a, b) по каналам. До начала дорожки и за концом — тишина
        нужной длины (число отсчётов не сбивается: звук не уплывает)."""
        if b <= a:
            return [b"" for _ in range(self.channels)]
        # Отрезок — по ЗАЯВЛЕННОЙ длине: испорченное время кадра даёт «кадр» на
        # часы звука. Кортизол ДО сборки (транзитный: отрезок уходит вызывающему),
        # отсчёты — атомы пачкой (без этого испорченный MKV с MP3 вешал сборку
        # тишины — найдено фаззингом).
        h = self._s.being
        n = b - a
        h.fear_bits(n, where="audio-slice")
        out_bytes = n * self.bps * max(self.channels, 1)
        h.charge(out_bytes, "audio-slice")
        h.release(out_bytes)
        h.tax(n, h.limits.byte_tax, "audio-samples")
        buf_end = self._b0 + (len(self._buf[0]) // self.bps if self._buf else 0)
        if self._buf is None or a < self._b0 or a > buf_end + self.rate:   # назад или далеко вперёд
            self._reset(a)
        while self._b0 + len(self._buf[0]) // self.bps < b and self._feed(a, b):
            pass
        out = []
        z = b"\x80" if self.sample_format == "u8" else b"\x00"
        for c in range(self.channels):
            ch = self._buf[c] if c < len(self._buf) else bytearray()
            lo = (a - self._b0) * self.bps
            hi = (b - self._b0) * self.bps
            have = bytes(ch[max(lo, 0):max(min(hi, len(ch)), 0)])
            pre = z * min(hi - lo, max(0, -lo))                 # до начала шкалы, в пределах окна
            post = z * max(0, (hi - lo) - len(have) - len(pre))   # за концом дорожки
            out.append(pre + have + post)
        # отпустить то, что уже позади a (окно звука — не больше секунды назад)
        drop = (a - self._b0) - self.rate
        if drop > 0:
            cut = drop * self.bps
            for ch in self._buf:
                del ch[:cut]
            self._b0 += drop
            freed = cut * len(self._buf)
            self._s.being.release(min(freed, self._held))
            self._held -= min(freed, self._held)
        return out

    def close(self):
        if self._held:
            self._s.being.release(self._held)
            self._held = 0
        self._buf = None

    def frame(self, a, b, pts):
        """AudioFrame отсчётов [a, b) с временем pts; b < a — пустой отрезок."""
        if b < a:
            b = a
        data = self.get(a, b)
        fmt = AudioFormat(self.channels, self.rate, self.sample_format, self.roles)
        return AudioFrame(pts, Fraction(b - a, self.rate), self._t.index, fmt,
                          tuple(data), b - a)
