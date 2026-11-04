# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Анализаторы распознавания и цены в токенах (арх §6, §9): в процессе системы, по шапке; распознавание —
синхронно по шапке в памяти и асинхронным близнецом, когда ядро держит её меньше, чем нужно (`block_header_size`).

Распознавание отвечает парой «подсказка, расширения» (арх 043 §7а) или отказом `{'value': None}`. Цена — «длительность
× коэффициент» (`[tokens]`): длительность по шапке (`formats.audio_duration_s`, `formats.video_duration_s`), у сырья —
из меты `video_audio.pcm`; по шапке не узнать — по весу файла и битрейту оценки (`[tokens].*_fallback_kbps`)."""
import math

from kernel.multimodal import (UNIVERSAL_BINARY, Analyzer, AsyncSingleShotSession, Field, Schema, SingleShotSession,
                               SyncAttemptRefusedError)
from modules.video_audio import formats, pcm
from modules.video_audio.effectors.common import HEAD_DURATION, head_of, head_of_async

_RECOGNIZED = Schema((Field('value', 'any'), Field('extensions', 'list', default=[])))
_INT = Schema((Field('value', 'int'),))


def _answer(fmt):
    if fmt is None:
        return {'value': None, 'extensions': []}
    return {'value': fmt.hint, 'extensions': list(fmt.extensions)}


class IsAudioSession(SingleShotSession):
    def process(self, input, parameters):
        return _answer(formats.audio_format(head_of(input)))


class IsVideoSession(SingleShotSession):
    def process(self, input, parameters):
        return _answer(formats.video_format(head_of(input)))


class IsFormatSession(SingleShotSession):
    """Звук или видео формата `format` (параметр задан паспортом конкретного анализатора)."""

    def process(self, input, parameters):
        return _only(formats.recognize(head_of(input)), parameters['format'])


def _only(fmt, name):
    return _answer(fmt if fmt is not None and fmt.name == name else None)


# Асинхронные близнецы: шапка, которой ядро не держит в памяти целиком, читается из тела.

class IsAudioAsyncSession(AsyncSingleShotSession):
    async def process(self, input, parameters):
        return _answer(formats.audio_format(await head_of_async(input)))


class IsVideoAsyncSession(AsyncSingleShotSession):
    async def process(self, input, parameters):
        return _answer(formats.video_format(await head_of_async(input)))


class IsFormatAsyncSession(AsyncSingleShotSession):
    async def process(self, input, parameters):
        return _only(formats.recognize(await head_of_async(input)), parameters['format'])


def _fallback_seconds(size, kbps):
    return size * 8 / (max(1, kbps) * 1000)


def duration_s(chunk, parameters):
    """Длительность для цены: сырьё — из меты; закодированное — по шапке; не узнать — по весу и битрейту оценки."""
    if formats.is_pcm_hint(chunk.type_hint):
        return pcm.info(chunk)['duration_ms'] / 1000.0
    try:
        head = head_of(chunk)
    except SyncAttemptRefusedError:
        head = None
    if chunk.type_hint in formats.VIDEO_HINTS:
        fmt = formats.video_format(head) if head is not None else None
        seconds = formats.video_duration_s(head, fmt) if fmt is not None else None
        return seconds if seconds else _fallback_seconds(chunk.size, parameters['video_fallback_kbps'])
    seconds = formats.audio_duration_s(head, chunk.size) if head is not None else None
    return seconds if seconds else _fallback_seconds(chunk.size, parameters['audio_fallback_kbps'])


class TokensSession(SingleShotSession):
    def process(self, input, parameters):
        per_second = (parameters['video_per_second'] if input.type_hint in formats.VIDEO_HINTS
                      else parameters['audio_per_second'])
        return {'value': max(1, math.ceil(duration_s(input, parameters) * per_second))}


def effectors(settings, normalize):
    """Паспорта (порядок канона: распознавание → токены). `normalize` — нормализация подсказки ядром
    (`kernel_normalize_type_hint_atomic`): имя анализатора токенов строится только ей."""
    common = dict(universality=UNIVERSAL_BINARY, output_schema=_RECOGNIZED, cost=1, max_duration=HEAD_DURATION)
    made = [Analyzer(name='analyzer_audio_is_content', session=IsAudioSession, async_session=IsAudioAsyncSession,
                     **common),
            Analyzer(name='analyzer_video_is_content', session=IsVideoSession, async_session=IsVideoAsyncSession,
                     **common)]
    for fmt in formats.ENCODED:
        made.append(Analyzer(name=f'analyzer_{normalize(fmt.hint)}_is_content', session=IsFormatSession,
                             async_session=IsFormatAsyncSession, parameters=(Field('format', 'str', default=fmt.name),), **common))
    tokens = settings.tokens
    token_parameters = (Field('audio_per_second', 'float', default=tokens.audio_per_second),
                        Field('video_per_second', 'float', default=tokens.video_per_second),
                        Field('audio_fallback_kbps', 'int', default=tokens.audio_fallback_kbps),
                        Field('video_fallback_kbps', 'int', default=tokens.video_fallback_kbps))
    for hint in formats.ALL_HINTS:
        made.append(Analyzer(name=f'get_{normalize(hint)}_tokens', session=TokensSession, input_types=(hint,),
                             parameters=token_parameters, output_schema=_INT, cost=1, max_duration=HEAD_DURATION))
    return made
