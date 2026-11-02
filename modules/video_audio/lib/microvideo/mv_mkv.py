# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""microvideo: распаковщик Matroska / WebM (EBML).

Устройство
----------
* EBML: идентификатор (1-4 байта, с маркером), размер переменной ширины (1-8
  байт); «неизвестный размер» (все единицы) у живых потоков — такой элемент
  кончается там, где начинается следующий элемент своего уровня или выше.
* Segment: Info (TimecodeScale, Duration), Tracks (TrackEntry), Cluster
  (Timecode, SimpleBlock, BlockGroup). Cues/SeekHead/Tags/Chapters — пропуск:
  индекс строится одним проходом по ЗАГОЛОВКАМ блоков, без чтения кадров.
* Блок: номер дорожки (vint), время относительно кластера (int16), флаги;
  упаковка нескольких кадров — Xiph, EBML, фиксированная.
* Время в MKV — время ПОКАЗА (а не декодирования): ровно то, что нужно сессии.
* Сжатие заголовков (ContentEncoding, алгоритм 3) — поддержано; zlib и прочие
  алгоритмы сжатия — «не поддержано» (zip-бомба без защиты; этап субтитров).

Защита
--------------
* элемент — операция (пол-в-единицу, упорство); вложенность — экспонента от
  глубины, один общий счётчик;
* размер переменной ширины — биты до арифметики, обязан влезть в родителя; длины кадров упаковки в сумме обязаны влезть в блок;
* массивы пакетов растут ПОРЦИЯМИ со страхом ДО каждой (число блоков заранее
  неизвестно — «пугаемся по ходу», правило 5);
