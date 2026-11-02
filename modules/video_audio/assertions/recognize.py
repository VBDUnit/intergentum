# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Утверждения распознавания звука и видео (арх §11): по сигнатуре, синхронные, по шапке."""
from kernel.rules import AssertionParameter
from kernel.rules.kit import fail
from modules.video_audio import formats
from modules.video_audio.assertions.common import RAW, per_chunk, prose, recognized

P = AssertionParameter
LOSSY = ('any', 'lossy', 'lossless')


def _found(fmt):
    if fmt is None:
        return 'не звук и не видео', 'neither audio nor video'
    if fmt == RAW:
        return 'сырой звук', 'raw audio'
    return fmt.title, fmt.title


def audio_is_content(argument, ctx=None):
    def test(chunk):
        fmt = recognized(chunk)
        if fmt == RAW or fmt is not None and fmt.hint.startswith('audio/'):
            return True
        return fail(ctx, f'{chunk.visible_name} — не звук', f'{chunk.visible_name} is not audio')
    return per_chunk(argument, ctx, test)


def audio_is_pcm(argument, ctx=None):
    def test(chunk):
        fmt = recognized(chunk)
        if fmt == RAW:
            return True
        ru, en = _found(fmt)
        return fail(ctx, f'{chunk.visible_name} — не сырой звук, а {ru}',
                    f'{chunk.visible_name} is not raw audio but {en}')
    return per_chunk(argument, ctx, test)


def audio_is_encoded(argument, lossy='any', ctx=None):
    if lossy not in LOSSY:
        raise ValueError(f'lossy is one of {", ".join(LOSSY)}, got {lossy!r}')

    def test(chunk):
        fmt = recognized(chunk)
        if fmt not in (None, RAW) and fmt.hint.startswith('audio/'):
            if lossy == 'any' or (lossy == 'lossy') == fmt.lossy:
                return True
            kind_ru = 'с потерями' if fmt.lossy else 'без потерь'
            kind_en = 'lossy' if fmt.lossy else 'lossless'
            return fail(ctx, f'{chunk.visible_name} — {fmt.title}, сжатие {kind_ru}',
                        f'{chunk.visible_name} is {fmt.title}, {kind_en} compression')
        ru, en = _found(fmt)
        return fail(ctx, f'{chunk.visible_name} — не закодированный звук, а {ru}',
                    f'{chunk.visible_name} is not encoded audio but {en}')
    return per_chunk(argument, ctx, test)


def video_is_content(argument, ctx=None):
    def test(chunk):
        fmt = recognized(chunk)
        if fmt not in (None, RAW) and fmt.hint in formats.VIDEO_HINTS:
            return True
        return fail(ctx, f'{chunk.visible_name} — не видео', f'{chunk.visible_name} is not a video')
    return per_chunk(argument, ctx, test)


def _sync(name, body, schema, ru, en, description):
    return dict(name=name, body=body, schema=schema, sync_allowed=True, description=description, prose=prose(ru, en))


def assertions():
    return [
        _sync('audio.is_content', audio_is_content, (), '{value} — звук', '{value} is audio',
              'чанк хранит звук — закодированный (по сигнатуре) или сырой (по подсказке и мете)'),
        _sync('audio.is_pcm', audio_is_pcm, (), '{value} — сырой звук', '{value} is raw audio',
              'чанк хранит сырой звук конвейера'),
        _sync('audio.is_encoded', audio_is_encoded, (P('lossy', 'choice', 'any', choices=LOSSY),),
              '{value} — закодированный звук', '{value} is encoded audio',
              'чанк хранит закодированный звук (lossy: any — любой, lossy — с потерями, lossless — без потерь)'),
        _sync('video.is_content', video_is_content, (), '{value} — видео', '{value} is a video',
              'чанк хранит видео (по сигнатуре контейнера)'),
    ]
