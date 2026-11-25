# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# external-environment
"""Сеансы видео-эффекторов (арх §9, §9.2) — код внешней среды: исполняются только в воркере пула, паспорта ссылаются
на них `ExternalClass`. Каждый сеанс ставит дверь хоста воркера (`video_host.install`) и открывает ролик окнами из
чанка.

- сведения (`InfoSession`): контейнер, длительность, размер кадра, частота кадров, дорожки с кодеками, декодируются ли
  кадры, есть ли текстовые субтитры;
- разбор контейнера (`ExtractSession`): пакеты в родном кодеке или сырой звук на шкале ролика (мета `video_audio.pcm`),
  субтитры текстом с временами; несколько выходов у входа;
- ключевые кадры (`KeyframesSession`): N кадров равномерно по ролику перемоткой к ближайшему ключевому — одним
  многокадровым сырьём `image/bgra8`; длительность кадра — промежуток до следующего взятого, реплики субтитров —
  в мете `frame_captions`;
- точная выборка (`FrameSamplesSession`): кадры в заданные моменты, по одному изображению с PTS и номером запроса;
- субтитры (`SubtitlesSession`): реплики дорожки с временами текстом.

Режим параллельности — `parallel="auto"` либы: сессия сама декодирует пачками кусков между ключевыми кадрами в
процессах двери; число процессов — `processes` (предел из `[decode].max_processes`)."""
import math
from copy import copy
from dataclasses import dataclass
from fractions import Fraction
from functools import wraps

from kernel.entities.chunks import TextChunk
from kernel.entities.meta import AREA_SEMILOCAL
from kernel.multimodal import END_OF_STREAM, EffectorInputError, EffectorSession, SingleShotSession
from kernel.serialization.structural.detached_chunk import DetachedBinaryChunk
from modules.video_audio import frame_sampling, pcm, rawimage, storyboard
from modules.video_audio.effectors.external_environment.video_host import ChunkPath, install
from modules.video_audio.lib import microaudio, microimg, microvideo


class VideoInputError(ValueError):
    """Ролик нельзя разобрать так, как просят: нет дорожки, кадры не декодируются."""


def _video_input(operation):
    @wraps(operation)
    def run(*args, **kwargs):
        try:
            return operation(*args, **kwargs)
        except (microvideo.LimitExceededError, microvideo.SerotoninExhaustedError,
                microvideo.CortisolExhaustedError) as error:
            raise EffectorInputError('video_audio.audio_budget') from error
        except (microvideo.ContainerError, microvideo.MalformedError) as error:
            raise EffectorInputError('video_audio.malformed_video') from error
        except (microvideo.UnsupportedError, VideoInputError) as error:
            raise EffectorInputError('video_audio.video_argument') from error
    return run


def _open(chunk, parameters, video=0, audio=None, subtitles=None, audio_mode='decode'):
    install(parameters.get('native', True), parameters.get('processes', 1))
    # 'shards' — процессы только кусками между ключевыми кадрами (`parallel_map` двери — под замком одного декода на
    # машину); перемотка и одиночный кадр идут в одном процессе. `audio_mode='as_is'` — звук не декодируется (дорожка
    # файлом, microvideo 1.2.1).
    options = microvideo.Options(backend='auto' if parameters.get('native', True) else 'python', parallel='shards',
                                 audio=audio_mode)
    return microvideo.open(ChunkPath(chunk), video=video, audio=audio, subtitles=subtitles, options=options)


def _seconds(value):
    return float(Fraction(value)) if value is not None else 0.0


def clock(seconds):
    """`ч:мм:сс.мс` — время реплики для модели."""
    millis = int(round(seconds * 1000))
    hours, rest = divmod(millis, 3_600_000)
    minutes, rest = divmod(rest, 60_000)
    return f'{hours}:{minutes:02d}:{rest // 1000:02d}.{rest % 1000:03d}'


def _track(info):
    return {'index': info.index, 'kind': info.kind, 'codec': info.codec, 'is_supported': bool(info.supported),
            'reason': info.reason or '', 'language': info.language or '', 'title': info.title or ''}


