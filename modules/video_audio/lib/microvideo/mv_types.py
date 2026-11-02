# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""microvideo: формат данных — описания, дорожки, пакеты, кадры, ошибки.

Здесь нет алгоритмов — только то, чем обмениваются части: распаковщик ->
Packet -> декодер -> FrameUnit -> сессия -> AVFrame.

Время везде МЕДИЙНОЕ и точное: Fraction секунд от начала ролика.
"""
from fractions import Fraction


class FrozenDict(dict):
    """Словарь только для чтения, который переносится между процессами (pickle):
    MappingProxyType не сериализуется, а кадры и описания едут из процесса-хозяина
    асинхронной сессии."""
    __slots__ = ()

    def _ro(self, *a, **k):
        raise ReadOnlyError("read-only mapping")
    __setitem__ = __delitem__ = clear = pop = popitem = setdefault = update = _ro

    def __reduce__(self):
        return (FrozenDict, (dict(self),))


def MappingProxyType(d):
    return FrozenDict(d)


_EMPTY = FrozenDict()


# ═══ ОШИБКИ ══════════════════════════════════════════════════════════
class DecodeError(Exception):
    """Общий предок всех ошибок microvideo."""


class ContainerError(DecodeError):
    """Контейнер повреждён или не поддержан."""


class UnsupportedError(DecodeError):
    """Кодек или возможность не поддержаны — всегда с причиной."""


class MalformedError(DecodeError):
    """Поток повреждён."""


class LimitExceededError(DecodeError):
    """Защита: превышен предел, паника существа."""


class SerotoninExhaustedError(LimitExceededError):
    """Кончился серотонин — работу зациклили или перемололи.
    Отдельный тип: вызывающему нужно отличать это от бомбы памяти и от мусора."""


class CortisolExhaustedError(LimitExceededError):
    """Кортизол упёрся в потолок — бомба памяти."""


class SessionClosedError(DecodeError):
    """Обращение к закрытой сессии."""


class ArgumentError(DecodeError, ValueError):
    """Неверный аргумент вызова (тип, значение, размер буфера)."""


class ReadOnlyError(DecodeError, TypeError):
    """Попытка изменить описание, доступное только для чтения."""


# ═══ ОПИСАНИЯ ФОРМАТОВ ═══════════════════════════════════════════════════════
class VideoFormat:
    """Описание видеодорожки. fps = None — переменная частота."""
    __slots__ = ("fps", "width", "height", "sar", "matrix", "full_range",
                 "bit_depth", "chroma", "pixel_format", "matrix_source")

    def __init__(self, fps, width, height, sar=None, matrix="bt601", full_range=False,
                 bit_depth=8, chroma="420", pixel_format="yuv420p", matrix_source="guessed"):
        self.fps = fps
        self.width = width
        self.height = height
        self.sar = sar
        self.matrix = matrix
        self.full_range = full_range
        self.bit_depth = bit_depth
        self.chroma = chroma
        self.pixel_format = pixel_format
        # "stream" — матрица задана потоком; "guessed" — не задана, выбрана по
        # Options(matrix=...)
        self.matrix_source = matrix_source

    @property
    def frame_duration(self):
        return None if self.fps is None else 1 / self.fps

    def __repr__(self):
        return ("VideoFormat(%dx%d, fps=%s, %s, %s%s)"
                % (self.width, self.height, self.fps, self.pixel_format, self.matrix,
                   ", full" if self.full_range else ""))


class AudioFormat:
    __slots__ = ("channels", "sample_rate", "sample_type", "channel_roles")

    def __init__(self, channels, sample_rate, sample_type, channel_roles=()):
        self.channels = channels
        self.sample_rate = sample_rate
        self.sample_type = sample_type
        self.channel_roles = tuple(channel_roles)


class SubtitleFormat:
    __slots__ = ("kind", "markup")

    def __init__(self, kind, markup=None):
        self.kind = kind          # "text" | "bitmap"
        self.markup = markup      # "ass" | "webvtt" | None


class TrackInfo:
    """Дорожка контейнера. codec — НАШ код ("h264", "aac", "srt", ...);
    config — байты конфигурации кодека (avcC / SPS+PPS, AudioSpecificConfig...)."""
    __slots__ = ("index", "kind", "codec", "config", "supported", "reason",
                 "language", "title", "default", "format", "extra")

    def __init__(self, index, kind, codec, config=b"", format=None, supported=True,
                 reason=None, language=None, title=None, default=False, extra=None):
        self.index = index
        self.kind = kind          # "video" | "audio" | "subtitle" | "data"
        self.codec = codec
        self.config = config
        self.format = format
        self.supported = supported
        self.reason = reason
        self.language = language
        self.title = title
        self.default = default
        self.extra = MappingProxyType(dict(extra or {}))

    def __repr__(self):
        return "TrackInfo(#%d %s %s%s)" % (self.index, self.kind, self.codec,
                                         "" if self.supported else " NOT SUPPORTED: %s" % self.reason)


class FileInfo:
    __slots__ = ("container", "duration", "video_tracks", "audio_tracks",
                 "subtitle_tracks", "other_tracks", "frame_count", "extra")

    def __init__(self, container, duration, tracks, frame_count=None, extra=None):
        self.container = container
        self.duration = duration
        self.video_tracks = [t for t in tracks if t.kind == "video"]
        self.audio_tracks = [t for t in tracks if t.kind == "audio"]
        self.subtitle_tracks = [t for t in tracks if t.kind == "subtitle"]
        self.other_tracks = [t for t in tracks if t.kind not in ("video", "audio", "subtitle")]
        self.frame_count = frame_count
        self.extra = MappingProxyType(dict(extra or {}))

    def __repr__(self):
        return ("FileInfo(%s, %.3f s, video %d, audio %d, subtitles %d, frames %s)"
                % (self.container, float(self.duration), len(self.video_tracks),
                   len(self.audio_tracks), len(self.subtitle_tracks), self.frame_count))


# ═══ ОТ РАСПАКОВЩИКА К ДЕКОДЕРУ ═══════════════════════════════════════════════
class Packet:
    """Единица доступа: для видео — один кадр в порядке декодирования.
    pts может быть None (сырой поток: порядок показа известен лишь декодеру)."""
    __slots__ = ("track", "data", "pts", "dts", "duration", "is_key", "discontinuity")

    def __init__(self, track, data, pts=None, dts=None, duration=None, is_key=False,
                 discontinuity=False):
        self.track = track
        self.data = data
        self.pts = pts
        self.dts = dts
        self.duration = duration
        self.is_key = is_key
        self.discontinuity = discontinuity


# ═══ КАДРЫ ═══════════════════════════════════════════════════════════════════
class FrameUnit:
    """Общее у всех единиц: время показа, длительность, дорожка, прочее."""
    __slots__ = ("pts", "duration", "track", "extra")

    def __init__(self, pts, duration, track, extra=None):
        self.pts = pts
        self.duration = duration
        self.track = track
        self.extra = MappingProxyType(dict(extra)) if extra else _EMPTY


class ImageFrame(FrameUnit):
    """Кадр изображения. Сейчас всегда pixel_format="yuv420p"; "rgb24"/"rgba" —
    заложено (RAW-видео, картиночные субтитры).

    Плоскости — ПОЛНЫЕ декодированные (кодируемый размер, 1920x1088), без копий;
    видимая часть — прямоугольник crop_x, crop_y, width, height. Строки плоскостей:
    stride_y для яркости, stride_c для цветности.

    to_rgb(buf) пишет видимую часть в ГОТОВЫЙ буфер и ничего не выделяет;
    to_rgb() = выделить буфер + to_rgb(буфер). Преобразование — отдельный процесс
    над объектом: существо — переданное (being=) или своё свежее."""
    __slots__ = ("index", "is_key", "pixel_format", "width", "height", "planes",
                 "stride_y", "stride_c", "crop_x", "crop_y", "matrix", "full_range")

    def __init__(self, pts, duration, track, index, is_key, planes, width, height,
                 stride_y, stride_c, crop_x=0, crop_y=0, matrix="bt601", full_range=False,
                 pixel_format="yuv420p", extra=None):
        FrameUnit.__init__(self, pts, duration, track, extra)
        self.index = index
        self.is_key = is_key
        self.pixel_format = pixel_format
        self.planes = planes
        self.width = width
        self.height = height
        self.stride_y = stride_y
        self.stride_c = stride_c
        self.crop_x = crop_x
        self.crop_y = crop_y
        self.matrix = matrix
        self.full_range = full_range

    @property
    def y(self):
        return self.planes[0]

    @property
    def cb(self):
        return self.planes[1]

    @property
    def cr(self):
        return self.planes[2]

    def rgb_size(self):
        return self.width * self.height * 3

    def to_rgb(self, buf=None, being=None, backend="auto"):
        from .mv_color import convert
        return convert(self, buf, being, "rgb", backend)

    def to_bgr(self, buf=None, being=None, backend="auto"):
        from .mv_color import convert
        return convert(self, buf, being, "bgr", backend)

    def visible_yuv(self):
        """Видимая часть в плотном виде: Y, затем Cb, затем Cr (копия)."""
        y0, x0, w, h = self.crop_y, self.crop_x, self.width, self.height
        Y, Cb, Cr = self.planes
        out = [bytes(Y[r * self.stride_y + x0:r * self.stride_y + x0 + w]) for r in range(y0, y0 + h)]
        for pl in (Cb, Cr):
            out += [bytes(pl[r * self.stride_c + x0 // 2:r * self.stride_c + (x0 + w) // 2])
                    for r in range(y0 // 2, (y0 + h) // 2)]
        return b"".join(out)

    def copy(self):
        """Кадр, переживающий сессию: свои копии плоскостей."""
        return ImageFrame(self.pts, self.duration, self.track, self.index, self.is_key,
                          tuple(bytes(p) for p in self.planes), self.width, self.height,
                          self.stride_y, self.stride_c, self.crop_x, self.crop_y,
                          self.matrix, self.full_range, self.pixel_format, dict(self.extra))

    def __repr__(self):
        return "ImageFrame(#%d pts=%s %dx%d%s)" % (self.index, self.pts, self.width,
                                                  self.height, " key" if self.is_key else "")


class AudioFrame(FrameUnit):
    """Отрезок звука."""
    __slots__ = ("format", "samples", "sample_count")

    def __init__(self, pts, duration, track, format, samples, sample_count, extra=None):
        FrameUnit.__init__(self, pts, duration, track, extra)
        self.format = format
        self.samples = samples
        self.sample_count = sample_count


class Cue:
    __slots__ = ("start", "end", "raw", "plain", "image", "x", "y")

    def __init__(self, start, end, raw=None, plain=None, image=None, x=0, y=0):
        self.start, self.end = start, end
        self.raw, self.plain = raw, plain
        self.image, self.x, self.y = image, x, y


class SubtitleFrame(FrameUnit):
    __slots__ = ("cues",)

    def __init__(self, pts, duration, track, cues, extra=None):
        FrameUnit.__init__(self, pts, duration, track, extra)
        self.cues = list(cues)


class AVFrame(FrameUnit):
    """Кадр сессии: видео, звук ровно его интервала, субтитры, прочее."""
    __slots__ = ("video", "audio", "subtitles", "units")

    def __init__(self, pts, duration, video=None, audio=None, subtitles=None, units=None):
        FrameUnit.__init__(self, pts, duration, None, None)
        self.video = video
        self.audio = audio
        self.subtitles = subtitles
        self.units = MappingProxyType(dict(units or {}))

    @property
    def index(self):
        return None if self.video is None else self.video.index

    def __repr__(self):
        return "AVFrame(pts=%s, video=%s, audio=%s)" % (self.pts, self.video is not None,
                                                       self.audio is not None)


def panic_from(e):
    """Паника существа h264dec -> различимая ошибка microvideo: гормон и
    операция — в тексте, тип — по гормону."""
    from . import h264dec as _H
    if isinstance(e, _H.CortisolBurnout):
        return CortisolExhaustedError(str(e))
    if isinstance(e, _H.SerotoninBurnout):
        return SerotoninExhaustedError(str(e))
    return LimitExceededError(str(e))


def as_time(t):
    """Время из секунд (int / float / str / Fraction) — точной дробью."""
    if t is None or isinstance(t, Fraction):
        return t
    try:
        if isinstance(t, float):
            return Fraction(t).limit_denominator(1_000_000)
        return Fraction(t)
    except (ValueError, TypeError, ZeroDivisionError, OverflowError) as e:
        raise ArgumentError("time %r: %s" % (t, e)) from None
