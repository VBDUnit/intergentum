# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""microvideo: сессия — единственная точка входа пользователя.

Одно существо на сессию: оно же у распаковщика, декодеров, кэша. Своё — если
не дали (рождается при открытии, умирает при закрытии); переданное — сессия
на нём работает, но не убивает.

Видео читается группами: кадр n -> группа, в которую он входит -> декод группы
(поток курсора или окно) -> кадр. Окно держит последние кадры; вытеснение отпускает
кортизол.
"""
import bisect
from collections import OrderedDict
from fractions import Fraction

from . import mv_demux  # noqa: F401 — регистрирует распаковщики
from . import mv_mp4  # noqa: F401 — MP4 / MOV
from . import mv_mkv  # noqa: F401 — MKV / WebM
from . import mv_ts  # noqa: F401 — MPEG-TS / M2TS
from . import mv_subs  # noqa: F401 — текстовые субтитры
from . import mv_audio  # noqa: F401 — звук через microaudio
from . import mv_audiofile  # noqa: F401 — звук «как есть» файлом
from .mv_audio import AudioCursor
from . import mv_video  # noqa: F401 — регистрирует декодеры
from .host import get_host
from . import h264dec as _H
from .mv_part import Part, Options, decoder_for, at_boundary
from .mv_demux import open_demuxer
from .mv_source import open_source
import math
from .mv_types import AVFrame, SubtitleFrame, UnsupportedError, MalformedError, ArgumentError, as_time

_MAX_TEXT_NUMBER = 64          # строка-число длиннее — отказ ДО разбора (разбор квадратичен)


class _VideoView:
    """s.video — только видео: те же операции, результат — ImageFrame."""

    def __init__(self, s):
        self._s = s

    # Только кадры: звук и субтитры не собираются (агенту, которому нужны кадры,
    # не за что платить декодом звука — +30% на кадр).
    def read(self):
        f = self._s.read(_media=False)
        return None if f is None else f.video

    def frames(self, start=None, end=None):
        for f in self._s.frames(start, end, _media=False):
            yield f.video

    def seek(self, t, exact=None):
        return self._s.seek(t, exact)

    def seek_frame(self, n):
        return self._s.seek_frame(n)

    def step(self, n=1):
        f = self._s.step(n, _media=False)
        return None if f is None else f.video


class _AudioView:
    """s.audio — звук выбранной дорожки (если есть microaudio и дорожка)."""

    def __init__(self, s):
        self._s = s

    @property
    def sample_rate(self):
        return self._s._acur.rate

    @property
    def channels(self):
        return self._s._acur.channels

    @property
    def sample_format(self):
        return self._s._acur.sample_format

    def read(self, start=None, end=None):
        """Звук за отрезок [start, end) одним AudioFrame; None — от начала / до конца."""
        s = self._s
        s._call("audio-read")
        a = s._gate_time(start, "audio-start") or 0
        b = s._gate_time(end, "audio-end")
        if b is None:
            b = self._end()
        if b < a:                        # отрезок за концом или задом наперёд — пустой
            b = a
        c = s._acur
        return s._audio_safe(lambda: c.frame(round(a * c.rate), round(b * c.rate), a))

    def _end(self):
        """Конец звука: длительность файла, а без неё — время последнего пакета."""
        s = self._s
        if s.info.duration is not None:
            return s.info.duration
        times = s._acur._times
        return times[-1] if times else 0

    def chunks(self, start=None, end=None, seconds=Fraction(1, 10)):
        """Звук кусками по seconds (по умолчанию 0.1 с) на отрезке [start, end);
        None — от начала / до конца."""
        s = self._s
        s._call("audio-chunks")
        a = s._gate_time(start, "audio-start") or 0
        b = s._gate_time(end, "audio-end")
        if b is None:
            b = self._end()
        step = s._gate_time(seconds, "audio-chunk")
        if step <= 0:
            raise ArgumentError("seconds: must be positive")
        c = s._acur
        t = a
        while t < b:
            u = min(t + step, b)
            yield s._audio_safe(lambda: c.frame(round(t * c.rate), round(u * c.rate), t))
            t = u


class _SubtitleView:
    """s.subtitles — реплики выбранной дорожки субтитров."""

    def __init__(self, s):
        self._s = s

    @property
    def status(self):
        return self._s.subtitles_status

    def cues(self, start=None, end=None):
        """Реплики, видимые хоть мгновение в [start, end); без границ — все."""
        s = self._s
        s._call("subtitles-cues")
        a = s._gate_time(start, "cues-start")
        b = s._gate_time(end, "cues-end")
        return s._cues_between(a, b)

    def at(self, t):
        """Реплики, видимые в момент t."""
        s = self._s
        s._call("subtitles-at")
        t = s._gate_time(t, "cues-at")
        if not s._cues:
            return []
        hi = bisect.bisect_right(s._cue_starts, t)
        lo = bisect.bisect_left(s._cue_starts, t - s._cue_maxdur)
        return [c for c in s._cues[lo:hi] if c.end > t]


class Session(Part):
    @at_boundary
    def __init__(self, source, video=0, audio=0, subtitles=0, options=None,
                 being=None, limits=None):
        options = options or Options()
        if not isinstance(options, Options):
            raise ArgumentError("options must be microvideo.Options, got %s" % type(options).__name__)
        if limits is not None and not isinstance(limits, _H.Limits):
            raise ArgumentError("limits must be h264dec.Limits, got %s" % type(limits).__name__)
        if being is not None and not isinstance(being, _H.Homeostasis):
            raise ArgumentError("being must be h264dec.Homeostasis, got %s" % type(being).__name__)
        Part.__init__(self, being, limits, options.multiplier)
        self.options = options
        self._call("open")
        # Источник читается ПО КУСКАМ: фильм в MP4 — гигабайты, целиком в память
        # его не взять (кортизол справедливо не даст). Файлом владеет сессия.
        self._source = open_source(source, self.being, self.limits)
        try:
            self._demux = open_demuxer(self._source, being=self.being, limits=self.limits,
                                       options=self.options)
        except BaseException:
            self._source.close()
            raise
        self.info = self._demux.info()
        self._vtrack = self._pick(self.info.video_tracks, video)
        self._atrack = self._pick(self.info.audio_tracks, audio)
        self._strack = self._pick(self.info.subtitle_tracks, subtitles)
        self._off = {"video": video is None or video is False,
                     "audio": audio is None or audio is False,
                     "subtitles": subtitles is None or subtitles is False}
        self.audio_status = self._audio_status()
        self._vdec = None
        self.video_status = (None if self._vtrack is not None else
                             "disabled by the caller" if self._off["video"] else
                             "the file has no video tracks")
        cls = None
        if self._vtrack is not None:
            cls, why = decoder_for(self._vtrack)
            if cls is None or not self._vtrack.supported:
                # Файл открывается: агент видит все дорожки с причиной отказа
                # (info). Ошибка с причиной — при попытке читать видео.
                self.video_status = why or self._vtrack.reason
                cls = None
        if cls is not None:
            try:
                self._vdec = cls(self._vtrack, self.options, being=self.being, limits=self.limits)
            except (UnsupportedError, _H.UnsupportedError) as e:
                # «не поддержано» из конфигурации кодека (интерлейс, 10 бит...) —
                # файл открывается, причина в video_status (как у WebM с VP9)
                self.video_status = str(e)
                self._vdec = None
        if self._vdec is not None:
            ti = self._vtrack.index
            self._count = self._demux.packet_count(ti)
            # Группы — от точек входа, которые выбирает ДЕКОДЕР (H.264: только
            # IDR), а не от «ключевых» контейнера.
            starts = self._vdec.entry_points(self._demux, ti)
            npk = self._count
            self._gops = [(k, starts[i + 1] if i + 1 < len(starts) else npk)
                          for i, k in enumerate(starts)]
            self._fdur = self._vtrack.format.frame_duration
            # Номер ПОКАЗА не равен номеру пакета: кадры до первой точки входа не
            # восстановить, а edit list прячет кадры вне окна показа (они
            # декодируются как опорные, но не показываются). У каждой группы —
            # число показанных кадров и начальный номер показа.
            # Таблицы времён живут всю сессию (у фильма — сотни тысяч дробей,
            # десятки МБ): кортизол ДО построения, возврат при закрытии.
            self._times_bytes = npk * 256
            self.being.charge(self._times_bytes, "time-tables")
            pt = self._demux.packet_times(ti)
            self._window = self._demux.presentation_window(ti)
            if pt is None:                                  # сырой поток: всё показывается
                counts = [e - s for s, e in self._gops]
                self._times = None
            else:
                keep = [self._shown(x) for x in pt]
                counts = [sum(keep[s:e]) for s, e in self._gops]
                self._times = sorted(pt[k] for s, e in self._gops for k in range(s, e) if keep[k])
            self._bases = []
            acc = 0
            for c in counts:
                self._bases.append(acc)
                acc += c
            self._count = acc                               # кадров ПОКАЗА
        else:
            self._gops, self._bases, self._count, self._fdur = [], [], 0, None
            self._times, self._window = None, (None, None)
            self._times_bytes = 0
        # Сессия ТЕЧЁТ ПОТОКОМ: курсор — открытый поток текущей группы; окно —
        # последние кадры (шаг назад внутри окна бесплатен). Раньше держалась вся
        # группа: у OBS (250 кадров 1080p) это 778 МБ — честный ролик упирался в
        # потолок кортизола.
        self._ring = OrderedDict()                         # номер показа -> кадр
        self._ring_cap = self._window_frames()
        self._cur = None                                   # [группа, поток, следующий номер, байт]
        self._load_subtitles()
        self._load_audio()
        self._pos = 0                                      # следующий кадр для read()
        self._last = None                                  # последний отданный кадр
        self.video = _VideoView(self)

    # --- дорожки и статус ---
    @staticmethod
    def _pick(tracks, i):
        """Номер среди дорожек типа; нет дорожек этого типа — номер игнорируется.
        None или False — дорожка этого типа не нужна (сессия без неё)."""
        if i is None or i is False:
            return None
        if isinstance(i, bool) or not isinstance(i, int):
            raise ArgumentError("track number must be an int, None or False, got %r" % (i,))
        if not tracks:
            return None
        if not 0 <= i < len(tracks):
            raise ArgumentError("no track #%d: there are %d" % (i, len(tracks)))
        return tracks[i]

    def _audio_status(self):
        if self._atrack is not None:
            return None
        return "disabled by the caller" if self._off["audio"] else "the file has no audio tracks"

    @property
    def audio(self):
        return self._audio_view

    def _load_audio(self):
        """Звук выбранной дорожки: декодер microaudio и курсор отсчётов. Нельзя —
        audio_status с причиной, сессия работает без звука."""
        self._acur = None
        self._audio_view = None
        self._audio_only = False
        t = self._atrack
        if t is None:
            return
        if self.options.audio == "as_is":
            self.audio_status = "not decoded: Options(audio='as_is'); the track as a file: s.audio_file()"
            return
        cls, why = decoder_for(t)
        if cls is None or not t.supported:
            self.audio_status = why or t.reason
            return
        try:
            dec = cls(t, self.options, being=self.being, limits=self.limits)
            self._acur = AudioCursor(self, t, dec)
            self._adec = dec
        except UnsupportedError as e:
            self.audio_status = str(e)
            return
        self.audio_status = None
        self._audio_view = _AudioView(self)
        if self._vdec is None and self._vtrack is None:
            # файл без видео: кадр задаётся пакетом звука
            self._audio_only = True
            self._count = self._acur._n
            self._times = list(self._acur._times)
            self._fdur = None

    @at_boundary
    def audio_file(self, start=None, end=None):
        """Звуковая дорожка «как есть»: самостоятельный файл в её кодеке без
        декодирования (AAC -> ADTS, MP3, Opus -> Ogg, FLAC, PCM -> WAV) на отрезке
        [start, end) по границам пакетов. Работает в любом режиме звука и без
        библиотеки звука. Кодек не заворачивается — UnsupportedError."""
        self._call("audio-file")
        if self._atrack is None:
            raise UnsupportedError("no audio track: %s" % self._audio_status())
        a = self._gate_time(start, "audio-start") if start is not None else None
        b = self._gate_time(end, "audio-end") if end is not None else None
        return mv_audiofile.AudioFile(self, self._atrack, a, b)

    def _audio_for(self, pts, dur):
        """Звук ровно интервала [pts, pts+dur): границы — от АБСОЛЮТНОГО времени
        точной дробью; соседние кадры делят границу, сумма не уплывает."""
        c = self._acur
        a = round(pts * c.rate)
        b = round((pts + dur) * c.rate)
        return c.frame(a, b, pts)

    # --- субтитры ---
    def _load_subtitles(self):
        """Реплики выбранной дорожки — при открытии, отсортированы по началу.
        Текст мал, держится целиком — но в кортизоле (до сборки, по объёму)."""
        self._cues, self._cue_starts, self._cue_maxdur, self._cue_bytes = [], [], 0, 0
        self.subtitles = _SubtitleView(self)
        t = self._strack
        if t is None:
            self.subtitles_status = ("disabled by the caller" if self._off["subtitles"]
                                     else "the file has no subtitles")
            return
        cls, why = decoder_for(t)
        if cls is None or not t.supported:
            self.subtitles_status = why or t.reason
            return
        self.subtitles_status = None
        size_of = getattr(self._demux, "packets_size", None)
        n = self._demux.packet_count(t.index)
        nb = 4 * (size_of(t.index, 0, n) if size_of else 0) + 256 * n
        self.being.charge(nb, "subtitle-cues")               # страх ДО сборки
        self._cue_bytes = nb
        dec = cls(t, self.options, being=self.being, limits=self.limits)
        try:
            cues = [c for c in (dec.cue(p) for p in self._demux.packets(t.index)) if c is not None]
        finally:
            dec.close()
        cues.sort(key=lambda c: c.start)
        for i, c in enumerate(cues):                          # конец не задан — до следующей
            if c.end is None:
                c.end = cues[i + 1].start if i + 1 < len(cues) else c.start
        self._cues = cues
        self._cue_starts = [c.start for c in cues]
        self._cue_maxdur = max((c.end - c.start for c in cues), default=0)

    def _cues_between(self, a, b):
        """Реплики, пересекающие [a, b): бисекция по началу, назад — не дальше
        самой длинной реплики (не перебор всех)."""
        cues = self._cues
        if not cues:
            return []
        if a is None and b is None:
            return list(cues)
        hi = len(cues) if b is None else bisect.bisect_left(self._cue_starts, b)
        lo = 0 if a is None else bisect.bisect_left(self._cue_starts, a - self._cue_maxdur)
        return [c for c in cues[lo:hi] if a is None or c.end > a]

    # --- параметры API: биты ДО арифметики ---
    def _gate_int(self, v, where):
        """Целое из публичного API. Атака длинным числом бьёт именно сюда:
        биты — до любой арифметики; строка — по длине до разбора."""
        if isinstance(v, str):
            if len(v) > _MAX_TEXT_NUMBER:
                raise MalformedError("%s: number string of %d characters" % (where, len(v)))
        if isinstance(v, float):
            if not math.isfinite(v):
                raise MalformedError("%s: non-finite number" % where)
        try:
            v = int(v)
        except (ValueError, TypeError) as e:
            raise ArgumentError("%s: not an integer: %r" % (where, v)) from e
        try:
            self.being.fear_bits(v, where=where)
        except _H.MalformedError as e:
            raise MalformedError("%s: %s" % (where, e)) from e
        return v

    def _gate_time(self, t, where):
        """Время из публичного API — точной дробью, с гейтом по битам."""
        if t is None:
            return None
        if isinstance(t, str) and len(t) > _MAX_TEXT_NUMBER:
            raise MalformedError("%s: time string of %d characters" % (where, len(t)))
        if isinstance(t, float) and not math.isfinite(t):
            raise MalformedError("%s: non-finite time" % where)
        if isinstance(t, int):
            self._gate_int(t, where)
        elif hasattr(t, "numerator") and hasattr(t, "denominator"):
            self._gate_int(t.numerator, where)
            self._gate_int(t.denominator, where)
        r = as_time(t)
        self._gate_int(r.numerator, where)
        self._gate_int(r.denominator, where)
        return r

    # --- позиция ---
    @property
    def position(self):
        """(время, номер) кадра, который вернёт следующий read()."""
        return (self._pts(self._pos), self._pos)

    def _pts(self, n):
        if self._times is not None:
            return self._times[n] if 0 <= n < len(self._times) else None
        return None if self._fdur is None else n * self._fdur

    def _dur(self, n):
        t = self._times
        if t is not None:
            if n + 1 < len(t):
                return t[n + 1] - t[n]
            return self._fdur if self._fdur is not None else (t[n] - t[n - 1] if n else None)
        return self._fdur

    # --- ядро: кадр по номеру ---
    def _shown(self, t):
        a, b = self._window
        return (a is None or t >= a) and (b is None or t < b)

    def _gop_of(self, n):
        """Группа, в которой кадр показа n (группы без показанных кадров
        пропускаются сами: у них тот же начальный номер, что у следующей)."""
        return bisect.bisect_right(self._bases, n) - 1

    def _frame_bytes(self):
        fmt = self._vtrack.format
        return ((fmt.width + 15) // 16 * 16) * ((fmt.height + 15) // 16 * 16) * 3 // 2

    def _window_frames(self):
        """Окно шага назад — от потолка кортизола (четверть), 4..16 кадров; или
        явно (Options(window=...)). Шаг назад дальше окна декодирует группу
        заново — медленнее, но верно; окно — удобство, а не память по умолчанию
        (16 кадров 4K — уже ~200 МБ)."""
        if self.options.window is not None:
            return self.options.window
        if self._vtrack is None:
            return 4
        n = (self.being.cortisol_ceiling // 4) // max(self._frame_bytes(), 1)
        return max(4, min(16, n))

    def _cursor_open(self, g):
        self._cursor_close()
        s, e = self._gops[g]
        # Данные группы — кортизол ДО чтения (сами пакеты и их склейка в поток —
        # вдвое), держатся, пока курсор открыт.
        size_of = getattr(self._demux, "packets_size", None)
        nb = 2 * size_of(self._vtrack.index, s, e) if size_of else 0
        if nb:
            self.being.charge(nb, "gop-packets")
        try:
            packets = list(self._demux.packets(self._vtrack.index, s, e))
            gen = self._vdec.stream_gop(packets)
        except BaseException:
            if nb:
                self.being.release(nb)
            raise
        self._cur = [g, gen, self._bases[g], nb]

    def _cursor_close(self):
        cur, self._cur = self._cur, None
        if cur is not None:
            cur[1].close()                    # поток отпускает свои кадры сам
            if cur[3]:
                self.being.release(cur[3])

    def _advance(self):
        """Следующий ПОКАЗЫВАЕМЫЙ кадр курсора (или None — группа кончилась)."""
        cur = self._cur
        while True:
            try:
                f = next(cur[1])
            except StopIteration:
                return None
            if f.pts is not None and not self._shown(f.pts):
                self.being.release(f.extra.get("nbytes", 0))   # спрятан edit list'ом
                continue
            n = cur[2]
            g = cur[0]
            limit = self._bases[g + 1] if g + 1 < len(self._bases) else self._count
            if n >= limit:
                # кадров больше, чем пакетов группы: в одном пакете контейнера
                # несколько кадров (TS: несколько кадров в PES) — номера показа
                # поехали бы; честный отказ вместо мусора
                self.being.release(f.extra.get("nbytes", 0))
                raise UnsupportedError("several frames in one container packet are not supported")
            f.index = n
            if f.pts is None:
                f.pts = self._pts(n)
            f.duration = self._dur(n)
            cur[2] = n + 1
            self._ring_put(n, f)
            return f

    def _ring_put(self, n, f):
        old = self._ring.pop(n, None)
        if old is not None and old is not f:
            self.being.release(old.extra.get("nbytes", 0))
        self._ring[n] = f
        while len(self._ring) > self._ring_cap:
            _k, gone = self._ring.popitem(last=False)
            self.being.release(gone.extra.get("nbytes", 0))   # кортизол вниз

    def _frame(self, n):
        f = self._ring.get(n)
        if f is not None:
            self._ring.move_to_end(n)
            return f
        g = self._gop_of(n)
        if self._cur is None or self._cur[0] != g or self._cur[2] > n:
            self._cursor_open(g)             # назад за окно / другая группа — с начала группы
        while True:
            f = self._advance()
            if f is None:
                raise MalformedError("group ended before frame %d: container tables disagree with the stream" % n)
            if f.index == n:
                return f

    def _visible(self, frames):
        """Только кадры окна показа; спрятанные edit list'ом — отпустить."""
        if self._window == (None, None):
            return frames
        out = []
        for f in frames:
            if f.pts is None or self._shown(f.pts):
                out.append(f)
            else:
                self.being.release(f.extra.get("nbytes", 0))
        return out

    def _stamp(self, frames, base):
        for i, f in enumerate(frames):
            f.index = base + i
            if f.pts is None:
                f.pts = self._pts(base + i)
            f.duration = self._dur(base + i)

    def _audio_safe(self, fn):
        from .mv_part import boundary
        with boundary():
            return fn()

    def _audio_frame_at(self, n, advance=False):
        """Файл без видео: кадр n — интервал пакета звука n."""
        if n < 0 or n >= self._count:
            return None
        t = self._times[n]
        u = self._times[n + 1] if n + 1 < self._count else self.info.duration
        if u <= t:
            u = t + Fraction(1, 1000)
        if advance:
            self._last, self._pos = n, n + 1
        return AVFrame(t, u - t, audio=self._audio_for(t, u - t))

    def _av(self, img, media=True):
        subs = None
        if media and self._cues and img.pts is not None:
            end = img.pts + (img.duration or 0)
            got = self._cues_between(img.pts, end if end > img.pts else None)
            got = [c for c in got if c.start <= img.pts or c.start < end]
            subs = SubtitleFrame(img.pts, img.duration, self._strack.index, got)
        audio = None
        if media and self._acur is not None and img.pts is not None:
            dur = img.duration or self._fdur
            if dur:
                audio = self._audio_for(img.pts, dur)
        return AVFrame(img.pts, img.duration, video=img, audio=audio, subtitles=subs)

    # --- чтение ---
    def _need_video(self):
        if self._vdec is None and self.video_status and self._vtrack is not None:
            raise UnsupportedError("video: %s" % self.video_status)

    @at_boundary
    def read(self, _media=True):
        """Следующий кадр по порядку показа; None в конце (и это тоже вызов)."""
        self._call("read")
        if self._audio_only:
            return self._audio_frame_at(self._pos, advance=True)
        self._need_video()
        if self._pos >= self._count:
            return None
        img = self._frame(self._pos)
        self._last = self._pos
        self._pos += 1
        return self._av(img, _media)

    @at_boundary
    def frames(self, start=None, end=None, _media=True):
        """Кадры в [start, end) по времени; None — от начала / до конца."""
        self._call("frames")
        if self._audio_only:
            a0 = 0 if start is None else self._index_at(self._gate_time(start, "frames-start"))
            b0 = self._count if end is None else self._index_at(self._gate_time(end, "frames-end"), end=True)
            for n in range(a0, b0):
                yield self._audio_frame_at(n, advance=True)
            return
        self._need_video()
        if self._count == 0:
            return
        start = self._gate_time(start, "frames-start")
        end = self._gate_time(end, "frames-end")
        a = 0 if start is None else self._index_at(start)
        b = self._count if end is None else self._index_at(end, end=True)
        if self._use_shards(a, b):
            yield from self._frames_shards(a, b, _media)
            return
        for n in range(a, b):
            img = self._frame(n)
            self._last, self._pos = n, n + 1
            yield self._av(img, _media)

    def _use_shards(self, a, b):
        """Ось A — для пакетной задачи: отрезок больше одной группы. В режиме
        'auto' — ещё и только если ядер больше одного (на одном ядре процессы
        лишь мешают друг другу). read/seek/step — всегда последовательно:
        это задача «кадр быстро», а не «всё быстро»."""
        p = self.options.parallel
        if p not in ("shards", "auto") or not self._count:
            return False
        if p == "auto" and get_host().cpu_count() < 2:
            return False
        g0, g1 = self._gop_of(a), self._gop_of(max(b - 1, a))
        if g1 <= g0:
            return False
        # Ось A возвращает куски ЦЕЛИКОМ (и блоки, и выход — ~2x группы). Длинная
        # группа (OBS: 250 кадров 1080p) в бюджет не влезает — тогда поток.
        longest = max(self._gops[x][1] - self._gops[x][0] for x in range(g0, g1 + 1))
        free = self.being.cortisol_ceiling - self.being.cortisol
        return 2 * longest * self._frame_bytes() <= free // 2

    def _frames_shards(self, a, b, _media=True):
        """Ось A: группы пачкой по числу процессов. Кадры отдаются из пачки;
        каждая группа проходит через кэш — вытеснение само отпускает кортизол за
        те, что в кэш не помещаются (память пачки — пик, а не сумма ролика)."""
        workers = self._gate_int(self.options.workers or get_host().cpu_count(), "workers")
        g, g1 = self._gop_of(a), self._gop_of(b - 1)
        frame_bytes = self._frame_bytes()
        self._cursor_close()
        while g <= g1:
            # Пачка групп — по свободной части потолка кортизола, а не «сколько
            # ядер»: ось A держит блоки и выходные кадры одновременно (~2x размера
            # групп). 32 группы 1080p — ~6 ГБ пика: честная работа упёрлась бы в
            # потолок из-за РАСКЛАДКИ, а не из-за запроса. Это расписание, не кап.
            free = self.being.cortisol_ceiling - self.being.cortisol
            take = 0
            need = 0
            for x in range(g, min(g1 + 1, g + workers)):
                gb = 2 * (self._gops[x][1] - self._gops[x][0]) * frame_bytes
                if take and need + gb > free // 2:
                    break
                need += gb
                take += 1
            batch = list(range(g, g + max(take, 1)))
            gp = [list(self._demux.packets(self._vtrack.index, *self._gops[x])) for x in batch]
            for x, frames in zip(batch, self._vdec.decode_gops_parallel(gp, workers)):
                frames = self._visible(frames)
                self._stamp(frames, self._bases[x])
                for img in frames:
                    n = img.index
                    if a <= n < b:
                        self._ring_put(n, img)       # окно; вытеснение — кортизол вниз
                        self._last, self._pos = n, n + 1
                        yield self._av(img, _media)
                    else:
                        self.being.release(img.extra.get("nbytes", 0))
            g += len(batch)

    # --- перемотка и шаг ---
    def _index_at(self, t, end=False):
        """Номер кадра, видимого в момент t (для end — первый кадр НЕ входящий)."""
        if self._count == 0:
            return 0
        if self._times is not None:
            if end:
                return max(0, min(bisect.bisect_left(self._times, t), self._count))
            return max(0, min(bisect.bisect_right(self._times, t) - 1, self._count - 1))
        if self._fdur is None:
            return 0
        n = int(t // self._fdur) if t >= 0 else 0
        if end:
            n = n if t % self._fdur == 0 else n + 1
            return max(0, min(n, self._count))
        return max(0, min(n, self._count - 1))

    @at_boundary
    def seek(self, t, exact=None):
        """Встать так, чтобы следующий read() вернул кадр, видимый в момент t.
        Точно по умолчанию; exact=False — ближайший ключевой не позже t."""
        self._call("seek")
        if exact is None:
            exact = self.options.exact_seek
        n = self._index_at(self._gate_time(t, "seek"))
        if not exact and self._count:
            n = self._bases[self._gop_of(n)]
        self._pos = n
        return self.position

    @at_boundary
    def seek_frame(self, n):
        self._call("seek-frame")
        n = self._gate_int(n, "seek-frame")
        self._pos = max(0, min(n, max(self._count - 1, 0)))
        return self.position

    @at_boundary
    def step(self, n=1, _media=True):
        """Сдвиг на n кадров от последнего отданного; вернуть этот кадр.
        step(-1) внутри группы из кэша — бесплатно; через границу — декод группы."""
        self._call("step")
        n = self._gate_int(n, "step")
        cur = self._last if self._last is not None else self._pos - 1
        target = cur + n
        if self._count == 0 or target < 0 or target >= self._count:
            return None
        if self._audio_only:
            return self._audio_frame_at(target, advance=True)
        img = self._frame(target)
        self._last, self._pos = target, target + 1
        return self._av(img, _media)

    # --- закрытие ---
    def _close(self):
        self._cursor_close()
        for _k, f in list(self._ring.items()):
            self.being.release(f.extra.get("nbytes", 0))
        self._ring.clear()
        if self._vdec is not None:
            self._vdec.close()
        if getattr(self, "_acur", None) is not None:
            self._acur.close()
            self._adec.close()
        if getattr(self, "_cue_bytes", 0):
            self.being.release(self._cue_bytes)
            self._cue_bytes = 0
        self._demux.close()
        self._source.close()
        if getattr(self, "_times_bytes", 0):
            self.being.release(self._times_bytes)
            self._times_bytes = 0


def open(source, video=0, audio=0, subtitles=0, options=None, being=None, limits=None):
    """Открыть файл (путь) или байты — получить сессию."""
    return Session(source, video, audio, subtitles, options, being, limits)