* авария разбора на битом файле -> MalformedError.
"""
import array
import struct
from fractions import Fraction

from .mv_demux import Demuxer
from .mv_part import register_demuxer
from .mv_types import (ContainerError, MalformedError, UnsupportedError, Packet,
                      TrackInfo, FileInfo, VideoFormat, AudioFormat, SubtitleFormat)

# идентификаторы элементов (с маркером длины, как в спецификации)
EBML = 0x1A45DFA3
DOCTYPE = 0x4282
SEGMENT = 0x18538067
SEEKHEAD, INFO, TRACKS, CLUSTER, CUES = 0x114D9B74, 0x1549A966, 0x1654AE6B, 0x1F43B675, 0x1C53BB6B
TIMECODESCALE, DURATION = 0x2AD7B1, 0x4489
TRACKENTRY, TRACKNUMBER, TRACKTYPE, CODECID, CODECPRIVATE = 0xAE, 0xD7, 0x83, 0x86, 0x63A2
DEFAULTDURATION, LANGUAGE, NAME, FLAGDEFAULT = 0x23E383, 0x22B59C, 0x536E, 0x88
CODECDELAY = 0x56AA        # нс, которые декодер обязан срезать в начале (спецификация Matroska)
VIDEO, PIXELWIDTH, PIXELHEIGHT, DISPLAYWIDTH, DISPLAYHEIGHT = 0xE0, 0xB0, 0xBA, 0x54B0, 0x54BA
AUDIO, SAMPLINGFREQ, CHANNELS, BITDEPTH = 0xE1, 0xB5, 0x9F, 0x6264
CONTENTENCODINGS, CONTENTENCODING, CONTENTCOMPRESSION = 0x6D80, 0x6240, 0x5034
CONTENTCOMPALGO, CONTENTCOMPSETTINGS = 0x4254, 0x4255
TIMECODE, SIMPLEBLOCK, BLOCKGROUP, BLOCK, REFERENCEBLOCK, BLOCKDURATION = 0xE7, 0xA3, 0xA0, 0xA1, 0xFB, 0x9B

# верхний уровень сегмента: у живого потока кластер «неизвестного размера»
# кончается, когда начинается один из них
_SEGMENT_CHILDREN = {SEEKHEAD, INFO, TRACKS, CLUSTER, CUES, 0x1941A469, 0x1043A770,
                     0x1254C367, 0xEC}

_CODECS = {
    "V_MPEG4/ISO/AVC": "h264", "V_MPEGH/ISO/HEVC": "hevc", "V_VP8": "vp8", "V_VP9": "vp9",
    "V_AV1": "av1", "V_MPEG4/ISO/ASP": "mpeg4", "V_MPEG2": "mpeg2", "V_MJPEG": "mjpeg",
    "A_MPEG/L3": "mp3", "A_MPEG/L2": "mp2", "A_FLAC": "flac", "A_OPUS": "opus",
    "A_VORBIS": "vorbis", "A_AC3": "ac3", "A_EAC3": "eac3", "A_DTS": "dts", "A_ALAC": "alac",
    "A_PCM/INT/LIT": "pcm", "A_PCM/INT/BIG": "pcm", "A_PCM/FLOAT/IEEE": "pcm",
    "S_TEXT/UTF8": "srt", "S_TEXT/ASCII": "srt", "S_TEXT/ASS": "ass", "S_ASS": "ass",
    "S_TEXT/SSA": "ass", "S_SSA": "ass", "S_TEXT/WEBVTT": "webvtt", "S_HDMV/PGS": "pgs",
    # WebVTT по новой спецификации Matroska (так пишет ffmpeg)
    "D_WEBVTT/SUBTITLES": "webvtt", "D_WEBVTT/CAPTIONS": "webvtt",
    "D_WEBVTT/DESCRIPTIONS": "webvtt",
    "S_VOBSUB": "vobsub", "S_DVBSUB": "dvbsub",
}
_KINDS = {1: "video", 2: "audio", 0x11: "subtitle"}

_DEPTH_FREE = 8           # честная вложенность MKV ~6 (Segment/Tracks/TrackEntry/ContentEncodings/...)
_DEPTH_BASE = 2.0
_CHUNK = 4096             # порция роста массивов пакетов
_PACKET_BYTES = 48        # память на пакет в массивах (грубо, в сторону опасности)
_UNKNOWN = -1

_PARSE_FAULTS = (struct.error, IndexError, ValueError, OverflowError, KeyError)


def _malformed(e):
    return MalformedError("MKV: corrupt structure (%s: %s)" % (type(e).__name__, e))


class _Track:
    def __init__(self):
        self.number = 0
        self.type = 0
        self.codec_id = ""
        self.private = b""
        self.default_dur = 0
        self.language = None
        self.name = None
        self.default = True
        self.width = self.height = 0
        self.dwidth = self.dheight = 0
        self.rate = 0.0
        self.channels = 0
        self.bits = 0
        self.strip = b""           # сжатие заголовков: приставка каждого кадра
        self.codec_delay = 0       # CodecDelay, нс
        self.unsupported = None
        # пакеты: смещение данных, размер, время показа (в единицах TimecodeScale), ключевой
        self.off = array.array("q")
        self.size = array.array("I")
        self.pts = array.array("q")
        self.dur = array.array("q")      # BlockDuration (единицы TimecodeScale), -1 — нет
        self.key = bytearray()


@register_demuxer
class MkvDemuxer(Demuxer):
    container = "mkv"

    @classmethod
    def probe(cls, head):
        return 95 if head[:4] == b"\x1a\x45\xdf\xa3" else 0

    def __init__(self, source, being=None, limits=None, options=None):
        Demuxer.__init__(self, source, being, limits, options)
        self._call("demux-mkv-open")
        self._scale = 1_000_000          # TimecodeScale, нс на единицу времени
        self._duration = None
        self._doctype = "matroska"
        self._tracks = {}
        self._order = []
        self._held = 0
        self._room = 0                   # сколько пакетов ещё оплачено порцией
        try:
            self._parse()
        except _PARSE_FAULTS as e:
            raise _malformed(e) from e
        self.container = "webm" if self._doctype == "webm" else "mkv"
        self.tracks = [self._trackinfo(i, t) for i, t in enumerate(self._order)]

    # ── EBML ──────────────────────────────────────────────────────────────
    def _vint(self, off, end, is_id):
        """(значение, длина) элемента переменной ширины на off. У размера «все
        единицы» — неизвестный размер (_UNKNOWN)."""
        if off >= end:
            raise MalformedError("MKV: truncated at %d" % off)
        b0 = bytes(self.source.read(off, 1, "ebml-vint"))[0]
        if b0 == 0:
            raise MalformedError("MKV: invalid variable-length integer at %d" % off)
        n = 8 - b0.bit_length() + 1
        if n > (4 if is_id else 8) or off + n > end:
            raise MalformedError("MKV: variable-length integer of %d bytes at %d" % (n, off))
        raw = bytes(self.source.read(off, n, "ebml-vint")) if n > 1 else bytes([b0])
        v = int.from_bytes(raw, "big")
        if is_id:
            return v, n
        v &= (1 << (7 * n)) - 1
        if v == (1 << (7 * n)) - 1:
            return _UNKNOWN, n
        return v, n

    def _elem(self, off, end):
        eid, n1 = self._vint(off, end, True)
        size, n2 = self._vint(off + n1, end, False)
        body = off + n1 + n2
        if size != _UNKNOWN:
            self.being.fear_bits(size, where="ebml-size")        # биты до арифметики
            if body + size > end:
                raise MalformedError("MKV: element 0x%X of size %d does not fit its parent" % (eid, size))
        return eid, body, size

    def _enter(self, depth, where):
        cost = _DEPTH_BASE ** (depth - _DEPTH_FREE) if depth > _DEPTH_FREE else 1.0
        self.being.touch(where, cost)

    def _uint(self, body, size):
        if size > 8:
            raise MalformedError("MKV: integer of %d bytes" % size)
        return int.from_bytes(bytes(self.source.read(body, size, "ebml-uint")), "big") if size else 0

    def _float(self, body, size):
        raw = bytes(self.source.read(body, size, "ebml-float"))
        if size == 4:
            v = struct.unpack(">f", raw)[0]
        elif size == 8:
            v = struct.unpack(">d", raw)[0]
        elif size == 0:
            return 0.0
        else:
            raise MalformedError("MKV: float of %d bytes" % size)
        # бесконечность / NaN из файла — битый файл (иначе перевод в дробь или
        # целое падает OverflowError мимо иерархии; найдено фаззингом)
        if v != v or v in (float("inf"), float("-inf")):
            raise MalformedError("MKV: non-finite float in the file")
        return v

    def _string(self, body, size, limit=4096):
        if size > limit:
            raise MalformedError("MKV: string of %d bytes" % size)
        return bytes(self.source.read(body, size, "ebml-string")).split(b"\x00")[0].decode("utf-8", "replace")

    def _children(self, body, size, end, depth):
        """Дети элемента: (id, тело, размер). Неизвестный размер — до конца
        родителя или до элемента верхнего уровня сегмента."""
        stop = end if size == _UNKNOWN else body + size
        off = body
        while off < stop:
            eid, cb, cs = self._elem(off, stop)
            if size == _UNKNOWN and eid in _SEGMENT_CHILDREN:
                return
            self._enter(depth, "ebml-element")
            yield eid, cb, cs
            if cs == _UNKNOWN:
                return                        # вложенный неизвестный размер — дальше не пройти
            off = cb + cs

    # ── разбор ────────────────────────────────────────────────────────────
    def _parse(self):
        end = self.source.size
        off = 0
        seen_segment = False
        while off < end:
            eid, body, size = self._elem(off, end)
            self._enter(0, "ebml-top")
            if eid == EBML:
                for cid, cb, cs in self._children(body, size, end, 1):
                    if cid == DOCTYPE:
                        self._doctype = self._string(cb, cs)
            elif eid == SEGMENT:
                seen_segment = True
                self._segment(body, size, end)
            if size == _UNKNOWN:
                break
            off = body + size
        if not seen_segment:
            raise ContainerError("MKV: no segment")
        if not self._order:
            raise ContainerError("MKV: no tracks")

    def _segment(self, body, size, end):
        stop = end if size == _UNKNOWN else body + size
        off = body
        while off < stop:
            eid, cb, cs = self._elem(off, stop)
            self._enter(1, "mkv-segment-child")
            if eid == INFO:
                for iid, ib, isz in self._children(cb, cs, stop, 2):
                    if iid == TIMECODESCALE:
                        self._scale = self._uint(ib, isz) or 1_000_000
                    elif iid == DURATION:
                        self._duration = self._float(ib, isz)
            elif eid == TRACKS:
                for tid, tb, ts in self._children(cb, cs, stop, 2):
                    if tid == TRACKENTRY:
                        self._track(tb, ts, stop, 3)
            elif eid == CLUSTER:
                self._cluster(cb, cs, stop)
            if cs == _UNKNOWN:
                if eid != CLUSTER:
                    # неизвестный размер законен у кластера живого потока; у прочих —
                    # битый файл (иначе цикл взял бы устаревшую позицию и закрутился)
                    raise MalformedError("MKV: unknown size of element 0x%X" % eid)
                # кластер неизвестного размера: следующий элемент сегмента — сразу
                # за его содержимым (_cluster запомнил конец)
                off = self._cluster_end
                continue
            off = cb + cs

    def _track(self, body, size, end, depth):
        t = _Track()
        for eid, b, s in self._children(body, size, end, depth):
            if eid == TRACKNUMBER:
                t.number = self._uint(b, s)
            elif eid == TRACKTYPE:
                t.type = self._uint(b, s)
            elif eid == CODECID:
                t.codec_id = self._string(b, s, 256)
            elif eid == CODECPRIVATE:
                if s > (1 << 24):
                    raise MalformedError("MKV: CodecPrivate of %d bytes" % s)
                t.private = bytes(self.source.read(b, s, "codec-private"))
            elif eid == DEFAULTDURATION:
                t.default_dur = self._uint(b, s)
            elif eid == CODECDELAY:
                t.codec_delay = self._uint(b, s)
            elif eid == LANGUAGE:
                t.language = self._string(b, s, 64)
            elif eid == NAME:
                t.name = self._string(b, s)
            elif eid == FLAGDEFAULT:
                t.default = bool(self._uint(b, s))
            elif eid == VIDEO:
                for vid, vb, vs in self._children(b, s, end, depth + 1):
                    if vid == PIXELWIDTH:
                        t.width = self._uint(vb, vs)
                    elif vid == PIXELHEIGHT:
                        t.height = self._uint(vb, vs)
                    elif vid == DISPLAYWIDTH:
                        t.dwidth = self._uint(vb, vs)
                    elif vid == DISPLAYHEIGHT:
                        t.dheight = self._uint(vb, vs)
            elif eid == AUDIO:
                for aid, ab, asz in self._children(b, s, end, depth + 1):
                    if aid == SAMPLINGFREQ:
                        t.rate = self._float(ab, asz)
                    elif aid == CHANNELS:
                        t.channels = self._uint(ab, asz)
                    elif aid == BITDEPTH:
                        t.bits = self._uint(ab, asz)
            elif eid == CONTENTENCODINGS:
                self._encodings(t, b, s, end, depth + 1)
        if t.number in self._tracks:
            raise MalformedError("MKV: track %d declared twice" % t.number)
        self._tracks[t.number] = t
        self._order.append(t)

    def _encodings(self, t, body, size, end, depth):
        for eid, b, s in self._children(body, size, end, depth):
            if eid != CONTENTENCODING:
                continue
            for cid, cb, cs in self._children(b, s, end, depth + 1):
                if cid != CONTENTCOMPRESSION:
                    continue
                algo, settings = 0, b""
                for kid, kb, ks in self._children(cb, cs, end, depth + 2):
                    if kid == CONTENTCOMPALGO:
                        algo = self._uint(kb, ks)
                    elif kid == CONTENTCOMPSETTINGS:
                        if ks > 4096:
                            raise MalformedError("MKV: header stripping prefix of %d bytes" % ks)
                        settings = bytes(self.source.read(kb, ks, "comp-settings"))
                if algo == 3:
                    t.strip = settings              # сжатие заголовков — приставка кадра
                else:
                    t.unsupported = ("track compression (algorithm %d) is not supported: unprotected inflation is a zip bomb" % algo)

    # ── кластеры и блоки ─────────────────────────────────────────────────
    def _cluster(self, body, size, end):
        stop = end if size == _UNKNOWN else body + size
        base = 0
        off = body
        while off < stop:
            eid, cb, cs = self._elem(off, stop)
            if size == _UNKNOWN and eid in _SEGMENT_CHILDREN:
                break                                  # живой поток: начался следующий кластер
            self._enter(2, "mkv-cluster-child")
            if cs == _UNKNOWN:
                raise MalformedError("MKV: unknown size inside a cluster")
            if eid == TIMECODE:
                base = self._uint(cb, cs)
            elif eid == SIMPLEBLOCK:
                self._block(cb, cs, base, None)
            elif eid == BLOCKGROUP:
                blk = None
                ref = False
                bdur = -1
                for gid, gb, gs in self._children(cb, cs, stop, 3):
                    if gid == BLOCK:
                        blk = (gb, gs)
                    elif gid == REFERENCEBLOCK:
                        ref = True
                    elif gid == BLOCKDURATION:
                        bdur = self._uint(gb, gs)       # субтитры: конец реплики
                if blk is not None:
                    self._block(blk[0], blk[1], base, not ref, bdur)
            off = cb + cs
        self._cluster_end = off

    def _block(self, body, size, base, key_from_group, bdur=-1):
        """Заголовок блока: дорожка, время, флаги, упаковка. Данные кадров не
        читаются — только смещения и длины."""
        tnum, n = self._vint(body, body + size, False)
        if tnum == _UNKNOWN or n + 3 > size:
            raise MalformedError("MKV: truncated block header")
        t = self._tracks.get(tnum)
        hdr = bytes(self.source.read(body + n, 3, "mkv-block"))
        rel = struct.unpack(">h", hdr[:2])[0]
        flags = hdr[2]
        key = bool(flags & 0x80) if key_from_group is None else key_from_group
        lacing = (flags >> 1) & 3
        data = body + n + 3
        dend = body + size
        if t is None:
            return                                     # дорожка не объявлена — пропуск
        pts = base + rel
        if lacing == 0:
            self._add(t, data, dend - data, pts, key, bdur)
            return
        cnt = bytes(self.source.read(data, 1, "mkv-lace"))[0] + 1
        data += 1
        sizes = []
        if lacing == 1:                                # Xiph
            for _ in range(cnt - 1):
                v = 0
                while True:
                    b = bytes(self.source.read(data, 1, "mkv-lace"))[0]
                    data += 1
                    v += b
                    if b != 255:
                        break
                    if data >= dend:
                        raise MalformedError("MKV: Xiph lacing past the block end")
                sizes.append(v)
        elif lacing == 3:                              # EBML
            v, k = self._vint(data, dend, False)
            data += k
            sizes.append(v)
            for _ in range(cnt - 2):
                d, k = self._vint(data, dend, False)
                data += k
                d -= (1 << (7 * k - 1)) - 1            # знаковая разность
                v += d
                sizes.append(v)
        else:                                          # фиксированная
            total = dend - data
            if total % cnt:
                raise MalformedError("MKV: fixed lacing: %d bytes for %d frames" % (total, cnt))
            sizes = [total // cnt] * (cnt - 1)
        last = dend - data - sum(sizes)
        if any(x < 0 for x in sizes) or last < 0:
            raise MalformedError("MKV: laced frame sizes do not fit the block")
        sizes.append(last)
        step = t.default_dur // self._scale if t.default_dur else 0
        for i, sz in enumerate(sizes):
            self._add(t, data, sz, pts + i * step, key and i == 0)
            data += sz

    def _add(self, t, off, size, pts, key, dur=-1):
        """Пакет в массивы. Число пакетов заранее неизвестно — страх ПОРЦИЯМИ
        до каждой."""
        if self._room == 0:
            nb = _CHUNK * _PACKET_BYTES
            self.being.charge(nb, "mkv-packet-tables")
            self.being.touch("mkv-packets-chunk")
            self._held += nb
            self._room = _CHUNK
        self._room -= 1
        t.off.append(off)
        t.size.append(size)
        t.pts.append(pts)
        t.dur.append(dur)
        t.key.append(1 if key else 0)

    # ── ответы ────────────────────────────────────────────────────────────
    def _time(self, units, t=None):
        """Время блока. CodecDelay дорожки вычитается: первые отсчёты — задержка
        кодера (MP3: 1105 = 25 мс), спецификация велит их срезать; новый ffmpeg
        так и делает (без этого MP3 сдвинут, SNR 14 дБ)."""
        v = Fraction(units * self._scale, 1_000_000_000)
        if t is not None and t.codec_delay:
            v -= Fraction(t.codec_delay, 1_000_000_000)
        return v

    def _trackinfo(self, i, t):
        kind = _KINDS.get(t.type, "data")
        codec = _CODECS.get(t.codec_id)
        if codec is None and t.codec_id.startswith("A_AAC"):
            codec = "aac"
        codec = codec or t.codec_id or "?"
        fmt = None
        extra = {"codec_id": t.codec_id, "track_number": t.number}
        if kind == "video":
            fps = None
            if t.default_dur:
                fps = Fraction(1_000_000_000, t.default_dur).limit_denominator(1001)
            sar = None
            if t.dwidth and t.dheight and t.width and t.height:
                r = Fraction(t.dwidth * t.height, t.dheight * t.width)
                sar = r if r != 1 else None
            fmt = VideoFormat(fps, t.width, t.height, sar=sar)
            if codec == "h264" and len(t.private) >= 5:
                extra["nal_length_size"] = (t.private[4] & 3) + 1
        elif kind == "audio":
            fmt = AudioFormat(t.channels, int(t.rate), "s%d" % (t.bits or 16))
        elif kind == "subtitle":
            fmt = SubtitleFormat("bitmap" if codec in ("pgs", "vobsub", "dvbsub") else "text",
                                 "ass" if codec == "ass" else ("webvtt" if codec == "webvtt" else None))
        if t.strip:
            extra["header_strip"] = t.strip
        if t.codec_delay:
            extra["codec_delay_ns"] = t.codec_delay
        return TrackInfo(i, kind, codec, t.private, fmt, supported=t.unsupported is None,
                         reason=t.unsupported, language=t.language, title=t.name,
                         default=t.default, extra=extra)

    def info(self):
        self._call("demux-info")
        dur = Fraction(0)
        if self._duration:
            dur = Fraction(self._duration).limit_denominator(1_000_000) * Fraction(self._scale, 1_000_000_000)
        vt = [k for k, tr in enumerate(self.tracks) if tr.kind == "video"]
        fc = len(self._order[vt[0]].pts) if vt else None
        return FileInfo(self.container, dur, self.tracks, frame_count=fc,
                        extra={"doctype": self._doctype, "timecode_scale_ns": self._scale})

    def packet_count(self, track):
        return len(self._order[track].pts)

    def keyframes(self, track):
        t = self._order[track]
        return [k for k in range(len(t.key)) if t.key[k]]

    def packet_times(self, track):
        self._call("packet-times")
        t = self._order[track]
        n = len(t.pts)
        self.being.tax(n, self.limits.byte_tax * 8, "packet-times")
        return [self._time(x, t) for x in t.pts]

    def packets_size(self, track, start, end):
        return sum(self._order[track].size[start:end])

    def packets(self, track, start=0, end=None):
        try:
            yield from self._packets(track, start, end)
        except _PARSE_FAULTS as e:
            raise _malformed(e) from e

    def _packets(self, track, start=0, end=None):
        self._call("demux-packets")
        t = self._order[track]
        if t.unsupported:
            raise UnsupportedError("MKV: track %d: %s" % (t.number, t.unsupported))
        n = len(t.pts)
        end = n if end is None else min(end, n)
        for k in range(start, end):
            data = self.source.read(t.off[k], t.size[k], "mkv-frame")
            if t.strip:
                data = t.strip + bytes(data)          # сжатие заголовков: вернуть приставку
            dur = None
            if t.dur[k] >= 0:
                dur = self._time(t.dur[k])
            elif t.default_dur:
                dur = Fraction(t.default_dur, 1_000_000_000)
            yield Packet(track, data, pts=self._time(t.pts[k], t), dts=None, duration=dur,
                         is_key=bool(t.key[k]))

    def _close(self):
        if self._held:
            self.being.release(self._held)
            self._held = 0
        self._tracks = {}
        self._order = []
