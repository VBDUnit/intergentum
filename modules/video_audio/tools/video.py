# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тулы видео (арх §7.2): сведения, кадр, кадры, раскадровка, субтитры, звуковая дорожка, звук текстом. Резать и
пережимать видео нельзя — кодировщика видео нет; описания говорят это прямо. Снапшот-контракт у всех — «рестарт».

Кадры — эффектором ключевых кадров модуля (сырьё `image/bgra8`), дальше png маршрутом ядра; раскадровка — эффектором
раскадровки модуля картинок по имени (реплики субтитров в подписях — мета `frame_captions`); нет его — кадры сырьём."""
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.tools import ToolArgument
from modules.video_audio import storyboard, texts
from modules.video_audio.tools.common import (GROUP_VIDEO, TIMEOUT_INFO, TIMEOUT_VIDEO, Refusal, clock, deliver,
                                              descriptor, effector, encode, flag, invoke, number, png_or_raw, raw_of, refusing,
                                              seconds, text, video_input)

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
    tracks = ', '.join(f'{t["kind"]} {t["codec"]}' + (f' [{t["language"]}]' if t['language'] not in ('', 'und')
                                                       else '') + ('' if t['is_supported'] else
                                                                   f' ({texts.text("not_supported")})')
                       for t in found['tracks'])
    return texts.text('video_info', container=found['container'], duration=clock(found['duration_s']),
                      width=found['width_px'], height=found['height_px'], fps=round(found['frame_rate_fps'], 3),
                      frames=found['frame_count'], decodable=texts.text('yes' if found['is_decodable'] else 'no'),
                      tracks=tracks or '—')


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
        found, at = [], fragment['from_s']
        while at < fragment['to_s'] and len(found) <= limit:
            found.append(at)
            at += pace
    if len(found) > limit:
        raise Refusal(texts.text('too_many_frames', count=len(found), limit=limit))
    return found


def _video_frames(limit):
    @refusing
    async def video_frames(times, step, video=None, path='', **span):
        chunk = await video_input(video, path)
        await _decodable(chunk)
        chosen = _times(times, span, step, limit)
        frames = []
        progress = Progress()
        for at in chosen:
            await progress.ctx.kernel_wait_world_resumed_async()
            frames.append(await _frame(chunk, at, True))
            progress.show('progress_items', done=len(frames), total=len(chosen))
        return frames
    return video_frames


@refusing
async def video_storyboard(count, video=None, path='', dest='', **span):
    chunk = await video_input(video, path)
    await _decodable(chunk)
    parameters = _span(span) | {'count': int(number(count, 'count', 1, 64))}
    progress = Progress()
    raw = await progress.run(_read_storyboard(chunk, parameters, progress), 'progress_frames')
    collage = effector('processor_image_storyboard')
    if collage is not None:
        raw = await collage.invoke_async(raw)
    return await deliver(await png_or_raw(raw), dest)


async def _read_storyboard(chunk, parameters, progress):
    frame_number = 0
    async with effector(storyboard.EFFECTOR).session_async(chunk, parameters) as stream:
        async for frame in stream:
            await progress.ctx.kernel_wait_world_resumed_async()
            if frame.type_hint == 'image/bgra8':
                return frame
            if progress.activity is not None:
                frame_number += 1
                found, at = frame.meta.find_visible(storyboard.TIME_KEY)
                if not found:
                    raise RuntimeError('a storyboard preview has no timestamp')
                label = TextChunk(texts.text('storyboard_preview', index=frame_number, time=clock(at)))
                progress.activity.feed.add_message_atomic(Message((label, frame), author=progress.activity.id))
                progress.clock.restart()
    raise RuntimeError('the storyboard stream ended without the frame strip')


@refusing
async def video_subtitles(track, video=None, path='', **span):
    chunk = await video_input(video, path)
    made = await invoke('converter_video_subtitles', chunk, _span(span) | {'track': track or ''})
    return made.text or texts.text('no_subtitles')


async def _track(chunk, track, span):
    """Звуковая дорожка извлекателем — как есть (AAC, MP3, Opus, FLAC, WAV), а где кодек файлом не отдаётся — сырьём."""
    made = await invoke(f'converter_video_{_container(chunk)}_extract', chunk, _span(span) | {'track': track or ''})
    sounds = [part for part in made if (part.type_hint or '').startswith('audio/')]
    if not sounds:
        raise Refusal(texts.text('no_audio_track', name=chunk.visible_name, track=track or '0', count=0))
    return sounds[0]


async def _audio_track(chunk, track, span):
    """Дорожка сырьём — для обработки и анализа (декодер модуля, если извлекатель отдал её в кодеке)."""
    raw, _ = await raw_of(await _track(chunk, track, span))
    return raw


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
        raise Refusal(texts.text('no_audio_track', name=chunk.visible_name, track='0', count=0))
    return name


@refusing
async def video_extract_audio(track, format, video=None, path='', dest='', **span):
    kind = (format or 'wav').strip().casefold()
    if kind not in EXTRACT_FORMATS:
        raise ValueError(f'format: wav or copy, got {format!r}')
    chunk = await video_input(video, path)
    found = await _track(chunk, track, span)
    if kind == 'copy' and found.type_hint in CODECS:
        wanted = _extension_of(dest) if (dest or '').strip() else ''
        allowed = {found.extension} | ({'ogg'} if found.extension == 'opus' else set()) \
            | ({'wave'} if found.extension == 'wav' else set())
        if wanted and wanted not in allowed:
            raise Refusal(texts.text('copy_extension', codec=CODECS[found.type_hint], extension=found.extension))
        return await deliver(found, dest)
    raw, _ = await raw_of(found)
    made = await deliver(await encode(raw, None, 'wav'), dest)
    if kind == 'copy':
        note = texts.text('copy_raw')
        return f'{note}\n{made}' if isinstance(made, str) else made
    return made


@refusing
async def video_audio_text(track, musical, video=None, path='', **span):
    chunk = await video_input(video, path)
    sound = await _audio_track(chunk, track, span)
    made = await invoke('converter_audio_spectrogram_text', sound, {'musical': flag(musical, 'musical')})
    return made.text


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
        (d('video_frames', f'Набор кадров картинками: по списку времён (times через запятую) или шагом step во '
                           f'фрагменте from–to. Не больше {settings.frames.max_per_call} кадров за вызов.',
           f'A set of frames as pictures: by a list of times (times, comma-separated) or every step seconds in the '
           f'fragment from–to. At most {settings.frames.max_per_call} frames per call.',
           (VIDEO, _optional('times', 'времена через запятую', 'times separated by commas')) + span +
           (_optional('step', 'шаг, секунды (не меньше 0.1)', 'step, seconds (0.1 or more)'),)),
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
