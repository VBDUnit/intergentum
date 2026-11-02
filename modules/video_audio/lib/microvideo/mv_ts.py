# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""microvideo: распаковщик MPEG-TS (TS 188, M2TS/MTS 192, 204 с RS-кодом).

Особенности реальных потоков (TS с камер; TS из эфира и стриминга):
* размер пакета — по нескольким синхробайтам ПОДРЯД (0x47 встречается и внутри
  4-байтного префикса M2TS), не по расширению;
* PAT -> PMT (записи PAT с program_number 0 — NIT, пропуск); выбор программы —
  первая с видео; stream_type 0x80..0xFF — только с регистрацией (HDMV и пр.);
* PES: длина 0 — норма для видео; ОДИН кадр на PES (камеры, x264, HLS) — иначе
  честный отказ; PTS 33 бита разворачиваются без ограничения числа оборотов;
* начало ролика — минимум первых PTS по потокам программы (как ffmpeg), время
  кадра — от него (смещение звука к видео сохраняется); сырой PTS — в extra;
* флагу произвольного доступа не верим (у камер его нет): кандидат в ключевые —
  PES, в начале которого SPS или IDR; окончательно решает декодер;
* счётчик непрерывности по каждому PID, TEI — учёт порчи (кадр всё равно идёт в
  декодер, как у ffmpeg по умолчанию);
* зашифрованное (скремблирование, SAMPLE-AES 0xDB) — честный отказ.

