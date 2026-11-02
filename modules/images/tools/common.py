# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Общее у тулов изображений (арх §7): разбор входа, конвейер «декодер → операции → кодировщик», отказы текстом.

Конвейер канона 043: декодирование и кодирование — эффекторами модуля в пуле воркеров (кодеки в процессе системы не
исполняются), операции над пикселями — функциями `ops` в потоке слоя `sync`. Результат — новый чанк в формате входа,
если мы его пишем (png, apng, jpeg, gif), иначе png; анимация остаётся анимацией (gif — gif, остальное — apng).

Отказы по вине вызвавшего (не картинка, вектор без растеризации, кривой аргумент, битый файл, слишком тяжёлая задача) —
текстом ответа, не исключением (навык tools §15): исключение остаётся для поломки самого тула."""
import functools

from kernel.entities.meta import AREA_SEMILOCAL
from kernel.multimodal import EffectorExecutionError
from modules.images import formats, limits, measure, raw, state, texts, work
from modules.images.lib import microimg

GROUP = 'image'
GROUP_DRAW = 'image_draw'
GROUP_RENDER = 'image_render'
#: Таймаут жизни тулов обработки по умолчанию, секунды (оператор переопределяет в `[tool_timeouts]`).
DEFAULT_TIMEOUT = 300
#: Общая для семейства тулов инструкция (навык tools §5, `additionalmessages`): асимметрию чтения и записи агент
#: узнаёт ДО работы, а не отказом после (концепт images «На чём стоит»).
ADDITIONAL_MESSAGES = (
    'Image tools read png, apng, jpeg, gif, bmp, dib, tga, qoi, pnm, pcx, ico, tiff, xbm, xpm and the vectors svg, '
    'emf, wmf, but write only png, apng, jpeg and gif: a result keeps its format when it is one of these four, '
    'otherwise it becomes png; an animation stays an animation. Vectors are processed only after image_render_vector '
    'turns them into png. Every tool returns a new image and leaves its input as it was.',
)
#: Метки потоков (арх §7 «общее для всех тулов») и общая инструкция семейства.
META = (('auto_export_mark', ('filesystem',)), ('auto_import_mark', ('filesystem',)),
        ('additionalmessages', ADDITIONAL_MESSAGES))
_HEAVY = ('Burnout', 'CortisolOverflow', 'LimitExceededError')


class Refusal(Exception):
    """Отказ по вине вызвавшего: текст для агента."""


def refusing(body):
    """Обёртка тела тула: отказы и ошибки входа — текстом ответа."""
    @functools.wraps(body)
    async def wrapped(**arguments):
        try:
            return await body(**arguments)
        except Refusal as refusal:
            return str(refusal)
        except microimg.LimitExceededError:
            return texts.text('too_heavy')
        except microimg.ImageError as error:
            return texts.text('broken_any', error=error)
        except EffectorExecutionError as error:
            message = str(error)
            if any(marker in message for marker in _HEAVY):
                return texts.text('too_heavy')
            return texts.text('failed', error=message)
        except ValueError as error:
            return texts.text('bad_argument', error=error)
    return wrapped


def single(chunks, argument='image'):
    if not chunks or len(chunks) != 1:
        raise Refusal(texts.text('one_image', argument=argument, count=len(chunks or ())))
    return chunks[0]


def kind_of(chunk):
    """Формат чанка по байтам: `formats.Format`, `'raw'` или отказ «не картинка»."""
    if chunk.type_hint in formats.RAW_HINTS:
        return 'raw'
    fmt = formats.recognize(measure.head_of(chunk))
    if fmt is None:
        raise Refusal(texts.text('not_image', name=chunk.visible_name))
    return fmt


def effector(name):
    return state.CTX.kernel_get_effector_atomic(name)


def typed(chunk, fmt):
    """Чанк с подсказкой своего формата по байтам: эффекторы принимают вход по подсказке, а у вынутого из архива
    (`application/octet-stream`) или пришедшего с чужой подсказкой она другая. Копия на том же блоке
    (`kernel_copy_chunk_atomic`): байты не читаются и не копируются."""
    if (chunk.type_hint or '').casefold() == fmt.hint:
        return chunk
    return state.CTX.kernel_copy_chunk_atomic(chunk, type_hint=fmt.hint)


def over_limit(chunk, what, value, limit):
    """Отказ «больше потолка» (`limits`) текстом для агента."""
    return Refusal(texts.text('over_limit', name=chunk.visible_name, what=what, value=value, limit=limit))


def bytes_within(chunk, limit=limits.BYTES_IN):
    if chunk.size > limit:
        raise over_limit(chunk, 'bytes', chunk.size, f'at most {limit}')


async def _measures(chunk, fmt):
    """Показатели по шапке (у jpeg с длинным EXIF — по большему окну тела) до декодирования."""
    if fmt == 'raw':
        return measure.from_raw(chunk)
    try:
        return await measure.of_chunk_async(chunk)
    except ValueError as error:
        raise Refusal(texts.text('broken', name=chunk.visible_name, error=error)) from error


async def load(chunk, *, allow_vector=False, side=limits.SIDE_IN, frames=limits.FRAMES_IN, min_side=1):
    """Чанк-картинка → `(анимация либы, формат)`; вектор — отказ «растеризуйте сначала». Потолки (`limits`): байты и
    стороны — по шапке до декодирования, кадры — по декодированной картинке до операции над ними."""
    fmt = kind_of(chunk)
    if fmt != 'raw' and fmt.vector and not allow_vector:
        raise Refusal(texts.text('vector_first', name=chunk.visible_name, format=fmt.title))
    bytes_within(chunk)
    if fmt == 'raw' or not fmt.vector:
        m = await _measures(chunk, fmt)
        if max(m.width_px, m.height_px) > side:
            raise over_limit(chunk, 'long side, px', max(m.width_px, m.height_px), f'at most {side}')
        if min(m.width_px, m.height_px) < min_side:
            raise over_limit(chunk, 'short side, px', min(m.width_px, m.height_px), f'at least {min_side}')
    if fmt == 'raw':
        image = await raw.read(chunk)
    else:
        # Тулы берут файл как есть (арх §9): поворот по EXIF у декодера выключен — он есть только у jpeg.
        parameters = {'auto_orient': False} if fmt.name in formats.EXIF_FORMATS else None
        decoded = await effector(f'decoder_image_{fmt.name}').invoke_async(typed(chunk, fmt), parameters)
        image = await raw.read(decoded)
    count = len(image.frames)
    if count > frames:
        raise over_limit(chunk, 'frames', count, f'at most {frames}')
    return image, fmt


def text_within(text, limit, what):
    """Длина текстового аргумента — не больше потолка (`limits`)."""
    if len(text) > limit:
        raise ValueError(f'{what}: at most {limit} characters, got {len(text)}')
    return text


def coordinates(values, what):
    """Координаты рисования и вставки — в пределах `±limits.COORD`."""
    if any(abs(value) > limits.COORD for value in values):
        raise ValueError(f'{what}: coordinates must be within -{limits.COORD}..{limits.COORD}')
    return values


def result_side_within(chunk, width, height, source_long, limit=limits.SIDE_OUT):
    """Сторона результата, который задаёт агент, — не больше `limit`; уменьшение большой картинки законно всегда."""
    if max(width, height) > max(limit, source_long):
        raise over_limit(chunk, 'result long side, px', max(width, height), f'at most {limit}')


def raw_chunk(image):
    """Картинка либы → сырой чанк ядра (мета — `images.raw`, `images.frame_bounds`, писатель — модуль)."""
    detached = raw.to_chunk(image)
    chunk = state.CTX.kernel_create_binary_chunk_from_bytes_atomic(bytes(detached.try_read(0, detached.size)),
                                                                   type_hint=detached.type_hint, extension='raw')
    for key in (raw.RAW_KEY, raw.BOUNDS_KEY):
        _found, value = detached.meta.find_visible(key)
        chunk.meta.set(AREA_SEMILOCAL, key, value)
    return chunk


def output_format(image, source):
    animated = image.meta.frame_count > 1
    name = source.name if isinstance(source, formats.Format) else None
    if animated:
        return 'gif' if name == 'gif' else 'apng'
    return name if name in ('png', 'jpeg', 'gif') else 'png'


async def save(image, source, target=None):
    """Картинка либы → закодированный чанк: формат входа, если мы его пишем, иначе png (анимация — apng или gif)."""
    target = target or output_format(image, source)
    return await effector(f'encoder_image_{target}').invoke_async(raw_chunk(image))


async def transform(chunks, operation, *args, **kwargs):
    """Один вход → операция `ops` в потоке → кодировщик: общий путь тулов «картинка → картинка»."""
    chunk = single(chunks)
    image, fmt = await load(chunk)
    made = await work.in_thread(functools.partial(operation, image, *args, **kwargs))
    return await save(made, fmt)


def argument_text(ru, en):
    return {'ru': ru, 'en': en}


def descriptor(name, description, arguments, *, group=GROUP, timeout=DEFAULT_TIMEOUT, aliases=()):
    return dict(name=name, description=description, arguments=tuple(arguments), group=group, external=True,
                meta=META, required=False, default_timeout=timeout, aliases=tuple(aliases))
