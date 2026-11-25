# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Общее у звуковых эффекторов (арх §9, §9.3): чтение входа в звук либы, проверка «вход — сырьё», выход сырьём.

Закодированный звук читается окнами (источник над чанком, `ChunkSource`); сырой — телом целиком (обработчики работают
над сырьём в памяти воркера). Синхронные тела: в воркере пула попытка чтения удаётся всегда, в процессе системы тело
не в памяти — штатный отказ синхронной попытки."""
from functools import wraps

from kernel.multimodal import EffectorInputError, read_all_or_refuse
from modules.video_audio import formats, pcm
from modules.video_audio.effectors.common import ChunkSource
from modules.video_audio.lib import microaudio


class AudioInputError(ValueError):
    """Вход эффектора — не тот звук, который он принимает."""


def audio_input(operation):
    """Ошибки входа переводит владелец операции до границы воркера."""
    @wraps(operation)
    def run(*args, **kwargs):
        try:
            return operation(*args, **kwargs)
        except microaudio.LimitExceededError as error:
            raise EffectorInputError('video_audio.audio_budget') from error
        except microaudio.UnsupportedError as error:
            raise EffectorInputError('video_audio.unsupported_audio') from error
        except microaudio.ArgumentError as error:
            raise EffectorInputError('video_audio.audio_argument') from error
        except (microaudio.MalformedError, pcm.PcmError, AudioInputError) as error:
            raise EffectorInputError('video_audio.malformed_audio') from error
    return run


def load_raw(chunk):
    """Сырой чанк → звук либы; не сырьё — отказ (обработчики работают только с сырьём, арх §9.1)."""
    if not formats.is_pcm_hint(chunk.type_hint):
        raise AudioInputError(f'{chunk.diagnostic_name}: raw audio (audio/pcm_*) is expected, got '
                              f'{chunk.type_hint or "no type hint"}; decode it first')
    return pcm.from_values(pcm.info(chunk), bytes(read_all_or_refuse(chunk)), chunk.diagnostic_name)


def load_any(chunk):
    """Любой поддержанный звук → звук либы: сырьё — из тела, закодированное — декодом окнами."""
    if formats.is_pcm_hint(chunk.type_hint):
        return load_raw(chunk)
    sound = microaudio.decode(ChunkSource(chunk))
    sound.extra.update(pcm.attached_timeline(chunk))
    return sound


def raws(input):
    """Вход обработчика — чанк или набор чанков → список звуков либы."""
    chunks = input if isinstance(input, (list, tuple)) else [input]
    return [load_raw(chunk) for chunk in chunks]


def track_count(sound):
    return len(sound.tracks)


def duration_ms(sound):
    return max((track.sample_count * 1000.0 / track.sample_rate for track in sound.tracks), default=0.0)


def mono(sound):
    """Одна дорожка для анализа: моно — как есть, иначе среднее всех каналов."""
    if len(sound.tracks) == 1:
        return sound.tracks[0]
    return microaudio.remix_channels(sound, 'mono').tracks[0]


def segments(sound, threshold_db, min_seconds):
    """Тишина по RMS каждой дорожки: `[{start_ms, end_ms, silent}, …]` подряд. Тишина короче
    `min_seconds` — часть звука (короткий звук, наоборот, не тонет в тишине: у либы `min_len_ms` склеивает любые
    короткие участки с соседями)."""
    merged = []
    for segment in microaudio.silence_segments(sound, threshold_db, 20.0, 0.0, measure='max_rms'):
        silent = segment['silent'] and segment['end_ms'] - segment['start_ms'] >= min_seconds * 1000.0
        if merged and merged[-1]['silent'] == silent:
            merged[-1]['end_ms'] = segment['end_ms']
        else:
            merged.append({'start_ms': segment['start_ms'], 'end_ms': segment['end_ms'], 'silent': silent})
    return merged


def map_tracks(sound, function):
    """Новая дорожка на каждую — `function(track)`; источник и роли сохраняются."""
    made = []
    for track in sound.tracks:
        out = function(track)
        out.channel_role = track.channel_role
        made.append(out)
    return microaudio.Sound(made, source_format=sound.source_format, extra=dict(sound.extra))