Защита: пакеты — атомы, пачкой на прочитанный кусок; куски — операции;
длины секций PSI и заголовков PES обязаны влезть в пакет; массивы индекса растут
порциями со страхом ДО каждой (число кадров заранее неизвестно, правило 5).
"""
import array
from fractions import Fraction

from .mv_demux import Demuxer
from .mv_part import register_demuxer
from .mv_types import (ContainerError, MalformedError, UnsupportedError, Packet,
                      TrackInfo, FileInfo, VideoFormat, AudioFormat, SubtitleFormat)

_CHUNK_BYTES = 1 << 20            # кусок чтения при индексации
_AU_CHUNK = 4096                  # порция роста индекса кадров
_AU_BYTES = 64                    # память на кадр в индексе (грубо, в сторону опасности)
_PSI_MAX = 1021                   # section_length: предел стандарта для PAT/PMT
_HEAD = 4096                      # начало кадра, по которому узнаётся кандидат в ключевые:
                                  # SEI от x264 — сотни байт, и SPS/IDR бывают не в первом пакете
_WRAP = 1 << 33

_VIDEO = {0x1B: "h264", 0x24: "hevc", 0x02: "mpeg2", 0x01: "mpeg1", 0x10: "mpeg4",
          0xDB: "h264"}           # 0xDB — SAMPLE-AES (зашифрованный H.264)
_AUDIO = {0x0F: "aac", 0x11: "aac", 0x03: "mp3", 0x04: "mp2"}
_HDMV_AUDIO = {0x80: "pcm", 0x81: "ac3", 0x82: "dts", 0x83: "truehd", 0x84: "eac3",
               0x85: "dts", 0x86: "dts", 0xA1: "eac3", 0xA2: "dts"}
_HDMV_SUB = {0x90: "pgs", 0x92: "hdmv_text"}
_ATSC = {0x81: "ac3", 0x87: "eac3", 0x86: "scte35"}


def _crc32_mpeg(data):
    crc = 0xFFFFFFFF
    for b in data:
        crc ^= b << 24
        for _ in range(8):
            crc = ((crc << 1) ^ 0x04C11DB7) & 0xFFFFFFFF if crc & 0x80000000 else (crc << 1) & 0xFFFFFFFF
    return crc


def _detect(head):
    """(размер пакета, смещение синхробайта, первое начало) по >=5 синхробайтам подряд."""
    for ps, pre in ((188, 0), (192, 4), (204, 0)):
        for start in range(0, min(ps, max(len(head) - ps * 5, 0) + 1)):
            if all(start + pre + k * ps < len(head) and head[start + pre + k * ps] == 0x47
                   for k in range(5)):
                return ps, pre, start
    return None


class _Au:
    """Индекс кадров видеодорожки (плоские массивы)."""

    def __init__(self):
        self.first = array.array("q")       # номер первого TS-пакета PES
        self.last = array.array("q")        # номер последнего TS-пакета PES
        self.pts = array.array("q")         # развёрнутый PTS (90 кГц)
        self.size = array.array("q")        # байт полезной нагрузки (оценка сверху)
        self.cand = bytearray()             # кандидат в ключевые (SPS/IDR в начале)
        self.corrupt = bytearray()


@register_demuxer
class TsDemuxer(Demuxer):
    container = "ts"

    @classmethod
    def probe(cls, head):
        return 85 if _detect(head) else 0

    def __init__(self, source, being=None, limits=None, options=None):
        Demuxer.__init__(self, source, being, limits, options)
        self._call("demux-ts-open")
        det = _detect(bytes(source.read(0, min(source.size, 65536), "ts-probe")))
        if det is None:
            raise ContainerError("TS: no sync (encrypted HLS segment or not TS)")
        self._ps, self._pre, self._start = det
        self._npk = (source.size - self._start) // self._ps
        self._held = 0
        self._room = 0
        self._programs = {}                  # номер программы -> PID PMT
        self._streams = []                   # (тип, PID, дескрипторы) выбранной программы
        self._pmt_pid = None
        self._vpid = None
        self._au = _Au()
        self._first_pts = {}                 # PID -> первый PTS (для начала ролика)
        self._cc = {}
        self._cc_errors = 0
        self._tei = 0
        self._scrambled = False
        self._sps = self._pps = None
        self.container = "m2ts" if self._ps == 192 else "ts"
        self._index()
        self.tracks = self._make_tracks()

    # ── проход по файлу ───────────────────────────────────────────────────
    def _index(self):
        ps, pre = self._ps, self._pre
        psi = {}                             # PID -> собираемая секция
        cur = None                           # текущий PES видео: [first, pts, size, cand, corrupt]
        last_pts = None
        epoch = 0
        k0 = 0
        while k0 < self._npk:
            n = min(self._npk - k0, max(1, _CHUNK_BYTES // ps))
            buf = bytes(self.source.read(self._start + k0 * ps, n * ps, "ts-index"))
            self.being.touch("ts-chunk")
            self.being.tax(n, self.limits.byte_tax * 4, "ts-packets")   # пачкой
            for j in range(n):
                o = j * ps + pre
                if buf[o] != 0x47:
                    raise MalformedError("TS: sync lost at packet %d" % (k0 + j))
                b1, b2, b3 = buf[o + 1], buf[o + 2], buf[o + 3]
                pid = ((b1 & 0x1F) << 8) | b2
                if pid == 0x1FFF:
                    continue                 # пустой пакет
                if b1 & 0x80:
                    self._tei += 1
                afc = (b3 >> 4) & 3
                if afc & 1:                  # есть полезная нагрузка — счётчик непрерывности
                    cc = b3 & 0xF
                    prev = self._cc.get(pid)
                    if prev is not None and cc != (prev + 1) & 0xF and cc != prev:
                        self._cc_errors += 1
                        if pid == self._vpid and cur is not None:
                            cur[4] = 1
                    self._cc[pid] = cc
                if not afc & 1:
                    continue
                p = o + 4
                if afc & 2:
                    p += 1 + buf[o + 4]
                    if p > o + 188:
                        raise MalformedError("TS: adaptation field past the packet end")
                pusi = b1 & 0x40
                end = o + 188
                if pid == self._vpid:
                    if (b3 >> 6) and not self._scrambled:
                        self._scrambled = True
                    if pusi:
                        if cur is not None:
                            self._close_au(cur, k0 + j - 1)
                        cur = self._open_au(buf, p, end, k0 + j)
                        if cur is not None:
                            if cur[1] is not None:
                                pts = cur[1]
                                if last_pts is not None:          # развёртка 33 бит
                                    while pts + epoch < last_pts - (1 << 32):
                                        epoch += _WRAP
                                cur[1] = pts + epoch
                                last_pts = cur[1]
                    elif cur is not None:
                        cur[2] += end - p
                        if len(cur[5]) < _HEAD:
                            cur[5] += buf[p:end]
                elif pusi and pid in self._pes_pids():
                    self._note_first_pts(pid, buf, p, end)
                elif pid == 0 or pid == self._pmt_pid or (self._pmt_pid is None and pid in self._programs.values()):
                    self._psi(pid, buf, p, end, pusi, psi)
            k0 += n
        if cur is not None:
            self._close_au(cur, self._npk - 1)
        if self._vpid is None and not self._streams:
            raise ContainerError("TS: neither PAT/PMT nor streams found")

    def _pes_pids(self):
        return {s[1] for s in self._streams}

    def _psi(self, pid, buf, p, end, pusi, psi):
        if pusi:
            ptr = buf[p]
            p += 1 + ptr
            if p > end:
                raise MalformedError("TS: section pointer past the packet end")
            psi[pid] = bytearray(buf[p:end])
        elif pid in psi:
            psi[pid] += buf[p:end]
        sec = psi.get(pid)
        if sec is None or len(sec) < 3:
            return
        slen = ((sec[1] & 0x0F) << 8) | sec[2]
        if slen > _PSI_MAX:
            raise MalformedError("TS: section length %d exceeds the limit %d" % (slen, _PSI_MAX))
        if len(sec) < 3 + slen:
            return                                  # секция ещё собирается
        sec = bytes(sec[:3 + slen])
        del psi[pid]
        self.being.tax(len(sec), self.limits.byte_tax, "ts-psi-crc")
        if _crc32_mpeg(sec) != 0:
            return                                  # битая секция — ждём следующую копию
        if sec[0] == 0x00:                          # PAT
            for q in range(8, 3 + slen - 4, 4):
                prog = (sec[q] << 8) | sec[q + 1]
                ppid = ((sec[q + 2] & 0x1F) << 8) | sec[q + 3]
                if prog:
                    self._programs.setdefault(prog, ppid)
        elif sec[0] == 0x02 and self._pmt_pid is None:     # PMT: первая программа с видео
            streams = []
            pil = ((sec[10] & 0x0F) << 8) | sec[11]
            reg = self._registration(sec[12:12 + pil])
            q = 12 + pil
            while q + 5 <= 3 + slen - 4:
                st = sec[q]
                epid = ((sec[q + 1] & 0x1F) << 8) | sec[q + 2]
                el = ((sec[q + 3] & 0x0F) << 8) | sec[q + 4]
                if q + 5 + el > 3 + slen - 4:
                    raise MalformedError("TS: stream descriptors past the PMT end")
                streams.append((st, epid, bytes(sec[q + 5:q + 5 + el]), reg))
                q += 5 + el
            if any(s[0] in _VIDEO for s in streams):
                self._streams = streams
                self._pmt_pid = pid
                v = [s for s in streams if s[0] in _VIDEO][0]
                self._vpid = v[1]

    @staticmethod
    def _registration(desc):
        i = 0
        while i + 2 <= len(desc):
            tag, ln = desc[i], desc[i + 1]
            if tag == 0x05 and ln >= 4:
                return bytes(desc[i + 2:i + 6])
            i += 2 + ln
        return None

    @staticmethod
    def _pes_header(buf, p, end):
        """(PTS или None, начало данных) из заголовка PES."""
        if end - p < 9 or buf[p] != 0 or buf[p + 1] != 0 or buf[p + 2] != 1:
            return None, None
        flags = buf[p + 7]
        hlen = buf[p + 8]
        data = p + 9 + hlen
        if data > end:
            raise MalformedError("TS: PES header longer than the packet")
        pts = None
        if flags & 0x80 and hlen >= 5:
            b = buf[p + 9:p + 14]
            pts = (((b[0] >> 1) & 7) << 30) | (b[1] << 22) | ((b[2] >> 1) << 15) | (b[3] << 7) | (b[4] >> 1)
        return pts, data

    def _note_first_pts(self, pid, buf, p, end):
        if pid in self._first_pts:
            return
        pts, _ = self._pes_header(buf, p, end)
        if pts is not None:
            self._first_pts[pid] = pts

    def _open_au(self, buf, p, end, k):
        pts, data = self._pes_header(buf, p, end)
        if data is None:
            return None
        if self._vpid not in self._first_pts and pts is not None:
            self._first_pts[self._vpid] = pts
        # начало кадра копится до _HEAD байт — кандидат решается при закрытии
        return [k, pts, end - data, 0, 0, bytearray(buf[data:end])]

    def _grab_params(self, seg):
        """Первые SPS и PPS — для формата (размер, цвет) и конфигурации декодера."""
        nals = []
        i = seg.find(b"\x00\x00\x01")
        while i >= 0:
            j = seg.find(b"\x00\x00\x01", i + 3)
            nal = seg[i + 3:j if j >= 0 else len(seg)].rstrip(b"\x00")
            if nal:
                nals.append(nal)
            i = j
        for nal in nals:
            t = nal[0] & 0x1F
            if t == 7 and self._sps is None:
                self._sps = nal
            elif t == 8 and self._pps is None:
                self._pps = nal

    def _candidate(self, head):
        """Кандидат в ключевые: в начале кадра SPS (7) или IDR (5) — до первого
        не-IDR слайса. Первые SPS/PPS запоминаются для формата и конфигурации."""
        seg = bytes(head)
        i = seg.find(b"\x00\x00\x01")
        while 0 <= i < len(seg) - 3:
            t = seg[i + 3] & 0x1F
            if t == 7 and self._sps is None:
                self._grab_params(seg[i:])
            if t in (5, 7):
                return 1
            if t == 1:
                return 0
            i = seg.find(b"\x00\x00\x01", i + 3)
        return 0

    def _close_au(self, cur, last):
        cur[3] = self._candidate(cur[5])
        if self._room == 0:
            nb = _AU_CHUNK * _AU_BYTES
            self.being.charge(nb, "ts-index")           # страх ДО порции
            self.being.touch("ts-index-chunk")
            self._held += nb
            self._room = _AU_CHUNK
        self._room -= 1
        a = self._au
        a.first.append(cur[0])
        a.last.append(last)
        a.pts.append(cur[1] if cur[1] is not None else -1)
        a.size.append(cur[2])
        a.cand.append(cur[3])
        a.corrupt.append(cur[4])

    # ── дорожки ───────────────────────────────────────────────────────────
    def _make_tracks(self):
        out = []
        base = self._base_pts()
        for i, (st, pid, desc, reg) in enumerate(self._streams):
            dreg = self._registration(desc)
            hdmv = reg == b"HDMV" or dreg == b"HDMV" or self._ps == 192
            kind, codec, supported, reason = "data", "0x%02x" % st, True, None
            fmt = None
            extra = {"pid": pid, "stream_type": st}
            if st in _VIDEO:
                kind, codec = "video", _VIDEO[st]
                if st == 0xDB:
                    supported, reason = False, "encrypted (SAMPLE-AES)"
                elif pid == self._vpid and self._scrambled:
                    supported, reason = False, "encrypted (transport scrambling)"
                fmt = VideoFormat(None, 0, 0)
            elif st in _AUDIO:
                kind, codec = "audio", _AUDIO[st]
            elif hdmv and st in _HDMV_AUDIO:
                kind, codec = "audio", _HDMV_AUDIO[st]
            elif hdmv and st in _HDMV_SUB:
                kind, codec = "subtitle", _HDMV_SUB[st]
                fmt = SubtitleFormat("bitmap" if codec == "pgs" else "text")
            elif st in _ATSC and not hdmv:
                codec = _ATSC[st]
                kind = "data" if codec == "scte35" else "audio"
            elif st == 0x06:
                tags = self._desc_tags(desc)
                if 0x6A in tags:
                    kind, codec = "audio", "ac3"
                elif 0x7A in tags:
                    kind, codec = "audio", "eac3"
                elif 0x59 in tags:
                    kind, codec = "subtitle", "dvbsub"
                    fmt = SubtitleFormat("bitmap")
                elif 0x56 in tags:
                    codec = "teletext"
            if kind == "audio" and fmt is None:
                fmt = AudioFormat(0, 0, "?")
            config = b""
            if pid == self._vpid and self._sps is not None:
                config = b"\x00\x00\x00\x01" + self._sps + (
                    b"\x00\x00\x00\x01" + self._pps if self._pps else b"")
            if pid in self._first_pts:
                extra["first_pts_90k"] = self._first_pts[pid]
            if kind in ("audio", "subtitle") and supported:
                extra["status"] = "track found; reading is not supported for this stream type"
            out.append(TrackInfo(i, kind, codec, config, fmt, supported=supported, reason=reason,
                                 language=self._language(desc), default=(pid == self._vpid),
                                 extra=extra))
        return out

    @staticmethod
    def _desc_tags(desc):
        tags, i = set(), 0
        while i + 2 <= len(desc):
            tags.add(desc[i])
            i += 2 + desc[i + 1]
        return tags

    @staticmethod
    def _language(desc):
        i = 0
        while i + 2 <= len(desc):
            if desc[i] == 0x0A and desc[i + 1] >= 3:
                return bytes(desc[i + 2:i + 5]).decode("latin-1", "replace")
            i += 2 + desc[i + 1]
        return None

    def _base_pts(self):
        """Начало ролика — минимум первых PTS по потокам программы (как ffmpeg)."""
        vals = [v for pid, v in self._first_pts.items() if pid in self._pes_pids()]
        return min(vals) if vals else 0

    # ── ответы ────────────────────────────────────────────────────────────
    def _vtrack_index(self):
        for i, (st, pid, _d, _r) in enumerate(self._streams):
            if pid == self._vpid:
                return i
        return None

    def info(self):
        self._call("demux-info")
        n = len(self._au.pts)
        times = self.packet_times(self._vtrack_index()) if n else []
        dur = max(times) if times else Fraction(0)
        return FileInfo(self.container, dur, self.tracks, frame_count=n,
                        extra={"packet_size": self._ps, "programs": len(self._programs),
                               "start_pts_90k": self._base_pts(),
                               "continuity_errors": self._cc_errors,
                               "transport_errors": self._tei})

    def packet_count(self, track):
        return len(self._au.pts) if track == self._vtrack_index() else 0

    def keyframes(self, track):
        a = self._au
        if track != self._vtrack_index():
            return []
        c = [k for k in range(len(a.cand)) if a.cand[k]]
        return c or list(range(len(a.cand)))          # нет подсказок — решит декодер

    def packet_times(self, track):
        self._call("packet-times")
        if track != self._vtrack_index():
            return []
        a = self._au
        base = self._base_pts()
        n = len(a.pts)
        self.being.tax(n, self.limits.byte_tax * 8, "packet-times")
        out = []
        prev = None
        for k in range(n):
            p = a.pts[k]
            if p < 0:                                  # кадр без PTS — от предыдущего
                p = (prev + 3003) if prev is not None else base
            out.append(Fraction(p - base, 90000))
            prev = p
        return out

    def packets_size(self, track, start, end):
        a = self._au
        return sum((a.last[k] - a.first[k] + 1) * self._ps for k in range(start, end))

    def packets(self, track, start=0, end=None):
        self._call("demux-packets")
        if track != self._vtrack_index():
            return
        t = self.tracks[track]
        if not t.supported:
            raise UnsupportedError("TS: %s" % t.reason)
        a = self._au
        n = len(a.pts)
        end = n if end is None else min(end, n)
        times = None
        for k in range(start, end):
            yield Packet(track, self._read_au(k), pts=None, dts=None, duration=None,
                         is_key=bool(a.cand[k]))

    def _read_au(self, k):
        """Кадр — полезная нагрузка пакетов видео PID от first до last, без
        заголовка PES. Один кусок файла на кадр (с чужими PID вперемешку)."""
        a = self._au
        ps, pre = self._ps, self._pre
        f, l = a.first[k], a.last[k]
        buf = bytes(self.source.read(self._start + f * ps, (l - f + 1) * ps, "ts-au"))
        out = []
        first = True
        for j in range(l - f + 1):
            o = j * ps + pre
            b1, b2, b3 = buf[o + 1], buf[o + 2], buf[o + 3]
            if ((b1 & 0x1F) << 8 | b2) != self._vpid or not (b3 >> 4) & 1:
                continue
            p = o + 4
            if (b3 >> 4) & 2:
                p += 1 + buf[o + 4]
            if first:
                _pts, data = self._pes_header(buf, p, o + 188)
                if data is None:
                    raise MalformedError("TS: frame %d does not start with PES" % k)
                p = data
                first = False
            if p < o + 188:
                out.append(buf[p:o + 188])
        return b"".join(out)

    def _close(self):
        if self._held:
            self.being.release(self._held)
            self._held = 0
