# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Общее у утверждений модуля (арх §11): прозы, разбор аргумента-чанка, распознавание по шапке.

Аргумент — чанк (или набор чанков: тогда верно для каждого). Проверяются байты, а не подсказка типа; сырой звук
сигнатуры не имеет — его признак подсказка `audio/pcm_*` вместе с метой `video_audio.pcm` (её ставит сам модуль)."""
from kernel.entities.chunks import BinaryChunk, TextChunk
from kernel.rules.kit import fail
from modules.video_audio import formats, pcm
from modules.video_audio.effectors.common import head_of

RAW = 'raw'


def _shown(value):
    return ', '.join(str(item) for item in value) if isinstance(value, (list, tuple, set)) else value


def prose(ru, en):
    """Прозы — ручные фразы о проверяемом чанке (их читает модель в правах ролей); списки — через запятую."""
    return {'ru': lambda params: ru.format_map({key: _shown(value) for key, value in params.items()}),
            'en': lambda params: en.format_map({key: _shown(value) for key, value in params.items()})}


def chunks_of(argument):
    if isinstance(argument, (BinaryChunk, TextChunk)) or hasattr(argument, 'try_read'):
        return (argument,)
    if isinstance(argument, (list, tuple)) and argument and all(hasattr(item, 'try_read') for item in argument):
        return tuple(argument)
    return None


def not_a_chunk(argument, ctx):
    return fail(ctx, f'аргумент не чанк: {type(argument).__name__}',
                f'the argument is not a chunk: {type(argument).__name__}')


def per_chunk(argument, ctx, test):
    chunks = chunks_of(argument)
    if chunks is None:
        return not_a_chunk(argument, ctx)
    for chunk in chunks:
        verdict = test(chunk)
        if verdict is not True:
            return verdict
    return True


def recognized(chunk):
    """`RAW` — сырой звук с метой; `Format` — закодированный звук или видео по байтам; `None` — не наше."""
    if isinstance(chunk, TextChunk):
        return None
    if formats.is_pcm_hint(chunk.type_hint):
        found, _ = chunk.meta.find_visible(pcm.PCM_KEY)
        return RAW if found else None
    return formats.recognize(head_of(chunk))
