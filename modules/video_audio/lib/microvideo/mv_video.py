# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""microvideo: видеодекодеры. База VideoDecoder и H264Decoder.

Единица работы — ГРУППА кадров (от ключевого до ключевого). Это не компромисс:
группа независима (её можно отдать процессу оси A), кэш для шага назад — это
кэш группы, перестановка в порядок показа требует группы целиком, а точная
перемотка всё равно декодирует от ключевого кадра.
"""
import heapq
from fractions import Fraction

from .host import get_host
from . import h264dec as _H
from .mv_part import Part, register_decoder
from .mv_types import (ImageFrame, MalformedError, UnsupportedError, LimitExceededError,
                      DecodeError, panic_from)


def _translate(e):
    """Ошибка h264dec -> ошибка microvideo (одна иерархия для пользователя)."""
    if isinstance(e, (_H.SerotoninBurnout, _H.CortisolBurnout)):
        return panic_from(e)                            # различимо по гормону
    if isinstance(e, _H.LimitExceededError):
        return LimitExceededError(str(e))
    if isinstance(e, _H.UnsupportedError):
        return UnsupportedError(str(e))
    if isinstance(e, _H.MalformedError):
        return MalformedError(str(e))
    return DecodeError("%s: %s" % (type(e).__name__, e))




class Decoder(Part):
    """База всех декодеров: реестр, supports() с причиной, decode/flush/reset."""
    codecs = ()

    @classmethod
    def supports(cls, track):
        return True, None

    def __init__(self, track, options, being=None, limits=None):
        Part.__init__(self, being, limits)
        self.track = track
        self.options = options
        self._pending = []

    # Потоковый вход (пакет за пакетом) — поверх групп: пакеты копятся до
    # следующего ключевого кадра, группа отдаётся целиком в порядке показа.
    def decode(self, packet):
        self._call("decode")
        out = []
        if packet.is_key and self._pending:
            out = self.decode_gop(self._pending)
            self._pending = []
        self._pending.append(packet)
        return out

    def flush(self):
        self._call("flush")
        out = self.decode_gop(self._pending) if self._pending else []
        self._pending = []
        return out

    def reset(self):
        self._call("reset")
        self._pending = []

    def decode_gop(self, packets):
        raise NotImplementedError

    def entry_points(self, demux, track):
        """С каких пакетов можно начать декодирование. По умолчанию — ключевые
        отсчёты контейнера; кодек сужает (H.264: только IDR)."""
        self._call("entry-points")
        return list(demux.keyframes(track))


class VideoDecoder(Decoder):
    """Общее для ЛЮБОГО видеокодека: перестановка в порядок показа и время.

    Кодек отдаёт кадры группы в порядке декодирования с ключом порядка показа
    (для H.264 — POC). Здесь — сортировка и время показа: если пакеты несут pts
    (контейнер), кадрам раздаются ОТСОРТИРОВАННЫЕ pts пакетов группы (набор
    времён показа группы = набор pts её пакетов); иначе pts = None, и время
    ставит сессия по номеру кадра."""

    def _display_order(self, decoded, packets):
        # decoded: [(ключ_порядка, сегмент, ImageFrame)] в порядке декодирования;
        # сегмент растёт на IDR / MMCO 5 — порядок показа внутри сегмента.
        decoded.sort(key=lambda t: (t[1], t[0]))
        frames = [f for _, _, f in decoded]
        pts = [p.pts for p in packets]
        if frames and all(p is not None for p in pts) and len(pts) == len(frames):
            for f, t in zip(frames, sorted(pts)):
                f.pts = t
        return frames


@register_decoder
class H264Decoder(VideoDecoder):
    """H.264. Вход — Annex B (сырой поток, TS) или AVCC (MP4/MOV/MKV: перед
    каждым NAL его длина, SPS/PPS — в avcC). Перевод AVCC -> Annex B — знание
    кодека, поэтому он здесь, а не в распаковщике (распаковщик кодеков не знает)."""
    codecs = ("h264",)

    def __init__(self, track, options, being=None, limits=None):
        VideoDecoder.__init__(self, track, options, being, limits)
        self._nls = int(track.extra.get("nal_length_size", 0) or 0)
        if self._nls:
            if self._nls not in (1, 2, 4):
                raise MalformedError("avcC: NAL length field size %d (must be 1, 2 or 4)" % self._nls)
            try:
                sps, pps, _ls = _H.parse_avcc(bytes(track.config), self.being, self.limits)
            except (_H.H264Error,) as e:
                raise _translate(e) from e
            sc = b"\x00\x00\x00\x01"
            self._config = b"".join(sc + bytes([(n.nal_ref_idc << 5) | n.nal_unit_type]) + bytes(n.ebsp)
                                    for n in list(sps) + list(pps))
            if sps:
                self._refine_format(sps[0])
        else:
            self._config = bytes(track.config)
            # Annex B (TS, сырой поток): SPS лежит в конфигурации дорожки прямо
            # со стартовым кодом — формат уточняется и отсюда.
            cfg = self._config
            i = cfg.find(b"\x00\x00\x01")
            while i >= 0 and i + 3 < len(cfg):
                if cfg[i + 3] & 0x1F == 7:
                    j = cfg.find(b"\x00\x00\x01", i + 3)
                    raw = cfg[i + 3:j if j >= 0 else len(cfg)].rstrip(b"\x00")
                    self._refine_format(_H.Nal((raw[0] >> 5) & 3, raw[0] & 0x1F, raw[1:]))
                    break
                i = cfg.find(b"\x00\x00\x01", i + 3)

    def _refine_format(self, sps_nal):
        """Формат — из SPS кодека: контейнер знает лишь размер кадра (1920x1080),
        а кодируется 1088 с кадрированием; цвет и разрядность — тоже здесь."""
        try:
            sps = _H.parse_sps(sps_nal.rbsp(self.being), self.being, self.limits)
        except _H.H264Error as e:
            raise _translate(e) from e
        f = self.track.format
        cx, cy = sps.crop_units
        f.width = sps.coded_width - cx * (sps.crop_left + sps.crop_right)
        f.height = sps.coded_height - cy * (sps.crop_top + sps.crop_bottom)
        f.matrix, f.matrix_source = _H.matrix_of(sps, getattr(self.options, "matrix", "auto"))
        f.full_range = sps.full_range == 1
        f.bit_depth = sps.bit_depth_luma
        f.chroma = {1: "420", 2: "422", 3: "444", 0: "400"}.get(sps.chroma_format_idc, "?")
        if f.sar is None and sps.sar_w and sps.sar_h:
            f.sar = Fraction(sps.sar_w, sps.sar_h)
        if f.fps is None and sps.fps_num and sps.fps_den:
            f.fps = Fraction(sps.fps_num, sps.fps_den)
        ok, why = type(self).supports(self.track)
        if not ok:
            raise UnsupportedError(why)

    def _annexb(self, data):
        """Пакет -> Annex B. Длины NAL — недоверенные: каждая обязана влезть в
        пакет; байты — атомы, одним налогом на пакет."""
        if not self._nls:
            return bytes(data)
        mv = memoryview(data)
        n = len(mv)
        self.being.tax(n, self.limits.byte_tax, "avcc-packet")
        out = []
        i, k = 0, self._nls
        sc = b"\x00\x00\x00\x01"
        while i + k <= n:
            L = int.from_bytes(mv[i:i + k], "big")
            if L > n - i - k:
                raise MalformedError("AVCC: NAL of length %d past the packet end (%d bytes)" % (L, n))
            out.append(sc)
            out.append(mv[i + k:i + k + L])
            i += k + L
        if i != n:
            raise MalformedError("AVCC: packet tail of %d bytes is not a NAL" % (n - i))
        return b"".join(out)

    def _has_idr(self, data):
        """Есть ли в пакете IDR (NAL типа 5). Смотрим только заголовки NAL."""
        mv = memoryview(data)
        n = len(mv)
        if self._nls:
            i, k = 0, self._nls
            while i + k < n:
                L = int.from_bytes(mv[i:i + k], "big")
                if L == 0 or L > n - i - k:
                    return False
                if mv[i + k] & 0x1F == 5:
                    return True
                i += k + L
            return False
        b = bytes(mv)
        j = b.find(b"\x00\x00\x01")
        while j >= 0 and j + 3 < n:
            if b[j + 3] & 0x1F == 5:
                return True
            j = b.find(b"\x00\x00\x01", j + 3)
        return False

    def entry_points(self, demux, track):
        """Только отсчёты с IDR: в MP4 stss отмечает и I-кадры открытой группы —
        B-кадры перед ними ссылаются на прошлую группу, начинать с них нельзя.
        Проверяются только ключевые по контейнеру — дёшево."""
        self._call("entry-points")
        out = []
        for k in demux.keyframes(track):
            for p in demux.packets(track, k, k + 1):
                if self._has_idr(p.data):
                    out.append(k)
        if not out:
            raise UnsupportedError("H.264: the track has no IDR picture, decoding cannot start")
        return out

    @classmethod
    def supports(cls, track):
        f = track.format
        if f is not None:
            if f.chroma != "420":
                return False, "H.264: chroma format %s is not supported (only 4:2:0)" % f.chroma
            if f.bit_depth != 8:
                return False, "H.264: bit depth %d is not supported (only 8 bits)" % f.bit_depth
        return True, None

    def _backend(self):
        """Режим ядра сессии; 'native' без ядра от двери — отказ с причиной."""
        backend = self.options.backend
        if backend == "native":
            try:
                _H.native_core(backend)
            except _H.NativeCoreError as e:
                raise UnsupportedError(str(e)) from e
        return backend

    def _parallel(self):
        p = self.options.parallel
        if p in ("wave", "pipe"):
            return self.options.workers or min(16, get_host().cpu_count()), p == "pipe"
        return 0, False

    def decode_gop(self, packets):
        """Одна группа -> список кадров в порядке показа (для потокового входа
        и оси A). Сессия пользуется stream_gop: вся группа в памяти — это сотни
        МБ при длинной группе (OBS: 250 кадров 1080p = 778 МБ)."""
        return list(self.stream_gop(packets))

    def stream_gop(self, packets):
        """Группа -> кадры В ПОРЯДКЕ ПОКАЗА, ПОТОКОМ.

        Перестановка из порядка декодирования в порядок показа держит не больше
        h264dec.reorder_depth(sps) кадров (max_num_reorder_frames из потока или
        MaxDpbFrames по уровню, не больше 16). Вся группа в памяти не нужна.
        Время показа: k-й показанный кадр получает k-е из отсортированных времён
        пакетов группы — известно заранее, копить кадры не надо."""
        self._call("stream-gop")
        if not packets:
            return
        data = self._config + b"".join(self._annexb(p.data) for p in packets)
        workers, pipe = self._parallel()
        kw = {"deblock": True, "homeo": self.being, "limits": self.limits,
              "backend": self._backend(), "pipeline": pipe}
        if workers:
            kw["parallel"] = workers
        pts = [p.pts for p in packets]
        pts = sorted(pts) if all(t is not None for t in pts) else None
        it = _H.iter_pictures(data, **kw)
        heap = []                              # (сегмент, POC, порядковый, кадр)
        seg = seq = out = 0
        try:
            while True:
                try:
                    pic, sh, sps, _pps = next(it)
                except StopIteration:
                    break
                except _H.H264Error as e:
                    raise _translate(e) from e
                if seq and (sh.idr or any(op[0] == 5 for op in (sh.mmco or ()))):
                    seg += 1                   # IDR / MMCO 5 — POC с нуля: новый отсчёт
                f = self._frame(pic, sps, packets, seq)
                # Копия снята — свою долю картинки отпускаем; дальше её держит
                # только буфер опорных кадров декодера (если она опорная).
                _H.release_picture(self.being, pic)
                heapq.heappush(heap, (seg, pic.poc, seq, f))
                seq += 1
                # Глубина перестановки — из потока (VUI) или из уровня: столько
                # кадров декодер стандарта держит до выдачи (не все 16 подряд).
                depth = _H.reorder_depth(sps)
                while heap and (heap[0][0] < seg or len(heap) > depth):
                    f = heapq.heappop(heap)[3]
                    if pts is not None:
                        f.pts = pts[out]
                    out += 1
                    yield f
            while heap:
                f = heapq.heappop(heap)[3]
                if pts is not None:
                    f.pts = pts[out]
                out += 1
                yield f
        finally:
            it.close()
            for item in heap:                  # потребитель ушёл раньше — память вниз
                self.being.release(item[3].extra.get("nbytes", 0))

    def _frame(self, pic, sps, packets, i):
        # Копия плоскостей: декодер переиспользует буферы кадров. Память копии —
        # кортизол существа ДО выделения; отпускает кэш при вытеснении.
        nbytes = len(pic.Y) + len(pic.Cb) + len(pic.Cr)
        self.being.charge(nbytes, "frame-copy")
        cx, cy = sps.crop_units
        w = pic.w - cx * (sps.crop_left + sps.crop_right)
        hh = len(pic.Y) // pic.w - cy * (sps.crop_top + sps.crop_bottom)
        f = ImageFrame(None, packets[0].duration, self.track.index, None,
                       packets[i].is_key if i < len(packets) else False,
                       (bytes(pic.Y), bytes(pic.Cb), bytes(pic.Cr)), w, hh,
                       pic.w, pic.cw, cx * sps.crop_left, cy * sps.crop_top,
                       self.track.format.matrix, self.track.format.full_range)
        f.extra = {"nbytes": nbytes}
        return f

    def decode_gops_parallel(self, gop_packets, workers):
        """Несколько групп сразу — ось A (куски по ключевым кадрам)."""
        self._call("decode-gops-parallel")
        data = b"".join(self._config + b"".join(self._annexb(p.data) for p in g) for g in gop_packets)
        backend = self._backend()
        try:
            # Существо СЕССИИ: куски делят то, что у неё осталось, потраченное
            # списывается с неё (раньше каждый вызов получал свежую базу).
            _sps, _pps, fr = _H.decode_frame_parallel(data, self.limits, deblock=True,
                                                      workers=workers, with_order=True,
                                                      homeo=self.being, inner_wave=0,
                                                      backend=backend)
            # inner_wave=0: сессия заказала ЧИСЛО процессов (workers) — это всё, что
            # можно поднять. Иначе на многоядерной машине ось A поднимала ещё по
            # волне в каждом куске: workers=2 превращалось в 2 x 17 процессов.
        except _H.H264Error as e:
            raise _translate(e) from e
        fmt = self.track.format
        by_gop = {}
        for (y, cb, cr, w, h, k, poc) in fr:
            by_gop.setdefault(k, []).append((poc, y, cb, cr, w, h))
        out = []
        for k, packets in enumerate(gop_packets):
            rows = by_gop.get(k, [])
            decoded = []
            for i, (poc, y, cb, cr, w, h) in enumerate(rows):
                # Память кадра уже в кортизоле: ось A заряжает её при копировании на
                # существо сессии. Повторный заряд задвоил бы учёт одной памяти;
                # отпустит кэш сессии при вытеснении (nbytes в extra).
                nbytes = len(y) + len(cb) + len(cr)
                cw = w // 2
                cx, cy = _sps.crop_units          # кадрирование — со всех сторон по SPS
                f = ImageFrame(None, packets[0].duration, self.track.index, None,
                               packets[i].is_key if i < len(packets) else False,
                               (y, cb, cr), fmt.width, fmt.height, w, cw,
                               cx * _sps.crop_left, cy * _sps.crop_top,
                               fmt.matrix, fmt.full_range)
                f.extra = {"nbytes": nbytes}
                decoded.append((poc, 0, f))
            out.append(self._display_order(decoded, packets))
        return out
