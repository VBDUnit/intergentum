# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""microvideo: распаковщик MP4 / MOV (ISO BMFF и QuickTime — одно дерево боксов).

Устройство
----------
* Боксы: заголовок (размер 32/64 бита, 0 = «до конца родителя»); спуск только в
  нужные контейнеры.
* Таблицы отсчётов (stts, ctts, stsc, stsz/stz2, stco/co64, stss) -> плоские
  массивы на отсчёт: смещение, размер, время декодирования, смещение показа,
  ключевой ли.
* Фрагменты (moof / traf / tfhd / tfdt / trun) с умолчаниями trex / tfhd.
* Edit list: сдвиг начала показа (типично — задержка из-за B-кадров) и пустая
  правка в начале.
* Коды кодеков -> наши — одна таблица. Кадрирование, цвет и прочее
  уточняет декодер из своей конфигурации (распаковщик кодеков не знает).

Защита
--------------
* каждый бокс — операция (пол-в-единицу, упорство); вложенность — экспонента от
  глубины с ОДНИМ общим счётчиком: meta/udta вкладываются как угодно;
* всё заявленное — недоверенное: размеры боксов проверяет источник
  (чтение за конец — MalformedError), счётчики записей обязаны влезать в бокс;
* кортизол ДО построения массивов — по заявленному числу отсчётов;
* таблицы сверяются друг с другом: stts, stsc и stsz обязаны описывать одно
  число отсчётов — иначе файл лжёт;