def _positive(value):
    return value if value is not None and 0 < value < math.inf else None


def _measurement(value):
    if value is None:
        return None
    try:
        return _positive(float(value))
    except OverflowError:
        return None


def _estimated_timeline(track):
    """Annex B без VUI получает рабочую частоту для навигации, у либы отмечено её происхождение."""
    return track is not None and track.extra.get('fps_from') == 'default'


def describe(session):
    """Сведения ролика словарём. Неизвестные числовые параметры — None."""
    info = session.info
    track = info.video_tracks[0] if info.video_tracks else None
    video = track.format if track is not None else None
    estimated = _estimated_timeline(track)
    duration = None if estimated else _measurement(info.duration)
    if duration is not None and not math.isfinite(duration * 1000.0):
        duration = None
    return {'container': info.container, 'duration_s': duration,
            'width_px': _positive(video.width) if video else None,
            'height_px': _positive(video.height) if video else None,
            'frame_rate_fps': _measurement(video.fps) if video and not estimated else None,
            'frame_count': _positive(info.frame_count),
            'tracks': [_track(t) for t in info.video_tracks + info.audio_tracks + info.subtitle_tracks],
            'is_decodable': bool(info.video_tracks) and session.video_status is None,
            'has_subtitles': any(t.supported for t in info.subtitle_tracks), 'error': ''}


#: Компактный обзор оставляет длинный перечень дорожек явному video_info.
OVERVIEW_TRACK_LIMIT = 4
OVERVIEW_SUMMARY = 'video_audio.overview_summary'


def _track_label(number, track):
    language = (track.language or '')[:20]
    if not language or language.casefold() == 'und' or not language.isascii() \
            or not language.replace('-', '').isalnum():
        language = 'unknown language'
    codec = (track.codec or '')[:20]
    if not codec or not codec.isascii() or any(not (char.isalnum() or char in '._-/') for char in codec):
        codec = 'unknown codec'
    return f'{number} ({language}, {codec})'


def _track_list(label, tracks):
    if not tracks:
        return f'{label}: none.'
    shown = ', '.join(_track_label(number, track)
                      for number, track in enumerate(tracks[:OVERVIEW_TRACK_LIMIT]))
    remaining = len(tracks) - OVERVIEW_TRACK_LIMIT
    if remaining > 0:
        shown += f', and {remaining} more'
    return f'{label}: {shown}.'


def _overview(info, *, interval=None, subtitles=False):
    if info is None:
        return 'Duration unknown. Audio and subtitle tracks unknown.'
    estimated = info.video_tracks and _estimated_timeline(info.video_tracks[0])
    duration = None if estimated else _measurement(info.duration)
    if interval is not None:
        start, end = interval
        known = duration is not None and start <= end
        times = f'Sampled {clock(start)} to {clock(end)}.' if known else 'Sampled interval unknown.'
    else:
        times = f'Duration {clock(duration)}.' if duration is not None else 'Duration unknown.'
    tracks = ' ' + _track_list('Audio tracks', info.audio_tracks) + ' ' + _track_list(
        'Subtitle tracks', info.subtitle_tracks)
    return times + tracks + (' Frame captions use subtitle track 0.' if subtitles else '')


class OverviewSession(SingleShotSession):
    """Сведения из контейнера для запроса, в который не попали кадры."""

    def process(self, input, parameters):
        try:
            with _open(input, parameters, video=None) as session:
                info = session.info
        except microvideo.DecodeError:
            info = None
        return TextChunk(f'Video {input.visible_name!r}. No video frames or audio are attached. '
                         f'{_overview(info)} Use video_info for details or select a track by its '
                         'zero-based number with video_extract_audio or video_subtitles.', type_hint='text/plain')


