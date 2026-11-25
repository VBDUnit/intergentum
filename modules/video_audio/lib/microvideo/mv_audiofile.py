# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""microvideo: звуковая дорожка «как есть» — самостоятельным файлом в её же
кодеке, без декодирования и перекодирования. Библиотека звука не нужна.

    f = s.audio_file(start=None, end=None)
    f.mime, f.extension, f.codec, f.start, f.end
    for chunk in f.chunks():        # bytes по ~1 МБ
        out.write(chunk)

Что во что заворачивается
-------------------------
* AAC  -> ADTS: 7-байтный заголовок на каждый кадр из AudioSpecificConfig
  (HE-AAC — ядром AAC-LC и частотой ядра: SBR/PS декодер найдёт сам);
* MP3  -> кадры подряд как есть;
* Opus -> Ogg Opus: OpusHead (из CodecPrivate MKV как есть, из dOps MP4 —
  перевод big-endian -> little-endian), OpusTags, страницы с гранулами по TOC
  пакетов (RFC 6716, раздел 3.1; RFC 7845); конец последней страницы — по времени
  контейнера (обрезка хвоста, как в контейнере);
* FLAC -> «fLaC» + блоки метаданных + кадры как есть;
* PCM  -> WAV (порядок байт и знак 8 бит — приводятся к WAV).
Прочее (Vorbis, AC-3, ALAC, ...) — UnsupportedError «кодек X файлом не отдаётся».

Отрезок [start, end) — по границам пакетов: первый пакет — последний, начатый не
позже start; последний — последний, начатый раньше end.

