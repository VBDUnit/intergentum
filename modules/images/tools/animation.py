# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тулы анимации (арх §7.11): собрать анимацию из кадров (apng; gif — если первый кадр пришёл из gif), разложить
анимацию на кадры — по чанку на кадр («возьми третий кадр»). Снапшот-контракт «рестарт»."""
from kernel.tools import ToolArgument
from modules.images import limits, ops, parse, work
from modules.images.tools.common import descriptor, load, over_limit, refusing, save, single


@refusing
async def image_animate(frames, duration, direction='forward', loop='0'):
    if not frames:
        raise ValueError('frames: give at least one image')
    if len(frames) > limits.FRAMES_ANIMATE:
        raise over_limit(frames[limits.FRAMES_ANIMATE], 'frames', len(frames), f'at most {limits.FRAMES_ANIMATE}')
    repeats = int(parse.number(loop, 'loop', minimum=0, maximum=limits.LOOP))
    step = int(parse.number(duration, 'duration', minimum=limits.DURATION[0], maximum=limits.DURATION[1]))
    loaded, total = [], 0
    for chunk in frames:
        # Все кадры держатся в памяти процесса одновременно: и сторона, и общее число кадров — под потолком.
        image, fmt = await load(chunk, side=limits.SIDE_ANIMATE, frames=limits.FRAMES_ANIMATE)
        total += len(image.frames)
        if total > limits.FRAMES_ANIMATE:
            raise over_limit(chunk, 'frames in all', total, f'at most {limits.FRAMES_ANIMATE}')
        loaded.append((image, fmt))
    made = await work.in_thread(ops.animate, [image for image, _ in loaded], direction, repeats, step)
    return await save(made, loaded[0][1])


@refusing
async def image_frames(image):
    decoded, fmt = await load(single(image), side=limits.SIDE_SPLIT, frames=limits.FRAMES_SPLIT)
    pieces = await work.in_thread(ops.split_frames, decoded)
    return tuple([await save(piece, fmt, 'png') for piece in pieces])


def tools(settings):
    return (
        (descriptor('image_animate', {
            'ru': 'Собрать анимацию из кадров (по порядку вложений). Пишется apng (из gif-кадров — gif). '
                  'direction=pingpong — туда и обратно, loop — число повторов (0 — бесконечно), duration — мс на кадр.',
            'en': 'Build an animation from frames (in attachment order). Written as apng (gif when the frames came '
                  'from a gif). direction=pingpong plays back and forth, loop is the repeat count (0 is endless), '
                  'duration is milliseconds per frame.'},
            (ToolArgument('frames', 'chunks', {'ru': 'кадры, по одному на строку', 'en': 'frames, one per line'}),
             ToolArgument('direction', 'text', {'ru': 'forward или pingpong', 'en': 'forward or pingpong'},
                          optional=True, default='forward'),
             ToolArgument('loop', 'text', {'ru': 'повторов, 0 — бесконечно', 'en': 'repeats, 0 is endless'},
                          optional=True, default='0'),
             ToolArgument('duration', 'text', {'ru': 'мс на кадр', 'en': 'ms per frame'}, optional=True,
                          default=str(settings.tools.frame_duration_ms)))), image_animate),
        (descriptor('image_frames', {
            'ru': 'Разложить анимацию (gif, apng) на кадры — каждый кадр отдельным png.',
            'en': 'Split an animation (gif, apng) into frames, each frame its own png.'},
            (ToolArgument('image', 'chunks', {'ru': 'анимация', 'en': 'an animation'}),)), image_frames),
    )