def broken(error):
    """Сведения ролика, чей контейнер либа не разобрала: пусто, кадры не читаются, `error` — почему."""
    return {'container': '', 'duration_s': None, 'width_px': None, 'height_px': None, 'frame_rate_fps': None,
            'frame_count': None, 'tracks': [], 'is_decodable': False, 'has_subtitles': False,
            'error': type(error).__name__}


class InfoSession(SingleShotSession):
    """Сведения целиком (`measure` = `all`) или один показатель (`{value: …}`)."""

    @_video_input
    def process(self, input, parameters):
        what = parameters['measure']
        try:
            with _open(input, parameters, video=None if what == 'tracks' else 0) as session:
                found = describe(session)
        except microvideo.DecodeError as error:
            if what not in ('all', 'is_decodable', 'has_subtitles'):
                raise
            # Битый или неразобранный контейнер: «кадры не читаются, субтитров нет» — честный ответ на эти вопросы
            # (политика инференса даст плашку); числа без контейнера не посчитать — там ошибка.
            found = broken(error)
        if what == 'all':
            return found
        if what == 'duration_ms':
            seconds = found['duration_s']
            return {'value': None if seconds is None else seconds * 1000.0}
        if what == 'tracks':
            return {'container': found['container'], 'tracks': found['tracks']}
        return {'value': found[{'width': 'width_px', 'height': 'height_px', 'frame_rate': 'frame_rate_fps'}
                               .get(what, what)]}


def sound_of(frame, view, duration):
    """Звук отрезка (`AudioFrame` — дорожки раздельно) → звук microaudio."""
    roles = list(frame.format.channel_roles or ()) if frame.format is not None else []
    tracks = []
    for index, samples in enumerate(frame.samples):
        role = roles[index] if index < len(roles) else ('mono' if len(frame.samples) == 1 else f'channel_{index + 1}')
        tracks.append(microaudio.Track(bytearray(samples), view.sample_rate, view.sample_format, channel_role=role))
    if frame.pts is None or frame.pts < 0:
        timeline = {'time_basis': 'fragment'}
    else:
        # audio.read() rounds both boundaries to this grid before decoding.
        first_sample = round(frame.pts * view.sample_rate)
        timeline = {'time_basis': 'video', 'time_origin_ms': first_sample * 1000.0 / view.sample_rate,
                    'source_duration_ms': float(duration) * 1000.0 if duration and duration > 0 else None}
    return microaudio.Sound(tracks, extra=timeline)


def cues_text(cues, start=0.0):
    """Реплики текстом: строка — `[начало → конец] текст`."""
    lines = []
    for cue in cues:
        text = ' '.join((cue.plain or '').split())
        if text:
            lines.append(f'[{clock(_seconds(cue.start) + start)} → {clock(_seconds(cue.end) + start)}] {text}')
    return '\n'.join(lines)


def _span(parameters):
    start = parameters.get('from_s', 0.0) or 0.0
    end = parameters.get('to_s', -1.0)
    return (start if start > 0 else None), (end if end is not None and end >= 0 else None)


def _is_track(wanted, number, track):
    """Дорожка по номеру среди дорожек своего типа (с 0) или по языку."""
    if wanted.isdigit():
        return int(wanted) == number
    return (track.language or '').casefold() == wanted.casefold()


def _track_chunk(chunk, number, packet_bounds=None):
    meta = {'index': number}
    if packet_bounds is not None:
        start_s, end_s = packet_bounds
        meta.update(packet_start_s=float(start_s), packet_end_s=None if end_s is None else float(end_s))
    chunk.meta.set(AREA_SEMILOCAL, pcm.VIDEO_TRACK_KEY, meta)
    return chunk


def _track_as_is(input, parameters, number, start, end):
    """Звуковая дорожка «как есть» — чанком её кодека без декодирования (решение владельца 03.11: «звук пусть остаётся
    каким был»; AAC → ADTS, MP3, Opus → Ogg, FLAC, PCM → WAV); кодек файлом не отдаётся (Vorbis, AC-3, звук TS) —
    `None`, дорожка идёт сырьём."""
    with _open(input, parameters, video=None, audio=number, audio_mode='as_is') as session:
        try:
            track = session.audio_file(start, end)
            if not track.packets:
                raise EffectorInputError('video_audio.audio_track_empty')
            data = b''.join(track.chunks())
        except microvideo.UnsupportedError:
            return None
    return _track_chunk(DetachedBinaryChunk(data, type_hint=track.mime, extension=track.extension),
                        number, (track.start, track.end if track.end_known else None))