* разбор — пачками через array, а не циклом по записям на Python.
"""
import array
import struct
from fractions import Fraction

from .mv_demux import Demuxer
from .mv_part import register_demuxer
from .mv_types import (ContainerError, MalformedError, UnsupportedError, Packet,
                      TrackInfo, FileInfo, VideoFormat, AudioFormat, SubtitleFormat)

# Порядок байтов машины — по самим данным: таблицы MP4 хранятся старшим байтом вперёд.
_LITTLE = array.array("H", [1]).tobytes()[0] == 1

_CONTAINERS = {b"moov", b"trak", b"mdia", b"minf", b"stbl", b"edts", b"mvex",
               b"moof", b"traf", b"dinf"}
_TOP = {b"ftyp", b"moov", b"mdat", b"free", b"skip", b"wide", b"pnot", b"moof",
        b"styp", b"sidx", b"mfra", b"uuid", b"meta", b"pdin"}

# Коды кодеков контейнера -> наши. Единственное место, где распаковщик
# знает о кодеках — и то только по имени.
_CODECS = {
    b"avc1": "h264", b"avc3": "h264", b"hvc1": "hevc", b"hev1": "hevc",
    b"vp08": "vp8", b"vp09": "vp9", b"av01": "av1", b"mp4v": "mpeg4",
    b"jpeg": "mjpeg", b"mjpa": "mjpeg", b"apch": "prores", b"apcn": "prores",
    b"fLaC": "flac", b"Opus": "opus", b"ac-3": "ac3", b"ec-3": "eac3",
    b"alac": "alac", b"sowt": "pcm", b"twos": "pcm", b"lpcm": "pcm", b"ipcm": "pcm",
    b"in24": "pcm", b"in32": "pcm", b"fl32": "pcm", b"fl64": "pcm", b"raw ": "pcm",
    b".mp3": "mp3", b"tx3g": "tx3g", b"wvtt": "webvtt", b"stpp": "ttml", b"c608": "cea608",
}
_ESDS_OTI = {0x40: "aac", 0x66: "aac", 0x67: "aac", 0x68: "aac", 0x69: "mp3", 0x6B: "mp3"}
_HANDLERS = {b"vide": "video", b"soun": "audio", b"subt": "subtitle", b"text": "subtitle",
             b"sbtl": "subtitle", b"clcp": "subtitle"}

# Авария разбора на НЕДОВЕРЕННОМ входе (короткий бокс: struct.error; кривой
# дескриптор: IndexError; таблица не кратна записи: ValueError) — это битый файл,
# а не баг библиотеки: на границе распаковщика — MalformedError с причиной.
_PARSE_FAULTS = (struct.error, IndexError, ValueError, OverflowError, KeyError)


def _malformed(e):
    return MalformedError("MP4: corrupt structure (%s: %s)" % (type(e).__name__, e))


_DEPTH_FREE = 12        # честная вложенность MP4 ~8 (moov/trak/mdia/minf/stbl/stsd/avc1/avcC)
_DEPTH_BASE = 2.0       # экспонента от глубины; ~40 уровней — смерть
_SAMPLE_BYTES = 40      # память на отсчёт в массивах (грубо, в сторону опасности)


def _handler_name(raw):
    """Имя обработчика из hdlr: строка с нулём в конце (ISO) или со счётчиком
    длины впереди (QuickTime). Пустое — None."""
    if raw and raw[0] == len(raw) - 1 and raw[0]:
        raw = raw[1:]                              # QuickTime: паскаль-строка
    name = raw.split(b"\x00", 1)[0].decode("utf-8", "replace").strip()
    return name or None


class _Track:
    """Сырые таблицы дорожки и плоские массивы на отсчёт."""

    def __init__(self):
        self.id = 0
        self.handler = b""
        self.handler_name = None
        self.timescale = 1
        self.duration = 0
        self.language = None
        self.width = self.height = 0
        self.fourcc = b""
        self.entry = None           # (payload stsd-записи, смещение детей)
        self.config = b""
        self.extra = {}
        self.audio = None           # (каналы, частота, разрядность)
        self.stts = self.ctts = self.stsc = self.stss = None
        self.sizes = None
        self.chunks = None
        self.ctts_signed = False
        self.edits = []
        # плоские массивы
        self.off = self.size = self.dts = self.cto = None
        self.sync = None
        self.frag = False


@register_demuxer
class Mp4Demuxer(Demuxer):
    container = "mp4"

    @classmethod
    def probe(cls, head):
        if len(head) >= 8 and head[4:8] in _TOP:
            return 90 if head[4:8] in (b"ftyp", b"moov", b"styp") else 60
        return 0

    def __init__(self, source, being=None, limits=None, options=None):
        Demuxer.__init__(self, source, being, limits, options)
        self._call("demux-mp4-open")
        self._movie_ts = 1
        self._movie_dur = 0
        self._brand = b""
        self._minor = None
        self._compat = []
        self._tracks = {}               # id -> _Track
        self._order = []
        self._trex = {}                 # id -> (duration, size, flags) по умолчанию
        self._held = 0                  # кортизол за массивы отсчётов
        self._fragments = 0
        self._truncated = False         # файл оборван (последний mdat короче заявленного)
        try:
            self._walk(0, source.size, 0, None)
        except _PARSE_FAULTS as e:
            raise _malformed(e) from e
        if not self._order:
            raise ContainerError("MP4: no tracks (moov/trak not found)")
        for t in self._order:
            if not t.frag:
                self._flatten(t)
            self._present(t)
        self.container = "mov" if self._brand == b"qt  " else "mp4"
        self.tracks = [self._trackinfo(i, t) for i, t in enumerate(self._order)]

    # ── обход боксов ──────────────────────────────────────────────────────
    def _box_header(self, off, end):
        if end - off < 8:
            raise MalformedError("MP4: truncated box header at %d" % off)
        size, typ = struct.unpack(">I4s", self.source.read(off, 8, "mp4-box"))
        hdr = 8
        if size == 1:
            if end - off < 16:
                raise MalformedError("MP4: truncated 64-bit size at %d" % off)
            size = struct.unpack(">Q", self.source.read(off + 8, 8, "mp4-box64"))[0]
            hdr = 16
        elif size == 0:
            size = end - off                            # до конца родителя
        self.being.fear_bits(size, where="mp4-box-size")   # биты до арифметики
        if typ == b"mdat" and off + size > end and end == self.source.size and size >= hdr:
            # Оборванная запись (OBS, камеры): mdat заранее объявил размер больше,
            # чем успело записаться. Это обрезанный ХВОСТ, а не ложь о структуре:
            # читаем, что есть (как ffmpeg); отсчёты за концом отбросит trun.
            self._truncated = True
            size = end - off
        if size < hdr or off + size > end:
            raise MalformedError("MP4: box %r of size %d does not fit its parent (%d..%d)"
                                 % (typ, size, off, end))
        return typ, hdr, size

    def _enter(self, depth, where):
        """Каждый бокс — операция; глубина — экспонента, один общий счётчик."""
        cost = _DEPTH_BASE ** (depth - _DEPTH_FREE) if depth > _DEPTH_FREE else 1.0
        self.being.touch(where, cost)

    def _walk(self, off, end, depth, trak):
        while off < end:
            typ, hdr, size = self._box_header(off, end)
            self._enter(depth, "mp4-box")
            body, bend = off + hdr, off + size
            if typ == b"ftyp" and depth == 0:
                p = self._payload(body, bend, "ftyp")
                self._brand = p[:4]
                if len(p) >= 8:
                    self._minor = struct.unpack_from(">I", p, 4)[0]
                self._compat = [p[k:k + 4].decode("latin-1")
                                for k in range(8, len(p) - 3, 4)]
            elif typ == b"trak":
                t = _Track()
                self._walk(body, bend, depth + 1, t)
                if t.id in self._tracks:
                    raise MalformedError("MP4: track %d declared twice" % t.id)
                self._tracks[t.id] = t
                self._order.append(t)
            elif typ == b"moof":
                self._fragments += 1
                self._moof(off, body, bend, depth + 1)
            elif typ in _CONTAINERS:
                self._walk(body, bend, depth + 1, trak)
            else:
                self._leaf(typ, body, bend, depth, trak)
            off = bend

    def _payload(self, body, bend, where):
        """Тело листового бокса. Таблицы бывают по мегабайтам — кортизол на время
        разбора (транзитная память)."""
        return bytes(self.source.read(body, bend - body, where))

    def _leaf(self, typ, body, bend, depth, t):
        if typ == b"mvhd":
            p = self._payload(body, bend, "mvhd")
            if p[:1] == b"\x01":
                self._movie_ts, self._movie_dur = struct.unpack_from(">IQ", p, 20)
            else:
                self._movie_ts, self._movie_dur = struct.unpack_from(">II", p, 12)
            self._movie_ts = self._movie_ts or 1
        elif typ == b"trex":
            p = self._payload(body, bend, "trex")
            tid, _desc, dur, size, flags = struct.unpack_from(">IIIII", p, 4)
            self._trex[tid] = (dur, size, flags)
        elif t is None:
            return
        elif typ == b"tkhd":
            p = self._payload(body, bend, "tkhd")
            t.id = struct.unpack_from(">I", p, 20 if p[:1] == b"\x01" else 12)[0]
            w, h = struct.unpack_from(">II", p, len(p) - 8)
            t.width, t.height = w >> 16, h >> 16
        elif typ == b"mdhd":
            p = self._payload(body, bend, "mdhd")
            if p[:1] == b"\x01":
                t.timescale, t.duration = struct.unpack_from(">IQ", p, 20)
                lang = struct.unpack_from(">H", p, 32)[0]
            else:
                t.timescale, t.duration = struct.unpack_from(">II", p, 12)
                lang = struct.unpack_from(">H", p, 20)[0]
            if not t.timescale:
                raise MalformedError("MP4: zero track timescale")
            if lang and lang < 0x8000:
                t.language = "".join(chr(((lang >> s) & 31) + 0x60) for s in (10, 5, 0))
        elif typ == b"hdlr":
            p = self._payload(body, bend, "hdlr")
            # QuickTime: второй hdlr в minf — обработчик ДАННЫХ (dhlr/alis); он не
            # тип дорожки и не должен перезаписать первый (иначе видео — не видео).
            if p[4:8] != b"dhlr" and not t.handler:
                t.handler = p[8:12]
                t.handler_name = _handler_name(p[24:])
        elif typ == b"stsd":
            self._stsd(body, bend, depth, t)
        elif typ in (b"stts", b"ctts", b"stsc", b"stss", b"stco", b"co64", b"stsz", b"stz2"):
            self._table(typ, body, bend, t)
        elif typ == b"elst":
            self._elst(body, bend, t)

    # ── описание кодека ────────────────────────────────────────────────────
    def _stsd(self, body, bend, depth, t):
        p = self._payload(body, bend, "stsd")
        n = struct.unpack_from(">I", p, 4)[0]
        if n < 1 or len(p) < 16:
            raise MalformedError("MP4: empty stsd")
        esize, fourcc = struct.unpack_from(">I4s", p, 8)
        if esize < 16 or 8 + esize > len(p):
            raise MalformedError("MP4: stsd entry of size %d does not fit" % esize)
        t.fourcc = fourcc
        e = p[8:8 + esize]
        kind = _HANDLERS.get(t.handler)
        if kind == "video" and len(e) >= 86:
            t.width, t.height = struct.unpack_from(">HH", e, 32)
            self._children(e, 86, depth + 1, t)
        elif kind == "audio" and len(e) >= 36:
            ver = struct.unpack_from(">H", e, 16)[0]
            ch, bits = struct.unpack_from(">HH", e, 24)
            rate = struct.unpack_from(">I", e, 32)[0] >> 16
            # Дополнительные поля версий 1/2 — правило QUICKTIME. В ISO MP4 у версии
            # 1 их нет (OBS пишет v1 в обычном MP4 — esds сразу на 36; иначе кодек
            # звука не распознавался). Без ftyp — старый QuickTime.
            quicktime = self._brand in (b"qt  ", b"")
            skip = {0: 36, 1: 52, 2: 72}.get(ver, 36) if quicktime else 36
            if quicktime and ver == 2 and len(e) >= 72:
                rate = int(struct.unpack_from(">d", e, 40)[0])
                ch = struct.unpack_from(">I", e, 48)[0]
            t.audio = (ch, rate, bits)
            self._children(e, skip, depth + 1, t)

    def _children(self, e, start, depth, t):
        """Дочерние боксы записи stsd (avcC, esds, pasp, colr...)."""
        off = start
        while off + 8 <= len(e):
            self._enter(depth, "mp4-entry-box")
            size, typ = struct.unpack_from(">I4s", e, off)
            if size < 8 or off + size > len(e):
                break                                     # хвостовое выравнивание QuickTime
            payload = e[off + 8:off + size]
            if typ == b"avcC":
                t.config = payload
                if len(payload) >= 5:
                    t.extra["nal_length_size"] = (payload[4] & 3) + 1
            elif typ in (b"hvcC", b"av1C", b"vpcC", b"dfLa", b"dOps"):
                t.config = payload
            elif typ == b"esds":
                self._esds(payload, t)
            elif typ == b"pasp" and len(payload) >= 8:
                h, v = struct.unpack_from(">II", payload, 0)
                if h and v:
                    t.extra["sar"] = Fraction(h, v)
            elif typ == b"wave":                          # QuickTime: esds внутри wave
                self._children(payload, 0, depth + 1, t)
            off += size

    def _esds(self, p, t):
        """ES_Descriptor -> тип кодека и DecoderSpecificInfo (AudioSpecificConfig)."""
        i = 4
        oti = None
        while i < len(p):
            tag = p[i]; i += 1
            ln = 0
            for _ in range(4):                            # длина — до 4 байт по 7 бит
                if i >= len(p):
                    return
                b = p[i]; i += 1
                ln = (ln << 7) | (b & 0x7F)
                if not b & 0x80:
                    break
            if tag == 3:                                  # ES_Descriptor
                flags = p[i + 2] if i + 2 < len(p) else 0
                i += 3 + (2 if flags & 0x80 else 0) + (2 if flags & 0x20 else 0)
                if flags & 0x40 and i < len(p):
                    i += 1 + p[i]
                continue
            if tag == 4:                                  # DecoderConfigDescriptor
                oti = p[i] if i < len(p) else None
                i += 13
                continue
            if tag == 5:                                  # DecoderSpecificInfo
                t.config = p[i:i + ln]
            i += ln
        if oti is not None:
            t.extra["esds_oti"] = oti

    # ── таблицы отсчётов ───────────────────────────────────────────────────
    def _entries(self, p, off, n, width, where):
        """n записей по width байт с off: заявленное обязано влезть в бокс."""
        self.being.fear_bits(n, where=where)
        if off + n * width > len(p):
            raise MalformedError("MP4: %s declares %d entries, the box has room for %d"
                                 % (where, n, (len(p) - off) // max(width, 1)))
        self.being.tax(n, self.limits.byte_tax * width, where)     # пачкой
        a = array.array("I")
        a.frombytes(p[off:off + n * width])
        if _LITTLE:
            a.byteswap()
        return a

    def _table(self, typ, body, bend, t):
        p = self._payload(body, bend, typ.decode())
        ver = p[0] if p else 0
        if typ == b"stsz":
            fixed, n = struct.unpack_from(">II", p, 4)
            self.being.fear_bits(n, where="stsz")
            if fixed:
                self._fear_samples(n)
                t.sizes = array.array("I", [fixed]) * n
            else:
                t.sizes = self._entries(p, 12, n, 4, "stsz")
            return
        if typ == b"stz2":
            fsize = p[7]
            n = struct.unpack_from(">I", p, 8)[0]
            if fsize != 16:
                raise UnsupportedError("MP4: stz2 with a %d-bit field" % fsize)
            self.being.fear_bits(n, where="stz2")
            if 12 + 2 * n > len(p):
                raise MalformedError("MP4: stz2 declares more than fits")
            a = array.array("H")
            a.frombytes(p[12:12 + 2 * n])
            if _LITTLE:
                a.byteswap()
            t.sizes = array.array("I", a)
            return
        n = struct.unpack_from(">I", p, 4)[0]
        if typ == b"stts":
            t.stts = self._entries(p, 8, n, 8, "stts")
        elif typ == b"ctts":
            t.ctts = self._entries(p, 8, n, 8, "ctts")
            t.ctts_signed = ver == 1
        elif typ == b"stsc":
            t.stsc = self._entries(p, 8, n, 12, "stsc")
        elif typ == b"stss":
            t.stss = self._entries(p, 8, n, 4, "stss")
        elif typ == b"stco":
            t.chunks = [int(x) for x in self._entries(p, 8, n, 4, "stco")]
        elif typ == b"co64":
            a = self._entries(p, 8, 2 * n, 4, "co64")
            t.chunks = [(a[2 * i] << 32) | a[2 * i + 1] for i in range(n)]

    def _elst(self, body, bend, t):
        p = self._payload(body, bend, "elst")
        ver = p[0]
        n = struct.unpack_from(">I", p, 4)[0]
        w = 20 if ver == 1 else 12
        self.being.fear_bits(n, where="elst")
        if 8 + n * w > len(p):
            raise MalformedError("MP4: elst declares more than fits")
        self.being.tax(n, self.limits.byte_tax * w, "elst")
        for i in range(n):
            if ver == 1:
                dur, mt = struct.unpack_from(">Qq", p, 8 + i * w)
            else:
                dur, mt = struct.unpack_from(">Ii", p, 8 + i * w)
            t.edits.append((dur, mt))

    def _fear_samples(self, n):
        """Кортизол ДО построения массивов — по ЗАЯВЛЕННОМУ числу отсчётов."""
        nb = int(n) * _SAMPLE_BYTES
        self.being.charge(nb, "mp4-sample-tables")
        self._held += nb

    def _flatten(self, t):
        """Таблицы -> плоские массивы на отсчёт. Суммы сверяются: stts, stsc и
        stsz обязаны описывать одно число отсчётов — иначе файл лжёт."""
        if t.sizes is None or t.stts is None or t.stsc is None or t.chunks is None:
            if _HANDLERS.get(t.handler) is None:
                return
            raise MalformedError("MP4: track %d lacks a required sample table" % t.id)
        n = len(t.sizes)
        self._fear_samples(n)
        # развёртка — ровный цикл известного размера: вес целиком наперёд
        self.being.tax(n, self.limits.byte_tax * 16, "mp4-flatten")
        # stts: (число, длительность) -> время декодирования
        dts = array.array("q")
        total = 0
        cur = 0
        s = t.stts
        for i in range(0, len(s), 2):
            cnt, delta = s[i], s[i + 1]
            total += cnt
            if total > n:
                raise MalformedError("MP4: stts describes more samples (%d) than stsz (%d)" % (total, n))
            dts.extend(range(cur, cur + cnt * delta, delta) if delta else [cur] * cnt)
            cur += cnt * delta
        if total != n:
            raise MalformedError("MP4: stts describes %d samples, stsz %d" % (total, n))
        # ctts: смещение показа
        cto = array.array("q", bytes(8 * n))
        if t.ctts is not None:
            c = t.ctts
            k = 0
            for i in range(0, len(c), 2):
                cnt, v = c[i], c[i + 1]
                # Знаковое ВСЕГДА, и в версии 0: QuickTime пишет отрицательные
                # смещения в ctts v0 (-5999 иначе читается как 4294961297 —
                # кадры «на полдня вперёд»). ffmpeg
                # читает знаково; беззнаковое >= 2^31 при 90 кГц — больше 6 ч
                # смещения, в реальном файле не бывает.
                if v >= 1 << 31:
                    v -= 1 << 32
                if k + cnt > n:
                    raise MalformedError("MP4: ctts describes more samples than exist")
                for j in range(k, k + cnt):
                    cto[j] = v
                k += cnt
        # stsc + stco: смещения отсчётов
        off = array.array("q", bytes(8 * n))
        sc = t.stsc
        runs = [(sc[i], sc[i + 1]) for i in range(0, len(sc), 3)]
        nchunks = len(t.chunks)
        k = 0
        for r, (first, per) in enumerate(runs):
            last = runs[r + 1][0] - 1 if r + 1 < len(runs) else nchunks
            if first < 1 or last > nchunks or first > last + 1:
                raise MalformedError("MP4: stsc refers to a chunk outside stco")
            for ch in range(first - 1, last):
                if k + per > n:
                    raise MalformedError("MP4: stsc assigns more samples than stsz has")
                o = t.chunks[ch]
                for j in range(k, k + per):
                    off[j] = o
                    o += t.sizes[j]
                k += per
        if k != n:
            raise MalformedError("MP4: stsc assigns %d samples, stsz %d" % (k, n))
        sync = bytearray(n) if t.stss is not None else bytearray(b"\x01") * n
        if t.stss is not None:
            for x in t.stss:
                if not 1 <= x <= n:
                    raise MalformedError("MP4: stss refers to sample %d outside 1..%d" % (x, n))
                sync[x - 1] = 1
        t.off, t.size, t.dts, t.cto, t.sync = off, array.array("I", t.sizes), dts, cto, sync
        t._next_dts = cur
        t.stts = t.ctts = t.stsc = t.stss = t.chunks = t.sizes = None

    # ── фрагменты ─────────────────────────────────────────────────────────
    def _moof(self, moof_off, body, bend, depth):
        off = body
        while off < bend:
            typ, hdr, size = self._box_header(off, bend)
            self._enter(depth, "mp4-frag-box")
            if typ == b"traf":
                self._traf(moof_off, off + hdr, off + size, depth + 1)
            off += size

    def _traf(self, moof_off, body, bend, depth):
        tid = None
        base = moof_off
        dflt = [0, 0, 0]
        tfdt = None
        truns = []
        off = body
        while off < bend:
            typ, hdr, size = self._box_header(off, bend)
            self._enter(depth, "mp4-traf-box")
            p = None
            if typ in (b"tfhd", b"tfdt", b"trun"):
                p = self._payload(off + hdr, off + size, typ.decode())
            if typ == b"tfhd":
                fl = struct.unpack_from(">I", p, 0)[0] & 0xFFFFFF
                tid = struct.unpack_from(">I", p, 4)[0]
                d = self._trex.get(tid, (0, 0, 0))
                dflt = [d[0], d[1], d[2]]
                i = 8
                if fl & 0x1:
                    base = struct.unpack_from(">Q", p, i)[0]; i += 8
                if fl & 0x2:
                    i += 4
                if fl & 0x8:
                    dflt[0] = struct.unpack_from(">I", p, i)[0]; i += 4
                if fl & 0x10:
                    dflt[1] = struct.unpack_from(">I", p, i)[0]; i += 4
                if fl & 0x20:
                    dflt[2] = struct.unpack_from(">I", p, i)[0]; i += 4
            elif typ == b"tfdt":
                tfdt = struct.unpack_from(">Q" if p[0] == 1 else ">I", p, 4)[0]
            elif typ == b"trun":
                truns.append(p)
            off += size
        t = self._tracks.get(tid)
        if t is None:
            raise MalformedError("MP4: fragment for unknown track %r" % tid)
        if not t.frag:
            t.frag = True
            t.off, t.size, t.dts = array.array("q"), array.array("I"), array.array("q")
            t.cto, t.sync = array.array("q"), bytearray()
            t._next_dts = 0
        cur = tfdt if tfdt is not None else t._next_dts
        data_off = base
        for p in truns:
            fl = struct.unpack_from(">I", p, 0)[0] & 0xFFFFFF
            n = struct.unpack_from(">I", p, 4)[0]
            i = 8
            if fl & 0x1:
                data_off = base + struct.unpack_from(">i", p, i)[0]; i += 4
            first_flags = None
            if fl & 0x4:
                first_flags = struct.unpack_from(">I", p, i)[0]; i += 4
            per = 4 * bin(fl & 0xF00).count("1")
            self.being.fear_bits(n, where="trun")
            if i + n * per > len(p):
                raise MalformedError("MP4: trun declares %d samples, the box has less room" % n)
            self._fear_samples(n)
            self.being.tax(n, self.limits.byte_tax * max(per, 1), "trun")
            for k in range(n):
                dur, size, flags, cto = dflt[0], dflt[1], dflt[2], 0
                if fl & 0x100:
                    dur = struct.unpack_from(">I", p, i)[0]; i += 4
                if fl & 0x200:
                    size = struct.unpack_from(">I", p, i)[0]; i += 4
                if fl & 0x400:
                    flags = struct.unpack_from(">I", p, i)[0]; i += 4
                elif k == 0 and first_flags is not None:
                    flags = first_flags
                if fl & 0x800:
                    cto = struct.unpack_from(">i", p, i)[0]; i += 4
                if data_off + size > self.source.size:
                    # данные отсчёта не успели записаться (оборванная запись):
                    # дорожка на этом кончается
                    self._truncated = True
                    t.extra["truncated"] = "samples past the end of file dropped"
                    break
                t.off.append(data_off); t.size.append(size); t.dts.append(cur)
                t.cto.append(cto)
                t.sync.append(0 if flags & 0x10000 else 1)   # sample_is_non_sync_sample
                data_off += size
                cur += dur
        t._next_dts = cur

    # ── время показа ──────────────────────────────────────────────────────
    def _present(self, t):
        """Сдвиг edit list (типично — задержка B-кадров) и пустая правка в начале.
        Сложные списки правок (несколько непустых) — упрощаются до первой, с
        пометкой в extra: честно, а не молча."""
        if t.dts is None:
            t.shift, t.delay, t.win_end = 0, 0, None
            return
        # Фрагменты с ОТРИЦАТЕЛЬНЫМИ смещениями показа (trun v1): время показа
        # сдвигается на -min(смещение), чтобы показ не шёл раньше декодирования
        # (так ffmpeg; оборванные гибридные записи OBS: trun v1, -1024). У ctts
        # в moov (QuickTime, с cslg) ffmpeg двигает ДЕКОДИРОВАНИЕ, а не показ —
        # там времена показа не трогаются. Сдвиг вычисляется самим, cslg — лишь
        # подсказка.
        if t.frag and len(t.cto):
            low = min(t.cto)
            if low < 0:
                for k in range(len(t.cto)):
                    t.cto[k] -= low
                t.extra["negative_cts_shift"] = -low
        shift, delay, used, seg = 0, 0, 0, 0
        for dur, mt in t.edits:
            if mt == -1:
                if used == 0:
                    delay += dur * t.timescale // self._movie_ts
                continue
            used += 1
            if used == 1:
                shift = mt
                seg = dur * t.timescale // self._movie_ts      # длина правки, в тиках дорожки
        if used > 1:
            t.extra["edit_list"] = "simplified: the first non-empty edit of %d is used" % used
        if _HANDLERS.get(t.handler) == "video" and used:
            # Видео: половину кадра не показать — начало правки выравнивается на
            # первый кадр, начинающийся не раньше него (так делают плееры и
            # ffmpeg: '-ss ... -c copy' ставит начало правки посреди кадра).
            # Набор показанных кадров тот же; сдвигается только время. Звуку это
            # НЕЛЬЗЯ: там правка точна до отсчёта.
            n = len(t.dts)
            self.being.tax(n, self.limits.byte_tax * 8, "edit-align")
            cts_all = [t.dts[k] + t.cto[k] for k in range(n)]
            later = [c for c in cts_all if c >= shift]
            # Выравнивать, ТОЛЬКО если правка режет поток (есть кадры раньше её
            # начала). Если правка начинается раньше всех кадров (OBS: правка «с 0»,
            # первый кадр в 1024) — ничего не сдвигать, первый кадр честно в 1024
            # (так ffmpeg; оборванные гибридные записи OBS).
            cuts = any(c < shift for c in cts_all)
            if later and cuts:
                aligned = min(later)
                if aligned != shift:
                    t.extra["edit_start_aligned"] = "edit start %d -> %d (snapped to a frame)" % (shift, aligned)
                    seg -= aligned - shift if seg else 0
                    shift = aligned
        t.shift, t.delay = shift, delay
        # Окно показа: [delay, delay + длина правки). Кадры вне него декодируются
        # (опорные!), но не показываются — так делают плееры и ffmpeg (обрезка без
        # перекодирования режет по ключевому кадру, лишнее прячет правка).
        t.win_end = delay + seg if seg else None

    def _pts_ticks(self, t, i):
        return t.dts[i] + t.cto[i] - t.shift + t.delay

    # ── ответы ─────────────────────────────────────────────────────────────
    def _trackinfo(self, i, t):
        kind = _HANDLERS.get(t.handler, "data")
        codec = _CODECS.get(t.fourcc)
        if t.fourcc == b"mp4a":
            codec = _ESDS_OTI.get(t.extra.get("esds_oti"), "mp4a")
        codec = codec or t.fourcc.decode("latin-1").strip() or "?"
        n = len(t.dts) if t.dts is not None else 0
        fmt = None
        if kind == "video":
            fps = None
            if n > 1:
                deltas = {t.dts[k + 1] - t.dts[k] for k in range(min(n - 1, 4096))}
                if len(deltas) == 1:
                    d = deltas.pop()
                    fps = Fraction(t.timescale, d) if d else None
            fmt = VideoFormat(fps, t.width, t.height, sar=t.extra.get("sar"))
        elif kind == "audio" and t.audio:
            fmt = AudioFormat(t.audio[0], t.audio[1], "s%d" % t.audio[2])
        elif kind == "subtitle":
            fmt = SubtitleFormat("text", "webvtt" if codec == "webvtt" else None)
        extra = dict(t.extra)
        extra.update({"track_id": t.id, "timescale": t.timescale, "fourcc": t.fourcc.decode("latin-1"),
                      "packets": n})
        if t.handler_name:
            extra["handler_name"] = t.handler_name
        dur = t.duration
        if not dur and n > 1:              # фрагменты: mdhd пуст — по времени отсчётов
            dur = t.dts[n - 1] - t.dts[0] + (t.dts[n - 1] - t.dts[n - 2])
        if n and dur > 0 and t.size is not None:
            # средний битрейт дорожки: байты отсчётов на длительность
            extra["bit_rate"] = sum(t.size) * 8 * t.timescale // dur
        return TrackInfo(i, kind, codec, t.config, fmt, language=t.language,
                         default=(i == 0), extra=extra)

    def info(self):
        self._call("demux-info")
        dur = Fraction(self._movie_dur, self._movie_ts) if self._movie_dur else Fraction(0)
        vt = [k for k, tr in enumerate(self.tracks) if tr.kind == "video"]
        fc = None
        if vt:
            t = self._order[vt[0]]
            fc = len(t.dts) if t.dts is not None else 0
            if not self._movie_dur and fc:
                last = max(self._pts_ticks(t, k) for k in range(fc))
                dur = Fraction(last, t.timescale)
        return FileInfo(self.container, dur, self.tracks, frame_count=fc,
                        extra={"brand": self._brand.decode("latin-1"),
                               "minor_version": self._minor,
                               "compatible_brands": tuple(self._compat),
                               "fragments": self._fragments,
                               "truncated": self._truncated})

    def packet_count(self, track):
        t = self._order[track]
        return len(t.dts) if t.dts is not None else 0

    def keyframes(self, track):
        t = self._order[track]
        return [k for k in range(len(t.sync)) if t.sync[k]] if t.sync is not None else []

    def packet_times(self, track):
        """Время показа каждого пакета (в порядке декодирования), без чтения данных."""
        self._call("packet-times")
        t = self._order[track]
        n = self.packet_count(track)
        self.being.tax(n, self.limits.byte_tax * 8, "packet-times")
        ts = t.timescale
        return [Fraction(self._pts_ticks(t, k), ts) for k in range(n)]

    def presentation_window(self, track):
        """[начало, конец) показа по edit list; конец None — до конца дорожки."""
        t = self._order[track]
        ts = t.timescale
        return (Fraction(t.delay, ts),
                Fraction(t.win_end, ts) if getattr(t, "win_end", None) is not None else None)

    def packets_size(self, track, start, end):
        t = self._order[track]
        return sum(t.size[start:end])

    def packets(self, track, start=0, end=None):
        """Отсчёты в порядке декодирования: данные читаются по смещению."""
        try:
            yield from self._packets(track, start, end)
        except _PARSE_FAULTS as e:
            raise _malformed(e) from e

    def _packets(self, track, start=0, end=None):
        self._call("demux-packets")
        t = self._order[track]
        n = self.packet_count(track)
        end = n if end is None else min(end, n)
        ts = t.timescale
        for k in range(start, end):
            dur = (t.dts[k + 1] if k + 1 < n else t._next_dts) - t.dts[k]
            yield Packet(track, self.source.read(t.off[k], t.size[k], "mp4-sample"),
                         pts=Fraction(self._pts_ticks(t, k), ts),
                         dts=Fraction(t.dts[k] - t.shift + t.delay, ts),
                         duration=Fraction(dur, ts) if dur > 0 else None,
                         is_key=bool(t.sync[k]))

    def _close(self):
        if self._held:
            self.being.release(self._held)
            self._held = 0
        self._tracks = {}
        self._order = []
