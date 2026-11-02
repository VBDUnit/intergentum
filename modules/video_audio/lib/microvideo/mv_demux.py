# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""microvideo: распаковщики. База Demuxer и сырой поток H.264 (Annex B).

Распаковщик не знает кодеков — отдаёт дорожки, пакеты с временем и байты
конфигурации. Единица видео-пакета — единица доступа (один кадр в порядке
декодирования). Группа кадров (GOP) — от ключевого кадра до следующего.
"""
from fractions import Fraction

from . import h264dec as _H
from .mv_part import Part, register_demuxer, DEMUXERS
from .mv_types import (ContainerError, Packet, TrackInfo, FileInfo, VideoFormat)


class Demuxer(Part):
    """База распаковщиков. Общее: выбор по сигнатуре байт, индекс ключевых
    кадров, группы кадров, недоверенные размеры."""
    container = "?"

    @classmethod
    def probe(cls, head):
        """Уверенность 0..100, что head — начало моего формата."""
        return 0

    def __init__(self, source, being=None, limits=None, options=None):
        Part.__init__(self, being, limits)
        self.source = source                   # mv_source.Source: чтение по кускам
        self.options = options
        self.tracks = []

    # --- что обязан дать наследник ---
    def packets(self, track, start=0, end=None):
        raise NotImplementedError

    def info(self):
        raise NotImplementedError

    def keyframes(self, track):
        """Ключевые отсчёты ПО КОНТЕЙНЕРУ (номера пакетов). Можно ли с них
        декодировать — решает декодер (Decoder.entry_points): контейнер кодека
        не знает; в MP4 stss отмечает и I-кадры открытой группы."""
        raise NotImplementedError

    def packet_times(self, track):
        """Время показа каждого пакета в порядке декодирования (список Fraction)
        или None, если контейнер его не знает (сырой поток: номер x длительность)."""
        return None

    def presentation_window(self, track):
        """[начало, конец) показа: кадры вне окна декодируются, но не показываются
        (MP4 edit list). По умолчанию — всё."""
        return (None, None)

    def packet_count(self, track):
        raise NotImplementedError


def open_demuxer(source, being=None, limits=None, options=None):
    """Распаковщик по сигнатуре первых байт — не по расширению."""
    head = bytes(source.read(0, min(4096, source.size), "probe"))
    best, score = None, 0
    for cls in DEMUXERS:
        s = cls.probe(head)
        if s > score:
            best, score = cls, s
    if best is None:
        raise ContainerError("unrecognised format (first bytes: %s)" % head[:12].hex())
    return best(source, being=being, limits=limits, options=options)


# ═══ СЫРОЙ H.264 (Annex B) ════════════════════════════════════════════════════
_VCL = (1, 5)
_AU_START = (6, 7, 8, 9, 14, 15, 16, 17, 18)   # 7.4.1.2.3: начинают новую единицу


@register_demuxer
class AnnexBDemuxer(Demuxer):
    """Сырой поток H.264: одна видеодорожка. Времени показа в потоке нет —
    его знает лишь декодер (порядок показа); частота — из VUI, иначе 25."""
    container = "h264"
    DEFAULT_FPS = Fraction(25)

    @classmethod
    def probe(cls, head):
        i = 0 if head[:3] == b"\x00\x00\x01" else (1 if head[:4] == b"\x00\x00\x00\x01" else -1)
        if i < 0 or len(head) < i + 4:
            return 0
        t = head[i + 3] & 0x1F
        return 60 if t in (1, 5, 6, 7, 8, 9) else 10

    def __init__(self, source, being=None, limits=None, options=None):
        Demuxer.__init__(self, source, being, limits, options)
        self._call("demux-annexb-open")
        # Сырой поток сканируется ЦЕЛИКОМ (границы кадров есть только в нём
        # самом) — значит и лежит в памяти целиком: кортизол ДО чтения.
        self._held = source.size
        self.being.charge(self._held, "annexb-stream")
        d = source.read(0, source.size, "annexb-read")
        if isinstance(d, memoryview):
            # байты в памяти отдаются видом без копии; поиску нужен сам объект
            whole = isinstance(d.obj, (bytes, bytearray)) and len(d.obj) == len(d)
            d = d.obj if whole else bytes(d)
        self.data = d
        self._scan()

    # --- разбор ---
    def _scan(self):
        """Один проход: NAL -> единицы доступа. Байты — атомы, пачкой."""
        d = self.data
        n = len(d)
        self.being.tax(n, self.limits.byte_tax, "annexb-demux")
        nals = []                          # (начало стартового кода, начало NAL, тип, первый_mb==0)
        i = 0
        find = d.find
        while True:
            j = find(b"\x00\x00\x01", i)
            if j < 0 or j + 3 >= n:
                break
            sc = j - 1 if j > 0 and d[j - 1] == 0 else j
            t = d[j + 3] & 0x1F
            first = t in _VCL and j + 4 < n and (d[j + 4] & 0x80) != 0
            nals.append((sc, j + 3, t, first))
            i = j + 3
        aus = []                           # (начало, конец, ключевой)
        cur, has_vcl, key = None, False, False
        sps_nal = pps_nal = None
        for k, (sc, s, t, first) in enumerate(nals):
            end = nals[k + 1][0] if k + 1 < len(nals) else n
            if t == 7 and sps_nal is None:
                sps_nal = (s, end)
            if t == 8 and pps_nal is None:
                pps_nal = (s, end)
            new = has_vcl and (t in _AU_START or (t in _VCL and first))
            if cur is None or new:
                if cur is not None:
                    aus.append((cur, sc, key))
                cur, has_vcl, key = sc, False, False
            if t in _VCL:
                has_vcl = True
                key = key or t == 5
        if cur is not None and has_vcl:
            aus.append((cur, n, key))
        # Первая единица обязана быть ключевой: до первого IDR кадры не
        # восстановить — отбрасываются с пометкой в extra.
        first_key = next((k for k, a in enumerate(aus) if a[2]), None)
        if first_key is None:
            raise ContainerError("the stream has no key frame (IDR)")
        self._dropped = first_key
        self._aus = aus[first_key:]
        if sps_nal is None:
            raise ContainerError("the stream has no SPS")
        self._sps = self._parse_sps(sps_nal)
        self._config = bytes(d[sps_nal[0] - 3:sps_nal[1]]) + (
            bytes(d[pps_nal[0] - 3:pps_nal[1]]) if pps_nal else b"")
        self._keys = [k for k, a in enumerate(self._aus) if a[2]]
        sps = self._sps
        fps = Fraction(sps.fps_num, sps.fps_den) if sps.fps_num and sps.fps_den else self.DEFAULT_FPS
        cx, cy = sps.crop_units
        w = sps.coded_width - cx * (sps.crop_left + sps.crop_right)
        h = sps.coded_height - cy * (sps.crop_top + sps.crop_bottom)
        matrix, matrix_source = _H.matrix_of(sps, getattr(self.options, "matrix", "auto"))
        vf = VideoFormat(
            fps=fps, width=w, height=h,
            sar=Fraction(sps.sar_w, sps.sar_h) if sps.sar_w and sps.sar_h else None,
            matrix=matrix, matrix_source=matrix_source,
            full_range=sps.full_range == 1, bit_depth=sps.bit_depth_luma,
            chroma={1: "420", 2: "422", 3: "444", 0: "400"}.get(sps.chroma_format_idc, "?"))
        self._fmt = vf
        self.tracks = [TrackInfo(0, "video", "h264", self._config, vf, default=True,
                                 extra={"fps_from": "vui" if sps.fps_num else "default"})]

    def _parse_sps(self, span):
        s, e = span
        raw = bytes(self.data[s:e])
        nal = _H.Nal((raw[0] >> 5) & 3, raw[0] & 0x1F, raw[1:])
        return _H.parse_sps(nal.rbsp(self.being), self.being, self.limits)

    # --- ответы ---
    def info(self):
        self._call("demux-info")
        n = len(self._aus)
        return FileInfo(self.container, n * self._fmt.frame_duration, self.tracks,
                        frame_count=n, extra={"dropped_before_first_idr": self._dropped})

    def packet_count(self, track=0):
        return len(self._aus)

    def keyframes(self, track=0):
        return self._keys

    def _close(self):
        self.data = None
        if getattr(self, "_held", 0):
            self.being.release(self._held)
            self._held = 0

    def packets(self, track=0, start=0, end=None):
        """Единицы доступа в порядке декодирования. Время показа не известно
        (сырой поток) — pts = None; dts — порядковый номер во времени."""
        self._call("demux-packets")
        mv = memoryview(self.data)
        fd = self._fmt.frame_duration
        for k in range(start, len(self._aus) if end is None else end):
            s, e, key = self._aus[k]
            yield Packet(0, mv[s:e], pts=None, dts=k * fd, duration=fd, is_key=key)