class ExtractSession(SingleShotSession):
    """Разбор контейнера: звуковые дорожки — чанками их собственного кодека, как есть (не отдаётся файлом — сырьём),
    субтитры текстом; `with_images` — ещё и кадры картинкой (не больше
    `max_images` равномерно по отрезку, как у ключевых кадров; конвенция извлекателей ТЗ §3.6); `track` (номер или
    язык) — только эта звуковая дорожка, без субтитров и кадров."""

    @_video_input
    def process(self, input, parameters):
        start, end = _span(parameters)
        with _open(input, parameters, video=None) as probe:
            info = probe.info
        made = []
        wanted = str(parameters.get('track') or '').strip()
        selected = [(number, track) for number, track in enumerate(info.audio_tracks)
                    if not wanted or _is_track(wanted, number, track)]
        if wanted and not selected:
            raise EffectorInputError('video_audio.audio_track_missing')
        if parameters.get('with_images') and parameters.get('max_images', 0) > 0 and not wanted and info.video_tracks:
            try:
                made.extend(_frames(input, parameters, parameters['max_images'], with_subtitles=False))
            except VideoInputError:
                # Кадры этого ролика не декодируются (не H.264 8 бит 4:2:0) — звук и субтитры всё равно отдаются, а
                # причина — строкой, чтобы получатель не принял отсутствие кадров за пустое видео.
                made.append(TextChunk('[no frames could be decoded]', type_hint='text/plain'))
        audio_end = end
        if info.duration is not None and info.duration > 0 and end is not None:
            audio_end = min(end, info.duration)
        failure = 'video_audio.audio_track_unreadable'
        for number, track in selected:
            if info.duration is not None and 0 < info.duration <= (start or 0):
                failure = 'video_audio.audio_track_empty'
                break
            try:
                if not parameters.get('decode_audio'):
                    kept = _track_as_is(input, parameters, number, start, audio_end)
                    if kept is not None:
                        made.append(kept)
                        continue
                if not track.supported:
                    continue
                with _open(input, parameters, video=None, audio=number) as session:
                    if session.audio is None:
                        continue
                    frame = session.audio.read(start, audio_end)
                    if not frame.sample_count:
                        failure = 'video_audio.audio_track_empty'
                        continue
                    sound = sound_of(frame, session.audio, info.duration)
            except EffectorInputError as error:
                if error.text != 'video_audio.audio_track_empty':
                    raise
                failure = error.text
                continue
            except microvideo.UnsupportedError:
                continue
            sound.source_format = track.codec
            made.append(_track_chunk(pcm.to_chunk(sound), number))
        if wanted and not made:
            raise EffectorInputError(failure)
        for number, track in enumerate(info.subtitle_tracks):
            if not track.supported or wanted:
                continue
            with _open(input, parameters, video=None, subtitles=number) as session:
                text = cues_text(session.subtitles.cues(start, end))
            if text:
                made.append(TextChunk(text, type_hint='text/plain'))
        return made


class SubtitlesSession(SingleShotSession):
    """Реплики одной дорожки субтитров (номер или язык) с временами."""

    @_video_input
    def process(self, input, parameters):
        start, end = _span(parameters)
        with _open(input, parameters, video=None) as probe:
            tracks = probe.info.subtitle_tracks
        wanted = str(parameters.get('track') or '').strip()
        number = 0
        if wanted:
            if wanted.isdigit():
                number = int(wanted)
            else:
                matches = [i for i, t in enumerate(tracks) if (t.language or '').casefold() == wanted.casefold()]
                if not matches:
                    raise VideoInputError(f'no subtitle track in language {wanted!r}')
                number = matches[0]
        if not 0 <= number < len(tracks):
            raise VideoInputError(f'the video has {len(tracks)} subtitle track(s), #{number} does not exist')
        with _open(input, parameters, video=None, subtitles=number) as session:
            return TextChunk(cues_text(session.subtitles.cues(start, end)), type_hint='text/plain')


