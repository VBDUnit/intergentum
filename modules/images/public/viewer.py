# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Бекенд-часть просмотрщика изображений (решение владельца 26.10; договор gui — арх gui §8, v26.109). Только рендер
для показа, ничего не меняет.

Тело чанка кадр берёт сам общей операцией gui `gui.body`; браузер показывает png, jpeg, gif, apng, bmp, ico и svg (svg
— через `<img>`: скрипты и внешние ссылки в таком режиме не исполняются, очистка не нужна). Бекенд нужен для того, чего
браузер не покажет:
- `op = "png"` — tga, qoi, pcx, pnm, xbm, xpm, tiff, dib → png (декодер и png-кодировщик модуля в пуле воркеров;
  анимация — apng);
- `op = "svg"` — emf и wmf → svg (конвертер модуля в пуле);
- `op = "frame"` (`args.index`) — один кадр анимации png (покадровый просмотр);
- `op = "info"` — размеры, число кадров и их длительности словарём.

Сырьё конвейера (`image/bgra8` и родня; решение владельца 27.10) показывается: размеры и формат — в мете чанка
`images.raw` и `images.frame_bounds`, которую бекенду отдаёт `api.meta()` gui (арх gui §8, v26.114); `png`, `frame` и
`info` работают с ним как с любым растром. Float-сырьё (`image/gray32f`, `image/bgra32f`; канон v26.170) — после
перевода в 8 бит `normalize` (диапазон значений кадра → 0…255); `info` называет исходный формат.

Ожидаемый отказ (не картинка, вектор там, где нужен растр, нет такого кадра, битый файл, сырьё без меты) —
ответ-структура `{'error': код}`: кадр показывает человеку свою надпись по коду. Исключение — только поломка (неизвестная `op` —
ошибка вызывающего кода): gui отвечает 502 и пишет оповещение (договор gui, ответ 27.10 п. 8).

Эффекторам идёт сам чанк из кадра (`api.chunk`, ответ сессии gui 28.10): тело в память не копируется; формат — по
шапке, прочитанной окном."""
from kernel.entities.meta import AREA_SEMILOCAL, MetaKey
from kernel.multimodal import EffectorExecutionError
from modules.images import formats, measure, raw, state
from modules.images.tools.common import effector, eight_bit, save, typed
from modules.images.lib import microimg

OPS = ('png', 'svg', 'frame', 'info')
STRUCT = 'application/x-fmaos-record'
#: Коды ожидаемых отказов — кадр знает их и пишет человеку на языке окна.
NOT_IMAGE, NOT_RASTER, NOT_METAFILE, NO_FRAME, BROKEN = 'not_image', 'not_raster', 'not_metafile', 'no_frame', 'broken'
#: Сырьё конвейера (`image/bgra8` …) без меты `images.raw` (или с метой, которая расходится с телом) — показать нечем.
RAW_NEEDS_META = 'raw_needs_meta'


class _Refused(Exception):
    """Ожидаемый отказ показа: код для кадра."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


async def _head(chunk):
    """Шапка чанка окном: формат узнаётся по ней, тело целиком в память не поднимается."""
    return bytes(await chunk.read_async(0, min(formats.HEAD, chunk.size)))


def _raw_image(api, data, chunk_id):
    """Сырой чанк: тело + мета `images.raw` / `images.frame_bounds` из снимка меты gui (`api.meta()`, полные имена
    ключей; писатель — этот модуль) → анимация либы."""
    found, owner = api.meta(), state.CTX.module_name
    meta, bounds = (found.get(MetaKey(AREA_SEMILOCAL, key, owner).full) for key in (raw.RAW_KEY, raw.BOUNDS_KEY))
    try:
        return raw.from_values(meta, bounds, data, chunk_id)
    except raw.RawError:
        raise _Refused(RAW_NEEDS_META) from None


def _format(data):
    fmt = formats.recognize(data[:formats.HEAD])
    if fmt is None:
        raise _Refused(NOT_IMAGE)
    return fmt


async def _decoded(chunk, fmt):
    if fmt.vector:
        raise _Refused(NOT_RASTER)
    decoded = await effector(f'decoder_image_{fmt.name}').invoke_async(typed(chunk, fmt))
    return await raw.read(decoded)


async def _bytes(chunk):
    return bytes(await chunk.read_all_async())


async def _render(chunk_id, op, args, api):
    if api.type_hint in formats.PIPELINE_HINTS:
        image = _raw_image(api, bytes(await api.read_all_async()), chunk_id)
        fmt = image.frames[0].meta.pixel_format
        if op != 'info':
            image = await eight_bit(image)
        return await _show(op, args, image, fmt)
    chunk = api.chunk
    fmt = _format(await _head(chunk))
    if op == 'info':
        data = await _bytes(chunk)                       # число кадров gif и их длительности — проход по файлу
        m = measure.from_data(data)
        durations = []
        if not fmt.vector and m.frame_count > 1:
            durations = [frame.duration_ms for frame in microimg.probe(data).frame_metas]
        return STRUCT, {'width_px': m.width_px, 'height_px': m.height_px, 'frame_count': m.frame_count,
                        'durations_ms': durations, 'format': m.format}
    if op == 'svg':
        if fmt.name not in ('emf', 'wmf'):
            raise _Refused(NOT_METAFILE)
        made = await effector('converter_image_metafile_to_svg').invoke_async(typed(chunk, fmt))
        return 'image/svg+xml', await _bytes(made)
    return await _show(op, args, await _decoded(chunk, fmt), fmt.name)


async def _show(op, args, image, fmt):
    """Растр либы → ответ кадру: `info` — сведения (`fmt` — имя формата), `frame` — кадр png, `png` — png или apng."""
    if op == 'info':
        return STRUCT, {'width_px': image.frames[0].meta.width, 'height_px': image.frames[0].meta.height,
                        'frame_count': image.meta.frame_count,
                        'durations_ms': [frame.meta.duration_ms for frame in image.frames]
                        if image.meta.frame_count > 1 else [], 'format': fmt}
    if op == 'svg':
        raise _Refused(NOT_METAFILE)
    if op == 'frame':
        index = int(args.get('index', 0))
        if not 0 <= index < image.meta.frame_count:
            raise _Refused(NO_FRAME)
        image = microimg.still_animation(image.frames[index])
    encoded = await save(image, None, 'apng' if image.meta.frame_count > 1 else 'png')
    return encoded.type_hint, await _bytes(encoded)


async def render_image_view(chunk_id, op, args, api):
    """Публичная функция (асинхронная): `(content_type, payload)` — байты для браузера либо словарь."""
    if op not in OPS:
        raise ValueError(f'op is one of {", ".join(OPS)}, got {op!r}')
    try:
        return await _render(chunk_id, op, args, api)
    except _Refused as refusal:
        return STRUCT, {'error': refusal.code}
    except (microimg.ImageError, EffectorExecutionError):
        return STRUCT, {'error': BROKEN}


FUNCTIONS = (('render_image_view', render_image_view,
              'Бекенд просмотрщика изображений: png для форматов, которых браузер не показывает, svg для emf/wmf, '
              'кадр анимации, сведения.'),)
