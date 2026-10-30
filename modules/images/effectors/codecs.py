# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Декодеры и кодировщики изображений (арх §9; решение владельца 26.10 — запись и в gif). Только в пуле воркеров
(`pool_only`, канон 043): разбор чужого формата изолирован, упавший кодек не роняет процесс системы.

Растровые декодеры отдают все кадры (gif, apng) одним сырым чанком; маршрутизируемы — из них менеджер строит цепочки
вида «png → сырьё → jpeg». Векторные (`routable=false`): выход растёт с заданным размером, растеризация — только явным
тулом; emf и wmf сначала переводятся в svg. `decoder_image_jpeg` принимает `scale` — дешёвая миниатюра без полного
декода. Декодеры форматов с EXIF (пометку поворота либа читает только у jpeg) принимают `auto_orient`, умолчание — да
(решение владельца 30.10): сырьё, которое маршрутизатор строит для инференса и сжатия, стоит прямо; тулы передают
`false` — файл как есть."""
from kernel.multimodal import EXECUTION_POOL_ONLY, Converter, Decoder, Encoder, Field
from kernel.serialization.structural.detached_chunk import DetachedBinaryChunk
from modules.images import formats, raw
from modules.images.effectors.common import CODEC_DURATION, ImageSession, body, cost, jpeg_ready, native_field
from modules.images.lib import microimg


class DecodeSession(ImageSession):
    async def run(self, input, parameters):
        image = microimg.decode(await body(input), scale=parameters.get('scale', 1),
                                auto_orient=parameters.get('auto_orient', False))
        return raw.to_chunk(image)


class VectorDecodeSession(ImageSession):
    async def run(self, input, parameters):
        data = await body(input)
        if formats.is_svg(data[:formats.HEAD]):
            svg = data.decode('utf-8', 'replace')
        else:
            svg = microimg.metafile_to_svg(data)
        canvas = microimg.render_svg(svg, antialias=parameters['antialias'], aa_samples=parameters['aa_samples'],
                                     fit_max=parameters['fit_max'])
        frame = canvas.to_frame()
        width, height = parameters['width'], parameters['height']
        if width > 0 or height > 0:
            width = width or round(frame.meta.width * height / frame.meta.height)
            height = height or round(frame.meta.height * width / frame.meta.width)
            frame = microimg.resize(frame, width, height, method='area' if width < frame.meta.width else 'bilinear')
        return raw.to_chunk(frame)


class MetafileSession(ImageSession):
    """emf/wmf → svg-текст (разбор чужого бинарного формата — в воркере)."""

    async def run(self, input, parameters):
        svg = microimg.metafile_to_svg(await body(input))
        return DetachedBinaryChunk(svg.encode('utf-8'), type_hint='image/svg+xml', extension='svg')


def _image(chunk_data, chunk):
    return raw.from_bytes(chunk, chunk_data)


class PngEncodeSession(ImageSession):
    async def run(self, input, parameters):
        image = _image(await body(input), input)
        if image.meta.frame_count > 1:
            image = image.frames[0]
        return DetachedBinaryChunk(microimg.encode_png(image, level=parameters['level']), type_hint='image/png',
                                   extension='png')


class ApngEncodeSession(ImageSession):
    async def run(self, input, parameters):
        image = _image(await body(input), input)
        if image.meta.frame_count == 1:
            image = microimg.build_animation([microimg.make_frame(
                image.frames[0].meta.width, image.frames[0].meta.height, image.frames[0].meta.pixel_format,
                image.frames[0].data, duration_ms=max(1, parameters['duration_ms']))], loop_count=0)
        return DetachedBinaryChunk(microimg.encode_png(image, level=parameters['level']), type_hint='image/apng',
                                   extension='png')


class JpegEncodeSession(ImageSession):
    async def run(self, input, parameters):
        image = _image(await body(input), input)
        frame = jpeg_ready(image.frames[0])
        return DetachedBinaryChunk(microimg.encode_jpeg(frame, quality=parameters['quality']), type_hint='image/jpeg',
                                   extension='jpg')


class GifEncodeSession(ImageSession):
    async def run(self, input, parameters):
        image = _image(await body(input), input)
        if image.frames[0].meta.pixel_format != 'bgra8':
            image = microimg.convert(image, 'bgra8')
        return DetachedBinaryChunk(microimg.encode_gif(image, dither=parameters['dither']), type_hint='image/gif',
                                   extension='gif')


def effectors(settings):
    """Паспорта: декодеры растра → декодеры вектора → кодировщики."""
    native = settings.native.enabled
    common = dict(execution=EXECUTION_POOL_ONLY, max_duration=CODEC_DURATION, cost=cost(native))
    made = []
    for fmt in formats.RASTER:
        parameters = [native_field(native)]
        if fmt.name == 'jpeg':
            parameters.append(Field('scale', 'int', default=1))
        if fmt.name in formats.EXIF_FORMATS:
            parameters.append(Field('auto_orient', 'bool', default=True))
        made.append(Decoder(name=f'decoder_image_{fmt.name}', session=DecodeSession, input_types=(fmt.hint,),
                            output_types=formats.RAW_HINTS, parameters=tuple(parameters), routable=True, lossy=False,
                            **common))
    vector = (native_field(native), Field('width', 'int', default=0), Field('height', 'int', default=0),
              Field('antialias', 'bool', default=True), Field('aa_samples', 'int', default=4),
              Field('fit_max', 'int', default=2048))
    for fmt in formats.VECTOR:
        made.append(Decoder(name=f'decoder_image_{fmt.name}', session=VectorDecodeSession, input_types=(fmt.hint,),
                            output_types=('image/bgra8',), parameters=vector, routable=False, lossy=True, **common))
    made.append(Converter(name='converter_image_metafile_to_svg', session=MetafileSession,
                          pairs={'image/emf': 'image/svg+xml', 'image/wmf': 'image/svg+xml'},
                          parameters=(native_field(native),), routable=False, lossy=True, **common))
    raws = formats.RAW_HINTS
    made += [
        Encoder(name='encoder_image_png', session=PngEncodeSession, input_types=raws, output_types=('image/png',),
                parameters=(native_field(native), Field('level', 'int', default=6)), routable=True, lossy=False,
                lossless_compression=True, lossy_compression=False, **common),
        Encoder(name='encoder_image_apng', session=ApngEncodeSession, input_types=raws, output_types=('image/apng',),
                parameters=(native_field(native), Field('level', 'int', default=6),
                            Field('duration_ms', 'int', default=settings.tools.frame_duration_ms)),
                routable=True, lossy=False, lossless_compression=True, lossy_compression=False, **common),
        Encoder(name='encoder_image_jpeg', session=JpegEncodeSession, input_types=raws, output_types=('image/jpeg',),
                parameters=(native_field(native), Field('quality', 'int', default=settings.jpeg.default_quality)),
                routable=True, lossy=True, lossless_compression=False, lossy_compression=True, **common),
        Encoder(name='encoder_image_gif', session=GifEncodeSession, input_types=raws, output_types=('image/gif',),
                parameters=(native_field(native), Field('dither', 'bool', default=False)),
                routable=True, lossy=True, lossless_compression=True, lossy_compression=True, **common),
    ]
    return made