def _caption(session, pts):
    if pts is None or session.subtitles is None:
        return ''
    return ' '.join(' '.join((cue.plain or '').split()) for cue in session.subtitles.at(pts)).strip()


def _picture(image):
    frame = microimg.make_frame(image.width, image.height, 'bgr8', bytes(image.to_bgr()))
    return microimg.convert(frame, 'bgra8')


class KeyframesSession(SingleShotSession):
    """N кадров равномерно по отрезку ролика, перемоткой к ближайшему ключевому кадру."""

    @_video_input
    def process(self, input, parameters):
        with_subtitles = bool(parameters.get('subtitles', False))
        made = _frames(input, parameters, parameters['count'], with_subtitles)
        return made if with_subtitles else made[0]


def _frames(input, parameters, count, with_subtitles):
    """`[картинка кадров]` (+ текст субтитров всего ролика при `with_subtitles`): `count` кадров равномерно по отрезку
    `from_s`…`to_s`, перемоткой к ближайшему ключевому (`exact` — к точному); кадры другого размера отбрасываются."""
    with _open(input, parameters, subtitles=0) as session:
        start, end = _frame_range(session, parameters)
        picked = list(_selected_frames(session, parameters, count, start, end))
        info = session.info
    made = _frame_strip(picked, end)
    text = ''
    if with_subtitles and info.subtitle_tracks:
        # Кадры + субтитры всего ролика отдельным текстом (сжатие ленты).
        with _open(input, parameters, video=None, subtitles=0) as subtitles:
            if subtitles.subtitles is not None:
                text = cues_text(subtitles.subtitles.cues(None, None))
    summary = _overview(info, interval=(start, end), subtitles=any(frame.caption for frame in picked))
    made.meta.set(AREA_SEMILOCAL, OVERVIEW_SUMMARY, summary + ' Audio is separate. Use video_extract_audio or '
                  'video_subtitles with a zero-based track number for a narrower interval.')
    if not text:
        return [made]
    label = _track_label(0, info.subtitle_tracks[0])
    return [made, TextChunk(f'Subtitle track {label} from the video. Container timestamps.\n{text}',
                            type_hint='text/plain')]


def _frame_range(session, parameters):
    if session.video_status is not None:
        raise VideoInputError(f'the frames cannot be decoded: {session.video_status}')
    duration = _seconds(session.info.duration)
    start, end = _span(parameters)
    return start or 0.0, min(end, duration) if end is not None else duration


@dataclass(frozen=True)
class _SelectedFrame:
    pts: Fraction | None
    picture: microimg.Frame
    time_s: float | None
    caption: str


def _selected_frames(session, parameters, count, start, end):
    count = max(1, int(count))
    estimated = _estimated_timeline(session.info.video_tracks[0])
    seen, size = set(), None
    for index in range(count):
        at = start + (end - start) * (index + 0.5) / count
        session.seek(at, exact=parameters.get('exact', False))
        image = session.video.read()
        if image is None:
            continue
        pts = image.pts
        key = (pts, image.index if pts is None else None)
        if key in seen:
            continue
        seen.add(key)
        dimensions = (image.width, image.height)
        if size is None:
            size = dimensions
        if dimensions == size:
            actual = None if estimated else pts
            time_s = _seconds(actual) if actual is not None else None
            yield _SelectedFrame(pts, _picture(image), time_s, _caption(session, actual))