Защита: каждая часть — операция сессии (_call: закрытая сессия — ошибка);
буфер части — в кортизоле на время перебора; пакеты читает распаковщик сессии
(его траты — его правила).
"""
import array
import bisect
import struct
from fractions import Fraction

from .mv_part import at_boundary
from .mv_types import UnsupportedError, MalformedError, ArgumentError

CHUNK = 1 << 20                     # части по ~1 МБ
_MIME = {"aac": ("audio/aac", "aac"), "mp3": ("audio/mpeg", "mp3"),
         "opus": ("audio/ogg", "opus"), "flac": ("audio/flac", "flac"),
         "pcm": ("audio/wav", "wav")}
_AAC_RATES = [96000, 88200, 64000, 48000, 44100, 32000, 24000, 22050, 16000, 12000,
              11025, 8000, 7350]


# ═══ AAC -> ADTS ═════════════════════════════════════════════════════════════
class _Bits:
    def __init__(self, b):
        self.b, self.p = b, 0

    def get(self, n):
        v = 0
        for _ in range(n):
            if self.p >= len(self.b) * 8:
                raise MalformedError("AAC: AudioSpecificConfig is truncated")
            v = (v << 1) | ((self.b[self.p >> 3] >> (7 - (self.p & 7))) & 1)
            self.p += 1
        return v


def _asc_core(asc):
    """AudioSpecificConfig -> (профиль ADTS 0..3, индекс частоты, конфигурация каналов)."""
    r = _Bits(asc)

    def aot():
        a = r.get(5)
        return 32 + r.get(6) if a == 31 else a

    def rate_index():
        i = r.get(4)
        if i == 15:
            rate = r.get(24)
            if rate not in _AAC_RATES:
                raise UnsupportedError("AAC: sample rate %d has no ADTS index" % rate)
            i = _AAC_RATES.index(rate)
        return i

    a = aot()
    fi = rate_index()
    ch = r.get(4)
    if a in (5, 29):                       # HE-AAC явной сигнализацией: ниже — ядро
        rate_index()
        a = aot()
    if not 1 <= a <= 4:
        raise UnsupportedError("AAC: object type %d does not fit ADTS" % a)
    if ch == 0:
        raise UnsupportedError("AAC: channel layout by PCE does not fit ADTS")
    if fi > 12:
        raise UnsupportedError("AAC: reserved sample rate index %d" % fi)
    return a - 1, fi, ch


def _adts_header(profile, fi, ch, n):
    size = n + 7
    if size > 0x1FFF:
        raise MalformedError("AAC: frame of %d bytes does not fit ADTS" % n)
    return bytes((0xFF, 0xF1,
                  (profile << 6) | (fi << 2) | (ch >> 2),
                  ((ch & 3) << 6) | (size >> 11),
                  (size >> 3) & 0xFF,
                  ((size & 7) << 5) | 0x1F,
                  0xFC))


# ═══ OGG ═════════════════════════════════════════════════════════════════════
def _crc_table():
    t = []
    for i in range(256):
        c = i << 24
        for _ in range(8):
            c = ((c << 1) ^ 0x04C11DB7) & 0xFFFFFFFF if c & 0x80000000 else (c << 1) & 0xFFFFFFFF
        t.append(c)
    return t


_CRC = _crc_table()


def _ogg_crc(data):
    c = 0
    t = _CRC
    for b in data:
        c = ((c << 8) & 0xFFFFFFFF) ^ t[(c >> 24) ^ b]
    return c


def _ogg_page(packets, granule, serial, seq, flags):
    """Страница из целых пакетов (пакет не режется между страницами)."""
    lace = bytearray()
    for p in packets:
        n = len(p)
        lace += b"\xff" * (n // 255) + bytes((n % 255,))
    if len(lace) > 255:
        raise MalformedError("Ogg: page has more than 255 segments")
    head = bytearray(b"OggS\x00" + bytes((flags,)) + struct.pack("<qIII", granule, serial, seq, 0)
                     + bytes((len(lace),)) + lace)
    body = b"".join(bytes(p) for p in packets)
    crc = _ogg_crc(head)
    t = _CRC
    for b in body:
        crc = ((crc << 8) & 0xFFFFFFFF) ^ t[(crc >> 24) ^ b]
    struct.pack_into("<I", head, 22, crc)
    return bytes(head) + body


def _opus_head(cfg):
    """OpusHead (little-endian). MKV/WebM: CodecPrivate уже OpusHead; MP4: dOps."""
    cfg = bytes(cfg)
    if cfg[:8] == b"OpusHead":
        if len(cfg) < 19:
            raise MalformedError("Opus: OpusHead is truncated")
        return cfg
    if len(cfg) < 11:
        raise MalformedError("Opus: dOps is truncated")
    _ver, ch, pre, rate, gain, fam = struct.unpack_from(">BBHIhB", cfg, 0)
    out = b"OpusHead" + struct.pack("<BBHIhB", 1, ch, pre, rate, gain, fam)
    if fam != 0:
        if len(cfg) < 13 + ch:
            raise MalformedError("Opus: dOps channel mapping is truncated")
        out += cfg[11:13 + ch]
    return out


_OPUS_MS = ([10, 20, 40, 60] * 3) + [10, 20, 10, 20] + ([2.5, 5, 10, 20] * 4)


def _opus_samples(p):
    """Отсчётов 48 кГц в пакете Opus по TOC (RFC 6716, раздел 3.1)."""
    if not p:
        return 0
    toc = p[0]
    c = toc & 3
    if c == 0:
        frames = 1
    elif c in (1, 2):
        frames = 2
    else:
        if len(p) < 2:
            raise MalformedError("Opus: code 3 packet without frame count")
        frames = p[1] & 0x3F
    return int(_OPUS_MS[toc >> 3] * 48) * frames


# ═══ FLAC ════════════════════════════════════════════════════════════════════
def _flac_head(cfg, whole):
    """«fLaC» + блоки метаданных с флагом последнего на последнем. MKV:
    CodecPrivate начинается с fLaC; MP4 dfLa: версия и флаги (4 байта) + блоки.
    Не вся дорожка — SEEKTABLE выкидывается, а в STREAMINFO число отсчётов и MD5
    обнуляются (неизвестно — по стандарту)."""
    cfg = bytes(cfg)
    if cfg[:4] == b"fLaC":
        body = cfg[4:]
    elif len(cfg) >= 4:
        body = cfg[4:]
    else:
        raise UnsupportedError("FLAC without STREAMINFO")
    blocks = []
    p = 0
    while p + 4 <= len(body):
        typ = body[p] & 0x7F
        n = int.from_bytes(body[p + 1:p + 4], "big")
        data = bytearray(body[p + 4:p + 4 + n])
        if len(data) != n:
            raise MalformedError("FLAC: metadata block is truncated")
        last = body[p] & 0x80
        p += 4 + n
        if not whole and typ == 3:
            continue
        if typ == 0 and not whole:
            if n < 34:
                raise MalformedError("FLAC: STREAMINFO is truncated")
            data[13] &= 0xF0                     # 36 бит числа отсчётов
            data[14:18] = b"\x00\x00\x00\x00"
            data[18:34] = bytes(16)              # MD5
        blocks.append([typ, data])
        if last:
            break
    if not blocks or blocks[0][0] != 0:
        raise UnsupportedError("FLAC without STREAMINFO")
    out = bytearray(b"fLaC")
    for i, (typ, data) in enumerate(blocks):
        out += bytes(((0x80 if i == len(blocks) - 1 else 0) | typ,)) + len(data).to_bytes(3, "big")
        out += data
    return bytes(out)


# ═══ PCM -> WAV ══════════════════════════════════════════════════════════════
def _pcm_layout(t):
    f = t.format
    fourcc = t.extra.get("fourcc", "")
    cid = t.extra.get("codec_id", "")
    bits = int((f.sample_type or "s16").lstrip("suf") or 16)
    is_float = cid == "A_PCM/FLOAT/IEEE" or fourcc in ("fl32", "fl64")
    big = cid == "A_PCM/INT/BIG" or fourcc in ("twos", "in24", "in32", "fl32", "fl64")
    if fourcc == "in24":
        bits = 24
    if fourcc in ("in32", "fl32"):
        bits = 32
    if fourcc == "fl64":
        bits = 64
    signed8 = bits == 8 and fourcc in ("twos", "sowt")      # WAV: 8 бит без знака
    if bits not in (8, 16, 24, 32, 64) or (is_float and bits not in (32, 64)):
        raise UnsupportedError("PCM: %d-bit samples" % bits)
    if not f.channels or not f.sample_rate:
        raise UnsupportedError("PCM: unknown channels or sample rate")
    return bits, is_float, big, signed8


def _wav_header(t, data_bytes):
    bits, is_float, _big, _s8 = _pcm_layout(t)
    ch, rate = t.format.channels, t.format.sample_rate
    align = ch * bits // 8
    if data_bytes + 36 > 0xFFFFFFFF:
        raise UnsupportedError("PCM: track too large for WAV (4 GiB)")
    return (b"RIFF" + struct.pack("<I", 36 + data_bytes) + b"WAVE"
            + b"fmt " + struct.pack("<IHHIIHH", 16, 3 if is_float else 1, ch, rate,
                                    rate * align, align, bits)
            + b"data" + struct.pack("<I", data_bytes))


def _pcm_to_wav(data, bits, big, signed8):
    if bits == 8:
        return bytes(data).translate(_FLIP8) if signed8 else data
    if not big:
        return data
    if bits == 24:
        b = bytes(data)
        n = len(b) - len(b) % 3
        out = bytearray(n)
        out[0::3], out[1::3], out[2::3] = b[2:n:3], b[1:n:3], b[0:n:3]
        return bytes(out)
    a = array.array({16: "h", 32: "i", 64: "d"}[bits])
    m = len(data) - len(data) % a.itemsize
    a.frombytes(bytes(data[:m]))
    a.byteswap()
    return a.tobytes()


_FLIP8 = bytes(b ^ 0x80 for b in range(256))


# ═══ ФАЙЛ ════════════════════════════════════════════════════════════════════
class AudioFile:
    """Звуковая дорожка самостоятельным файлом. Поля: codec, mime, extension,
    sample_rate, channels, start, end (секунды, Fraction — по границам пакетов),
    end_known (известна ли конечная граница, иначе end — оценка), packets
    (число пакетов). chunks(size) — байты файла по частям; перебирать
    можно сколько угодно раз, пока сессия открыта."""

    def __init__(self, session, track, start=None, end=None):
        codec = track.codec
        if codec not in _MIME:
            raise UnsupportedError("audio codec %s is not exported as a file" % codec)
        if not track.supported:
            raise UnsupportedError("audio track: %s" % track.reason)
        self._s = session
        self._t = track
        demux = session._demux
        times = demux.packet_times(track.index)
        n = demux.packet_count(track.index)
        if not times or len(times) != n:
            raise UnsupportedError("%s: audio packets are not read from this container"
                                   % session.info.container)
        self.codec = codec
        self.mime, self.extension = _MIME[codec]
        self.sample_rate = track.format.sample_rate if track.format else None
        self.channels = track.format.channels if track.format else None
        k0 = 0 if start is None else max(0, bisect.bisect_right(times, start) - 1)
        k1 = n if end is None else bisect.bisect_left(times, end)
        k1 = max(k0, min(k1, n))
        self._times = times
        self._whole = k0 == 0 and k1 == n
        self._prep()                                 # ошибки конфигурации — сразу
        self.end, self.end_known = self._end_time(k1)
        if k1 == n and self.end_known and start is not None and start >= self.end:
            k0 = n
        self._k0, self._k1 = k0, k1
        self.packets = k1 - k0
        self.start = times[k0] if k0 < n else self.end

    def _end_time(self, k1):
        times = self._times
        if k1 < len(times):
            return times[k1], True
        demux = self._s._demux
        index = self._t.index
        packet = next(demux.packets(index, k1 - 1, k1))
        duration = packet.duration
        if self.codec == 'pcm' and self.sample_rate and self.channels:
            sample_bytes = (self._pcm[0] + 7) // 8 * self.channels
            duration = Fraction(len(packet.data) // sample_bytes, self.sample_rate)
        if duration is not None and duration > 0:
            return times[-1] + duration, True
        return max(self._s.info.duration or 0, times[-1]), False

    def __repr__(self):
        return "AudioFile(%s %s, %.3f..%.3f s, %d packets)" % (
            self.codec, self.mime, float(self.start), float(self.end), self.packets)

    def _prep(self):
        t = self._t
        c = self.codec
        if c == "aac":
            cfg = bytes(t.config)
            if not cfg:
                from .mv_audio import _legacy_asc
                cfg = _legacy_asc(t.extra.get("codec_id", ""), t.format.sample_rate,
                                  t.format.channels)
            if not cfg:
                raise UnsupportedError("AAC without AudioSpecificConfig")
            self._adts = _asc_core(cfg)
        elif c == "opus":
            if not t.config:
                raise UnsupportedError("Opus without a header (OpusHead / dOps)")
            self._head = _opus_head(t.config)
        elif c == "flac":
            if not t.config:
                raise UnsupportedError("FLAC without STREAMINFO")
            self._head = _flac_head(t.config, self._whole)
        elif c == "pcm":
            self._pcm = _pcm_layout(t)

    def __iter__(self):
        return self.chunks()

    @at_boundary
    def chunks(self, size=CHUNK):
        """Байты файла частями не меньше size (последняя — сколько осталось)."""
        if isinstance(size, bool) or not isinstance(size, int) or not 4096 <= size <= 1 << 28:
            raise ArgumentError("size: bytes per chunk, 4096..268435456")
        s = self._s
        s._call("audio-file")
        body = {"aac": self._aac, "mp3": self._plain, "flac": self._flac,
                "opus": self._opus, "pcm": self._wav}[self.codec]()
        held = size * 2
        s.being.charge(held, "audio-file")
        try:
            buf = bytearray()
            for piece in body:
                buf += piece
                if len(buf) >= size:
                    s._call("audio-file")
                    out = bytes(buf)
                    buf = bytearray()
                    yield out
            if buf:
                s._call("audio-file")
                yield bytes(buf)
        finally:
            body.close()
            s.being.release(held)

    def _packets(self):
        return self._s._demux.packets(self._t.index, self._k0, self._k1)

    def _plain(self):
        for p in self._packets():
            yield p.data

    def _aac(self):
        prof, fi, ch = self._adts
        for p in self._packets():
            yield _adts_header(prof, fi, ch, len(p.data))
            yield p.data

    def _flac(self):
        yield self._head
        yield from self._plain()

    def _wav(self):
        bits, _f, big, s8 = self._pcm
        n = self._s._demux.packets_size(self._t.index, self._k0, self._k1)
        yield _wav_header(self._t, n)
        left = n
        for p in self._packets():
            d = _pcm_to_wav(p.data, bits, big, s8)
            yield d[:left]
            left -= len(d)
        if left > 0:                               # данные короче заявленного — добиваем тишиной
            yield (b"\x80" if bits == 8 else b"\x00") * left

    def _opus(self):
        serial = 0x6D766964                        # «mvid»
        head = self._head
        pre = struct.unpack_from("<H", head, 10)[0]
        yield _ogg_page([head], 0, serial, 0, 2)
        tags = b"OpusTags" + struct.pack("<I", 10) + b"microvideo" + struct.pack("<I", 0)
        yield _ogg_page([tags], 0, serial, 1, 0)
        # Конец по времени контейнера. Время первого пакета уже сдвинуто на
        # pre-skip (MKV CodecDelay, MP4 edit list), а гранула считает отсчёты
        # от начала первого пакета вместе с pre-skip: конец = (end - t0) * 48000.
        t0 = self._times[self._k0] if self._k0 < len(self._times) else 0
        # Граница пакета может выходить за окно показа контейнера.
        presentation_end = max(self._s.info.duration or 0, self._times[-1])
        limit = round((presentation_end - t0) * 48000)
        seq = 2
        gran = 0
        page, segs, size = [], 0, 0
        it = self._packets()
        nxt = next(it, None)
        while nxt is not None:
            cur, nxt = nxt.data, next(it, None)
            if len(cur) >= 255 * 255:
                raise MalformedError("Opus: packet of %d bytes" % len(cur))
            need = len(cur) // 255 + 1
            if page and (segs + need > 255 or size + len(cur) > 8192):
                yield _ogg_page(page, gran, serial, seq, 0)
                seq += 1
                page, segs, size = [], 0, 0
            page.append(cur)
            segs += need
            size += len(cur)
            gran += _opus_samples(cur)
            if nxt is None:
                last = max(pre, min(gran, limit)) if self._k1 == len(self._times) else gran
                yield _ogg_page(page, last, serial, seq, 4)
                return
        # пакетов нет — пустой поток с концом
        yield _ogg_page([], pre, serial, seq, 4)
