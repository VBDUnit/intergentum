# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сырой звук конвейера (арх §6, §15): чанк `audio/pcm_<формат>` (`u8`, `s16`, `s24`, `s32`, `f32`, `f64`). В теле —
только отсчёты дорожек одна за другой (дорожка — один канал, как `Track` либы; порядок дорожек — порядок каналов),
сведения — в мете чанка `video_audio.pcm` (полулокальный ключ, писатель — модуль видео и звука):

- `sample_rate_hz` — частота дискретизации;
- `sample_format` — формат отсчёта (как в подсказке типа);
- `tracks` — список дорожек `{samples: число отсчётов, role: роль канала}`;
- `duration_ms` — длительность самой длинной дорожки, миллисекунды (float);
- `source_format` — из какого формата раскодирован (`wav`, `mp3`, …; пусто — сгенерирован или собран).
- `time_origin_ms`, `source_duration_ms`, `time_basis` — необязательная шкала отсчётов;
  для кодированных вложений переносится отдельной метой `video_audio.audio_timeline`.

Сырого звука без этой меты нет: эффекторы отказывают «сведения о сыром звуке не найдены» (арх §6). Сторона без ядра:
файл импортируют процесс системы и воркер пула."""
from kernel.entities.meta import AREA_SEMILOCAL
from kernel.serialization.structural.detached_chunk import DetachedBinaryChunk
from modules.video_audio import formats
from modules.video_audio.lib import microaudio
from modules.video_audio.lib.microaudio.core.common import TIMELINE_FIELDS, window_timeline

PCM_KEY = 'video_audio.pcm'
TIMELINE_KEY = 'video_audio.audio_timeline'
VIDEO_TRACK_KEY = 'video_audio.video_audio_track'


class PcmError(ValueError):
    """Чанк назван сырым звуком, но сведений о нём нет или они расходятся с телом."""


def hint_of(sample_format):
    return f'audio/pcm_{sample_format}'


def timeline(extra):
    return {key: extra[key] for key in TIMELINE_FIELDS if key in extra}


def attached_timeline(chunk):
    found, value = chunk.meta.find_visible(TIMELINE_KEY)
    return timeline(value) if found and isinstance(value, dict) else {}


def set_attached_timeline(chunk, extra):
    fields = timeline(extra)
    if fields:
        chunk.meta.set(AREA_SEMILOCAL, TIMELINE_KEY, fields)
    return chunk


def describe(sound):
    """Сведения сырья по звуку либы — значение меты `video_audio.pcm`."""
    tracks = sound.tracks
    if not tracks:
        raise PcmError('a sound without tracks cannot be raw audio')
    first = tracks[0]
    width = microaudio.bytes_per_sample(first.sample_format)
    counts = [len(track.samples) // width for track in tracks]
    return {'sample_rate_hz': first.sample_rate, 'sample_format': first.sample_format,
            'tracks': [{'samples': count, 'role': track.channel_role} for count, track in zip(counts, tracks)],
            'duration_ms': max(counts) * 1000.0 / first.sample_rate,
            'source_format': sound.source_format or '',
            **timeline(sound.extra)}


def to_chunk(sound):
    """Звук либы → сырой чанк стороны без ядра с метой. Дорожки обязаны быть одного формата и частоты."""
    first = sound.tracks[0] if sound.tracks else None
    if first is None:
        raise PcmError('a sound without tracks cannot be raw audio')
    for track in sound.tracks:
        if track.sample_format != first.sample_format or track.sample_rate != first.sample_rate:
            raise PcmError('all tracks of raw audio share one sample format and one sample rate')
    meta = describe(sound)
    chunk = DetachedBinaryChunk(b''.join(bytes(track.samples) for track in sound.tracks),
                                type_hint=hint_of(first.sample_format), extension='pcm')
    chunk.meta.set(AREA_SEMILOCAL, PCM_KEY, meta)
    return chunk


def info(chunk):
    """Сведения сырого чанка из меты — без чтения тела."""
    found, value = chunk.meta.find_visible(PCM_KEY)
    if not found or not isinstance(value, dict):
        raise PcmError(f'raw audio chunk {chunk.diagnostic_name}: the raw audio details ({PCM_KEY}) are not found')
    return value


def raw_bytes(meta):
    """Вес сырья по сведениям (байты тела)."""
    width = microaudio.bytes_per_sample(meta['sample_format'])
    return sum(track['samples'] for track in meta['tracks']) * width


def from_values(meta, data, name):
    """Тело сырого чанка + его сведения → звук либы; `name` — имя чанка для текста ошибки."""
    if not isinstance(meta, dict):
        raise PcmError(f'raw audio chunk {name}: the raw audio details ({PCM_KEY}) are not found')
    sample_format, rate, tracks = meta.get('sample_format'), meta.get('sample_rate_hz'), meta.get('tracks')
    if sample_format not in formats.PCM_FORMATS or not isinstance(rate, int) or rate <= 0:
        raise PcmError(f'raw audio chunk {name}: {PCM_KEY} has no valid sample_format and sample_rate_hz')
    if not isinstance(tracks, list) or not tracks:
        raise PcmError(f'raw audio chunk {name}: {PCM_KEY} lists no tracks')
    width = microaudio.bytes_per_sample(sample_format)
    if raw_bytes(meta) != len(data):
        raise PcmError(f'raw audio chunk {name}: {len(data)} bytes, expected {raw_bytes(meta)}')
    view, offset, made = memoryview(data), 0, []
    for track in tracks:
        size = track['samples'] * width
        made.append(microaudio.Track(bytearray(view[offset:offset + size]), rate, sample_format,
                                     channel_role=track.get('role') or 'mono'))
        offset += size
    return microaudio.Sound(made, source_format=meta.get('source_format') or None,
                            extra=timeline(meta))


def window(source, meta, start, end):
    """Дорожки лежат последовательно. Читается только диапазон каждой дорожки."""
    fmt, rate, tracks = meta['sample_format'], meta['sample_rate_hz'], meta['tracks']
    width = microaudio.bytes_per_sample(fmt)
    if raw_bytes(meta) != source.size:
        raise PcmError('raw audio body does not match its sample counts')
    made = []
    offset = 0
    for track in tracks:
        count = track['samples']
        lo = min(count, start)
        hi = count if end is None else min(count, end)
        data = source.read(offset + lo * width, (hi - lo) * width)
        if len(data) != (hi - lo) * width:
            raise PcmError('raw audio body ended inside a track')
        made.append(microaudio.Track(bytearray(data), rate, fmt, track.get('role') or 'mono'))
        offset += count * width
    extra = timeline(meta)
    if any(track.sample_count for track in made):
        extra = window_timeline(extra, start, rate, meta['duration_ms'])
    else:
        extra.pop('time_origin_ms', None)
        extra.setdefault('source_duration_ms', meta['duration_ms'])
    return microaudio.Sound(made, source_format=meta.get('source_format') or None, extra=extra)


async def read(chunk):
    """Сырой чанк → звук либы (тело читается асинхронно, целиком: обработчики работают над сырьём в памяти воркера)."""
    return from_values(info(chunk), bytes(await chunk.read_all_async()), chunk.diagnostic_name)