def _frame_strip(picked, end):
    if not picked:
        raise VideoInputError('no frame could be read from the video')
    first = picked[0].picture
    times = [frame.pts for frame in picked]
    durations = None
    if len(times) > 1 and None not in times:
        durations = [max(1, round((following - at) * 1000)) for at, following in zip(times, times[1:] + [end])]
    captions = [[frame.time_s, frame.caption] for frame in picked]
    return rawimage.to_chunk(first.width, first.height, [frame.picture.data for frame in picked], durations,
                             source_format='video', captions=captions)


def _preview(frame, at):
    width, height = frame.width, frame.height
    side = max(width, height)
    if side > storyboard.PREVIEW_SIDE:
        frame = microimg.resize(frame, max(1, round(width * storyboard.PREVIEW_SIDE / side)),
                                max(1, round(height * storyboard.PREVIEW_SIDE / side)))
    preview = DetachedBinaryChunk(microimg.encode_png(frame), type_hint='image/png', extension='png')
    preview.meta.set(AREA_SEMILOCAL, storyboard.TIME_KEY, at)
    return preview


def _storyboard_frames(input, parameters):
    picked = []
    with _open(input, parameters, subtitles=0) as session:
        start, end = _frame_range(session, parameters)
        for frame in _selected_frames(session, parameters, parameters['count'], start, end):
            picked.append(frame)
            yield _preview(frame.picture, frame.time_s)
    yield _frame_strip(picked, end)


class _VideoStreamSession(EffectorSession):
    """Поток кадров: генератор владеет сессией декода и закрывает её при отмене."""
    def open(self, input):
        self.input = input
        self.stream = None

    def setup(self, parameters):
        self.close()
        self.stream = self.frames(self.input, parameters)

    @_video_input
    def next(self):
        return next(self.stream, END_OF_STREAM)

    def close(self):
        if self.stream is not None:
            self.stream.close()


class StoryboardSession(_VideoStreamSession):
    """Превью отобранных кадров по одному, затем многокадровое сырьё для итогового коллажа."""

    frames = staticmethod(_storyboard_frames)


def _crop_frame(image, crop):
    x, y, width, height = crop
    if x + width > image.width or y + height > image.height:
        raise EffectorInputError('video_audio.frame_crop_outside')
    # Декодер держит полный кадр в своём окне. Цветовое преобразование читает видимую область копии описания.
    cropped = copy(image)
    cropped.crop_x += x
    cropped.crop_y += y
    cropped.width, cropped.height = width, height
    return cropped


def _frame_samples(input, parameters):
    times, crop = parameters['times_s'], parameters['crop']
    if not times or not all(type(at) in (int, float) and 0 <= at < math.inf for at in times):
        raise EffectorInputError('video_audio.frame_times_required')
    if crop and not frame_sampling.valid_crop(crop):
        raise EffectorInputError('video_audio.frame_crop_format')
    with _open(input, parameters) as session:
        if session.video_status is not None:
            raise EffectorInputError('video_audio.frame_decode_unavailable')
        estimated = _estimated_timeline(session.info.video_tracks[0])
        # Движение вперёд сохраняет курсор декодера внутри GOP. Номер возвращает результат на место в ответе.
        for index, at in sorted(enumerate(times), key=lambda item: item[1]):
            session.seek(at, exact=True)
            frame = session.read()
            if frame is None or frame.video is None:
                raise EffectorInputError('video_audio.frame_decode_unavailable')
            image = frame.video
            pts = _seconds(image.pts) if image.pts is not None and not estimated else None
            picture = _picture(_crop_frame(image, crop) if crop else image)
            if parameters['png']:
                chunk = DetachedBinaryChunk(microimg.encode_png(picture), type_hint='image/png', extension='png')
            else:
                chunk = rawimage.to_chunk(picture.meta.width, picture.meta.height, [picture.data],
                                          source_format='video')
            chunk.meta.set(AREA_SEMILOCAL, frame_sampling.SAMPLE_KEY, {'index': index, 'pts_s': pts})
            yield chunk


class FrameSamplesSession(_VideoStreamSession):
    """Отдельные картинки в запрошенные моменты, с указанием фактического PTS."""

    frames = staticmethod(_frame_samples)
