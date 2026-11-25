# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тулы видео (арх §7.2): сведения, кадр, кадры, раскадровка, субтитры, звуковая дорожка, звук текстом. Резать и
пережимать видео нельзя — кодировщика видео нет; описания говорят это прямо. Снапшот-контракт у всех — «рестарт».

Одиночный кадр идёт через эффектор ключевых кадров и маршрут PNG. Точная выборка идёт отдельным потоком с PTS.
Раскадровку собирает эффектор модуля картинок (реплики субтитров в мете `frame_captions`)."""
from decimal import Decimal

from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.multimodal import EffectorExecutionError, EffectorInputError
from kernel.tools import ToolArgument
from modules.video_audio import frame_sampling, pcm, storyboard, texts
from modules.video_audio.tools.common import (GROUP_VIDEO, TIMEOUT_INFO, TIMEOUT_VIDEO, Refusal, clock, deliver,
                                              descriptor, effector, effector_input_reason, encode, flag, invoke, number,
                                              png_or_raw, png_route, refusing, seconds, text, video_input)

from modules.video_audio.tools.progress import Progress

VIDEO = ToolArgument('video', 'chunks', text('одно вложение видео; либо path', 'one video attachment; or path'),
                     optional=True)
PATH = ToolArgument('path', 'text', text('путь к видеофайлу вместо вложения',
                                         'a path to a video file instead of an attachment'), optional=True, default='')
DEST = ToolArgument('dest', 'text', text('записать результат в этот файл; пусто — вложением',
                                         'write the result to this file; empty — as an attachment'),
                    optional=True, default='')
#: Тулы с одним результатом-файлом — у них есть `dest` (кадры набором — вложениями).
_WRITERS = ('video_frame', 'video_storyboard', 'video_extract_audio')


def _optional(name, ru, en, default=''):
    return ToolArgument(name, 'text', text(ru, en), optional=True, default=default)


def _span(span):
    start = seconds(span.get('from'), 'from', 0.0)
    end = seconds(span.get('to'), 'to')
    if end is not None and end <= start:
        raise ValueError(f'to must be after from: {span.get("from")!r} .. {span.get("to")!r}')
    return {'from_s': start, 'to_s': -1.0 if end is None else end}


async def _decodable(chunk):
    if not (await invoke('analyzer_video_is_decodable', chunk))['value']:
        raise Refusal(texts.text('not_decodable', name=chunk.visible_name))


async def _frame(chunk, at, exact):
    raw = await invoke('converter_video_keyframes',
        chunk, {'count': 1, 'exact': exact, 'from_s': at, 'to_s': at})
    return await png_or_raw(raw)


@refusing
async def video_info(video=None, path=''):
    chunk = await video_input(video, path)
    found = await invoke('analyzer_video_info', chunk)
    if found['error']:
        raise Refusal(texts.text('broken', error=found['error']))
    unknown = texts.text('unknown_measurement')
    width, height = found['width_px'], found['height_px']
    size = unknown if None in (width, height) else f'{width}x{height}'
    duration, fps, frames = found['duration_s'], found['frame_rate_fps'], found['frame_count']
    tracks = []
    next_number = {}
    for track in found['tracks']:
        kind = track['kind']
        index = next_number.get(kind, 0)
        next_number[kind] = index + 1
        codec = track['codec'] if track['codec'] not in ('', '?') else unknown
        language = f' [{track["language"]}]' if track['language'] not in ('', 'und') else ''
        support = '' if track['is_supported'] else f' ({texts.text("not_supported")})'
        tracks.append(f'{kind} #{index} {codec}{language}{support}')
    return texts.text('video_info', container=found['container'], size=size,
                      duration=clock(duration) if duration is not None else unknown,
                      fps=(round(fps, 3) or fps) if fps is not None else unknown,
                      frames=frames if frames is not None else unknown,
                      decodable=texts.text('yes' if found['is_decodable'] else 'no'), tracks=', '.join(tracks) or '—')


@refusing
async def video_frame(at, exact, video=None, path='', dest=''):
    chunk = await video_input(video, path)
    await _decodable(chunk)
    return await deliver(await _frame(chunk, seconds(at, 'at', 0.0), flag(exact, 'exact')), dest)


def _times(times, span, step, limit):
    if (times or '').strip():
        found = [seconds(item.strip(), 'times') for item in times.split(',') if item.strip()]   # края — как у права
    else:
        fragment = _span(span)
        pace = number(step, 'step', 0.1, default=1.0)
        if fragment['to_s'] < 0:
            raise ValueError('give times, or to (the end of the fragment) with step')
        at = Decimal(str(fragment['from_s']))
        end = Decimal(str(fragment['to_s']))
        pace = Decimal(str(pace))
        found = []
        while at < end and len(found) <= limit:
            found.append(float(at))
            at += pace
    if len(found) > limit:
        raise Refusal(texts.text('too_many_frames', count=len(found), limit=limit))
    if not found:
        raise Refusal(texts.text('frame_times_required'))
    return found


def _video_frames(limit):
    @refusing
    async def video_frames(times, step, video=None, path='', crop='', **span):
        chosen = _times(times, span, step, limit)
        try:
            rect = frame_sampling.parse_crop(crop)
        except ValueError:
            raise Refusal(texts.text('frame_crop_format')) from None
        chunk = await video_input(video, path)
        progress = Progress()
        # Как у одиночного кадра: при доступном PNG — картинка, иначе сырьё. Пакет кодируется на стороне сеанса.
        parameters = {'times_s': chosen, 'crop': rect, 'png': png_route() is not None}
        return await progress.run(_read_frame_samples(chunk, parameters, progress), 'progress_frames')
    return video_frames


async def _read_frame_samples(chunk, parameters, progress):
    chosen = parameters['times_s']
    samples = {}
    async with effector(frame_sampling.EFFECTOR).session_async(chunk, parameters) as stream:
        async for frame in stream:
            await progress.ctx.kernel_wait_world_resumed_async()
            found, info = frame.meta.find_visible(frame_sampling.SAMPLE_KEY)
            if not found:
                raise RuntimeError('a sampled frame has no request index or timestamp')
            index, pts = info['index'], info['pts_s']
            actual = texts.text('unknown_measurement') if pts is None else clock(pts)
            label = texts.text('frame_sample', index=index + 1, requested=clock(chosen[index]), actual=actual)
            label = TextChunk(label, type_hint='text/plain')
            samples[index] = (label, frame)
            progress.show('progress_items', done=len(samples), total=len(chosen))
    if len(samples) != len(chosen):
        raise RuntimeError('frame sampling ended before returning all requested frames')
    return [part for index in range(len(chosen)) for part in samples[index]]


@refusing
async def video_storyboard(count, video=None, path='', dest='', **span):
    chunk = await video_input(video, path)
    parameters = _span(span) | {'count': int(number(count, 'count', 1, 64))}
    stage = 'storyboard_extract_failed'
    frame_count = 0
    try:
        await _decodable(chunk)
        progress = Progress()
        raw, frame_count = await progress.run(_read_storyboard(chunk, parameters, progress), 'progress_frames')
        collage = effector('processor_image_storyboard')
        if collage is not None:
            stage = 'storyboard_assemble_failed'
            progress = Progress()
            await progress.ctx.kernel_wait_world_resumed_async()
            progress.show('storyboard_assembling', immediate=True, count=frame_count)
            raw = await progress.run(collage.invoke_async(raw), 'progress_storyboard')
        stage = 'storyboard_encode_failed'
        image = await png_or_raw(raw)
        stage = 'storyboard_write_failed'
        return await deliver(image, dest)
    except Refusal as refusal:
        reason = str(refusal)
    except EffectorInputError as error:
        reason = _storyboard_input_reason(error)
    except EffectorExecutionError:
        reason = texts.text('operator_diagnostics')
    return texts.text(stage, count=frame_count, reason=reason)


def _storyboard_input_reason(error):
    code, _, details = error.text.partition(':')
    if code == 'images.storyboard_input_limit':
        size, _, limit = details.partition(':')
        if all(value.isascii() and value.isdecimal() for value in (size, limit)):
            return texts.text('storyboard_input_limit', size=size, limit=limit)
    return effector_input_reason(error, fallback='effector_input_rejected')


async def _read_storyboard(chunk, parameters, progress):
    frame_number = 0
    async with effector(storyboard.EFFECTOR).session_async(chunk, parameters) as stream:
        async for frame in stream:
            await progress.ctx.kernel_wait_world_resumed_async()
            if frame.type_hint == 'image/bgra8':
                return frame, frame_number
            frame_number += 1
            if progress.activity is not None:
                found, at = frame.meta.find_visible(storyboard.TIME_KEY)
                if not found:
                    raise RuntimeError('a storyboard preview has no timestamp')
                time = texts.text('unknown_measurement') if at is None else clock(at)
                label = TextChunk(texts.text('storyboard_preview', index=frame_number, time=time))
                progress.activity.feed.add_message_atomic(Message((label, frame), author=progress.activity.id))
                progress.clock.restart()
    raise RuntimeError('the storyboard stream ended without the frame strip')


@refusing
async def video_subtitles(track, video=None, path='', **span):
    chunk = await video_input(video, path)
    made = await invoke('converter_video_subtitles', chunk, _span(span) | {'track': track or ''})
    return made.text or texts.text('no_subtitles')


async def _track(chunk, track, span, *, decode):
    """Тул всегда выбирает дорожку. Пустой выбор — первая звуковая дорожка."""
    wanted = (track or '').strip() or '0'
    params = span | {'track': wanted, 'decode_audio': decode}
    try:
        made = await invoke(f'converter_video_{_container(chunk)}_extract', chunk, params)
    except EffectorInputError as error:
        if error.text == 'video_audio.audio_track_empty':
            raise Refusal(texts.text('audio_track_empty', name=chunk.visible_name, track=wanted)) from None
        if error.text not in ('video_audio.audio_track_missing', 'video_audio.audio_track_unreadable'):
            raise
        info = await invoke('analyzer_video_tracks', chunk)
        audio = [entry for entry in info['tracks'] if entry['kind'] == 'audio']
        tracks = ', '.join(f'#{number} {entry["codec"]}' +
                           (f' [{entry["language"]}]' if entry['language'] else '')
                           for number, entry in enumerate(audio))
        key = 'no_audio_track' if error.text == 'video_audio.audio_track_missing' else 'audio_track_unreadable'
        raise Refusal(texts.text(key, name=chunk.visible_name, track=wanted, tracks=tracks or '—')) from None
    return made[0]


#: `format` тула `video_extract_audio`: WAV (декод) или дорожка как есть.
EXTRACT_FORMATS = ('wav', 'copy')
#: Подсказка дорожки как есть → имя кодека для отказа.
CODECS = {'audio/aac': 'AAC', 'audio/mpeg': 'MP3', 'audio/ogg': 'Opus', 'audio/flac': 'FLAC', 'audio/wav': 'WAV'}


def _extension_of(dest):
    name = dest.strip().replace('\\', '/').rsplit('/', 1)[-1]
    return name.rsplit('.', 1)[-1].casefold() if '.' in name else ''


def _container(chunk):
    name = {'video/mp4': 'mp4', 'video/quicktime': 'quicktime', 'video/x-matroska': 'x_matroska',
            'video/webm': 'webm', 'video/mp2t': 'mp2t'}.get(chunk.type_hint)
    if name is None:
        raise Refusal(texts.text('audio_extract_container', name=chunk.visible_name))
    return name


@refusing
async def video_extract_audio(track, format, video=None, path='', dest='', **span):
    kind = (format or 'wav').strip().casefold()
    if kind not in EXTRACT_FORMATS:
        raise ValueError(f'format: wav or copy, got {format!r}')
    chunk = await video_input(video, path)
    found = await _track(chunk, track, _span(span), decode=kind == 'wav')
    if kind == 'copy' and found.type_hint in CODECS:
        wanted = _extension_of(dest) if (dest or '').strip() else ''
        allowed = {found.extension} | ({'ogg'} if found.extension == 'opus' else set()) \
            | ({'wave'} if found.extension == 'wav' else set())
        if wanted and wanted not in allowed:
            raise Refusal(texts.text('copy_extension', codec=CODECS[found.type_hint], extension=found.extension))
        made = await deliver(found, dest)
        if isinstance(made, str):
            _, bounds = found.meta.find_visible(pcm.VIDEO_TRACK_KEY)
            end = bounds['packet_end_s']
            made += '\n' + texts.text('video_packet_time', track=bounds['index'],
                                      start=clock(bounds['packet_start_s']),
                                      end=clock(end) if end is not None else texts.text('unknown_measurement'))
        return made
    made = await deliver(await encode(found, None, 'wav'), dest)
    if kind == 'copy':
        note = texts.text('copy_raw')
        return f'{note}\n{made}' if isinstance(made, str) else (TextChunk(note), made)
    return made


@refusing
async def video_audio_text(track, musical, video=None, path='', **span):
    chunk = await video_input(video, path)
    params = _span(span)
    raw = await _track(chunk, track, params, decode=True)
    info = pcm.info(raw)
    _, selected = raw.meta.find_visible(pcm.VIDEO_TRACK_KEY)
    if info.get('time_basis') == 'video':
        start = info['time_origin_ms']
        note = texts.text('video_pcm_time', track=selected['index'], start=clock(start / 1000.0),
                          end=clock((start + info['duration_ms']) / 1000.0), rate=info['sample_rate_hz'])
    else:
        end = params['to_s']
        note = texts.text('video_fragment_time', track=selected['index'], start=clock(params['from_s']),
                          end=clock(end) if end >= 0 else texts.text('until_end'))
    made = await invoke('converter_audio_spectrogram_text', raw, {'musical': flag(musical, 'musical')})
    return f'{note}\n\n{made.text}'


def tools(settings):
    span = (_optional('from', 'начало (секунды или чч:мм:сс.доли); пусто — с начала',
                      'start (seconds or hh:mm:ss.ff); empty — from the beginning'),
            _optional('to', 'конец; пусто — до конца', 'end; empty — to the end'))
    track = _optional('track', 'дорожка: номер (с 0) или язык; пусто — первая',
                      'track: a number (from 0) or a language; empty — the first')

    def d(name, ru, en, arguments, timeout=TIMEOUT_VIDEO):
        arguments = tuple(arguments)
        if arguments and arguments[0] is VIDEO:
            arguments = (VIDEO, PATH) + arguments[1:]
        if name in _WRITERS:
            arguments += (DEST,)
        return descriptor(name, text(ru, en), arguments, group=GROUP_VIDEO, timeout=timeout)

    return (
        (d('video_info', 'Сведения о ролике: контейнер, длительность, размер кадра, частота кадров, дорожки с '
                         'кодеками, читаются ли кадры. Резать и пережимать видео нельзя — кодировщика видео нет.',
           'Facts about a clip: container, duration, frame size, frame rate, tracks with codecs, whether the frames '
           'can be decoded. Video cannot be cut or re-encoded — there is no video encoder.', (VIDEO,), TIMEOUT_INFO),
         video_info),
        (d('video_frame', 'Кадр по времени картинкой (png). exact=false (умолчание) — ближайший ключевой кадр, '
                          'быстро; true — точно.',
           'A frame at a time as a picture (png). exact=false (default) takes the nearest key frame, fast; true is '
           'exact.',
           (VIDEO, ToolArgument('at', 'text', text('время кадра', 'the time of the frame')),
            _optional('exact', 'true — точно, false — быстро', 'true: exact, false: fast', 'false'))), video_frame),
        (d('video_frames', f'Точные кадры по списку времён (times через запятую) или шагом step во фрагменте from–to. '
                           f'У каждой картинки время запроса и время кадра, если оно известно. Максимум '
                           f'{settings.frames.max_per_call} кадров.',
           f'Exact frames by a list of times (times, comma-separated) or every step seconds in the fragment from–to. '
           f'Each picture includes the requested time and the frame time, when known. At most '
           f'{settings.frames.max_per_call} frames.',
           (VIDEO, _optional('times', 'времена через запятую', 'times separated by commas')) + span +
           (_optional('step', 'шаг, секунды (не меньше 0.1)', 'step, seconds (0.1 or more)'),
            _optional('crop', 'область кадра WxH или WxH+X+Y, пиксели; пусто — весь кадр',
                      'frame region WxH or WxH+X+Y, in pixels; empty: the whole frame'))),
         _video_frames(settings.frames.max_per_call)),
        (d('video_storyboard', 'Раскадровка фрагмента: count точек отбора равномерно. Превью уникальных кадров '
                               'появляются в ленте тула по мере чтения. Итог — одна картинка с временами и субтитрами.',
           'A fragment storyboard with count evenly spaced sampling points. Previews of unique frames appear in '
           'the tool feed as they are read. The result is one picture with timestamps and subtitles.',
           (VIDEO,) + span + (_optional('count', 'точек отбора (1–64)', 'sampling points (1–64)',
                                        str(settings.keyframes.count)),)),
         video_storyboard),
        (d('video_subtitles', 'Субтитры фрагмента с временами, текстом; дорожка — номер или язык.',
           'Subtitles of a fragment with times, as text; the track is a number or a language.',
           (VIDEO,) + span + (track,)), video_subtitles),
        (d('video_extract_audio', 'Звуковую дорожку фрагмента — в ленту звуком: WAV (умолчание) или format=copy — как '
                                  'есть, в её кодеке без перекодирования (AAC — .aac, MP3 — .mp3, Opus — .opus, FLAC — '
                                  '.flac, PCM — .wav; в десятки раз легче WAV). Кодек, который так не отдаётся (Vorbis, '
                                  'AC-3, звук TS), — WAV.',
           'The audio track of a fragment — into the feed as audio: WAV (default) or format=copy — as is, in its own '
           'codec without re-encoding (AAC — .aac, MP3 — .mp3, Opus — .opus, FLAC — .flac, PCM — .wav; tens of times '
           'lighter than WAV). A codec that cannot be exported so (Vorbis, AC-3, TS audio) comes as WAV.',
           (VIDEO, track) + span + (_optional('format', 'wav (умолчание) или copy — дорожка как есть в её кодеке',
                                              'wav (default) or copy — the track as is in its own codec', 'wav'),)),
         video_extract_audio),
        (d('video_audio_text', 'Звук фрагмента ролика текстом (спектрограмма: частоты, громкость, атаки) — для модели, '
                               'которая не слышит.',
           'The audio of a clip fragment as text (a spectrogram: frequencies, loudness, onsets) — for a model that '
           'cannot hear.',
           (VIDEO, track) + span + (_optional('musical', 'true — ноты и темп', 'true: notes and tempo', 'false'),)),
         video_audio_text),
    )
