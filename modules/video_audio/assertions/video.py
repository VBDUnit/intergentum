# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Утверждения о видео (арх §11): декодируется ли, есть ли субтитры, длительность и размер, ролик в пределах модели.

Сведения ролика — анализатор модуля `analyzer_video_info` в пуле воркеров: чтобы узнать кодек, размер и длительность,
надо разобрать контейнер (оглавление mp4 бывает в конце файла), а разбирать чужой контейнер в процессе системы нельзя.
Поэтому утверждения о видео — асинхронные (составные с `kit.fetch`); распознавание (`video.is_content`) —
синхронное, по шапке. CANON-QUESTION: арх §11 отмечает их синхронными (вопрос в отчёте захода)."""
from kernel.rules import AssertionParameter
from kernel.rules.kit import NOT_READY, fail, fetch
from modules.video_audio import formats, frame_sampling, state
from modules.video_audio.assertions.common import chunks_of, not_a_chunk, prose

P = AssertionParameter
INNER = P('inner', 'assertion')


async def info_async(chunk):
    ctx = state.CTX
    if chunk.type_hint not in formats.VIDEO_HINTS:
        head = await chunk.read_async(0, min(chunk.size, formats.HEAD))
        fmt = formats.video_format(bytes(head))
        if fmt is not None:
            chunk = ctx.kernel_copy_chunk_atomic(chunk, type_hint=fmt.hint)
    return await ctx.kernel_get_effector_atomic('analyzer_video_info').invoke_async(chunk)


def _info(chunk):
    return fetch(lambda: NOT_READY, lambda: info_async(chunk), 'analyzer_video_info')


def _flag(key, ru, en):
    def body(argument, ctx=None):
        chunks = chunks_of(argument)
        if chunks is None:
            return not_a_chunk(argument, ctx)
        for chunk in chunks:
            info = yield _info(chunk)
            if not info[key]:
                return fail(ctx, f'{chunk.visible_name}: {ru}', f'{chunk.visible_name}: {en}')
        return True
    body.__name__ = f'{key}_body'
    return body


def _measure(key, ru, en, scale=1.0):
    def body(argument, inner, ctx=None):
        chunks = chunks_of(argument)
        if chunks is None:
            return not_a_chunk(argument, ctx)
        for chunk in chunks:
            info = yield _info(chunk)
            if info['error']:
                raise ValueError(f'{chunk.visible_name}: the container is not readable ({info["error"]})')
            value = info[key]
            if value is None:
                return fail(ctx, f'{chunk.visible_name}: {ru}', f'{chunk.visible_name}: {en}')
            result = yield inner(value * scale if scale != 1.0 else value)
            if result is not True:
                return result
        return True
    body.__name__ = f'{key}_body'
    return body


LIMIT_KEYS = ('formats', 'max_duration_sec', 'max_side', 'max_bytes')


def model_limits(policy):
    """Пределы ролика текущей модели: `model.limits.video` словаря политики, недостающее — `[limits_video]`."""
    defaults = state.SETTINGS.limits_video
    model = policy.get('model') if isinstance(policy.get('model'), dict) else {}
    limits = model.get('limits') if isinstance(model.get('limits'), dict) else {}
    given = limits.get('video') if isinstance(limits.get('video'), dict) else {}
    made = {}
    for key in LIMIT_KEYS:
        value = given.get(key)
        if key == 'formats':
            made[key] = [str(v) for v in value] if isinstance(value, (list, tuple)) else list(defaults.formats)
        elif isinstance(value, (int, float)) and not isinstance(value, bool):
            made[key] = int(value)
        else:
            made[key] = getattr(defaults, key)
    return made


def within_model_limits(argument, ctx=None):
    """Ролик в пределах модели (арх §11): формат — из списка модели (по байтам), длительность, большая сторона кадра,
    вес; предел 0 — без предела. Кодек не проверяет: кодек — ограничение нашей либы, не модели (арх §6)."""
    if not isinstance(argument, dict) or argument.get('chunk') is None:
        return fail(ctx, 'нужен словарь политики с чанком', 'a policy dictionary with a chunk is required')
    chunk = argument['chunk']
    if chunks_of(chunk) is None:
        return not_a_chunk(chunk, ctx)
    limits = model_limits(argument)
    hint = argument.get('type') if argument.get('type') in formats.VIDEO_HINTS else chunk.type_hint
    if limits['formats'] and hint not in limits['formats']:
        return fail(ctx, f'{chunk.visible_name}: формат {hint} модель не ест',
                    f'{chunk.visible_name}: the model does not take {hint}')
    if limits['max_bytes'] > 0 and chunk.size > limits['max_bytes']:
        return fail(ctx, f'{chunk.visible_name}: вес {chunk.size} байт больше предела модели {limits["max_bytes"]}',
                    f'{chunk.visible_name}: the weight {chunk.size} bytes is over the model limit '
                    f'{limits["max_bytes"]}')
    info = yield _info(chunk)
    if info['error']:
        return fail(ctx, f'{chunk.visible_name}: контейнер не разбирается ({info["error"]})',
                    f'{chunk.visible_name}: the container is not readable ({info["error"]})')
    duration_limit = limits['max_duration_sec']
    if duration_limit > 0:
        duration = info['duration_s']
        if duration is None:
            return fail(ctx, f'{chunk.visible_name}: невозможно определить длительность',
                        f'{chunk.visible_name}: the duration cannot be determined')
        if duration > duration_limit:
            return fail(ctx, f'{chunk.visible_name}: длительность {duration:.1f} с больше предела модели '
                             f'{duration_limit} с',
                        f'{chunk.visible_name}: the duration {duration:.1f} s is over the model limit '
                        f'{duration_limit} s')
    side_limit = limits['max_side']
    if side_limit > 0:
        width, height = info['width_px'], info['height_px']
        if width is None or height is None:
            return fail(ctx, f'{chunk.visible_name}: невозможно определить размер кадра',
                        f'{chunk.visible_name}: the frame size cannot be determined')
        side = max(width, height)
        if side > side_limit:
            return fail(ctx, f'{chunk.visible_name}: сторона кадра {side} больше предела модели {side_limit}',
                        f'{chunk.visible_name}: the frame side {side} is over the model limit {side_limit}')
    return True


def _awaits(name, body, schema, ru, en, description):
    return dict(name=name, body=body, schema=schema, sync_allowed=False, awaits=True, description=description,
                prose=prose(ru, en))


def crop_is_valid(argument, ctx=None):
    """Форму проверяет право, границы — эффектор по видимому кадру."""
    try:
        frame_sampling.parse_crop(argument)
    except ValueError:
        return fail(ctx, 'нужен кроп WxH или WxH+X+Y в пикселях',
                    'expected a crop WxH or WxH+X+Y in pixels')
    return True


def assertions():
    return [
        dict(name='video_audio.crop_is_valid', body=crop_is_valid, schema=(), sync_allowed=True,
             description='пусто или прямоугольник WxH либо WxH+X+Y с целыми числами в пикселях',
             prose=prose('пусто или кроп WxH либо WxH+X+Y в пикселях',
                         'empty or a crop WxH or WxH+X+Y in pixels')),
        _awaits('video.is_decodable', _flag('is_decodable', 'кадры не читаются (кодек не H.264 8 бит 4:2:0 или '
                                                            'нет видеодорожки)',
                                            'the frames cannot be decoded (not H.264 8-bit 4:2:0, or no video '
                                            'track)'), (),
                'кадры видео читаются', 'the video frames can be decoded',
                'видео H.264, кадры которого декодирует библиотека модуля'),
        _awaits('video.has_subtitles', _flag('has_subtitles', 'текстовых субтитров нет', 'there are no text subtitles'),
                (), 'у видео есть субтитры', 'the video has subtitles', 'есть текстовые субтитры'),
        _awaits('video.duration', _measure('duration_s', 'невозможно определить длительность',
                                          'the duration cannot be determined', scale=1000.0), (INNER,),
                'для длительности видео (мс) верно: {inner}', 'for the video duration (ms): {inner}',
                'для длительности ролика (мс) верно вложенное'),
        _awaits('video.width', _measure('width_px', 'невозможно определить ширину кадра',
                                       'the frame width cannot be determined'), (INNER,), 'для ширины кадра верно: {inner}',
                'for the frame width: {inner}', 'для ширины кадра (пиксели) верно вложенное'),
        _awaits('video.height', _measure('height_px', 'невозможно определить высоту кадра',
                                        'the frame height cannot be determined'), (INNER,), 'для высоты кадра верно: {inner}',
                'for the frame height: {inner}', 'для высоты кадра (пиксели) верно вложенное'),
        _awaits('video.within_model_limits', within_model_limits, (), 'ролик в пределах модели',
                'the video is within the model limits',
                'над словарём политики инференса: формат, длительность, сторона кадра и вес в пределах '
                'model.limits.video (пусто — умолчания [limits_video])'),
    ]
