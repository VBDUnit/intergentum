# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Страницы и фото (арх §9) — в пуле воркеров.

Рисование страниц — конвертеры по выходу: `converter_document_render_png`, `_svg`, `_bmp` (тип выхода у конвертера
один на вход, поэтому три паспорта; канон называл один обработчик — вход и выход у обработчика одного типа, к правке
канона). Вход — pdf, docx, pptx, xlsx (`microviz` 1.0.1 рисует все четыре; решение владельца 27.10). Выход — по чанку
на страницу. `converter_document_overview` — обзорный лист: мелкие страницы, сшитые своей копией microimg с номерами.
`converter_document_qr_read` — QR на фотографии → по каждому коду строка сведений (версия, коррекция, положение в
пикселях исходного кадра) и содержимое; пусто — кода нет; `every` — все коды кадра."""
from kernel.entities.chunks import TextChunk
from kernel.multimodal import EXECUTION_POOL_ONLY, Converter, Field
from modules.documents import formats
from modules.documents.effectors.common import DRAW_DURATION, DocumentSession, binary, body, fonts_field

PHOTO_HINTS = ('image/png', 'image/jpeg', 'image/gif', 'image/bmp', 'image/tiff', 'image/webp')


class RenderSession(DocumentSession):
    async def run(self, input, parameters):
        from modules.documents import engine
        made, _count = engine.render(await body(input), pages=parameters['pages'], dpi=parameters['dpi'],
                                     out=parameters['out'], glyphs=parameters['glyphs'],
                                     background=parameters['background'] or None)
        return [binary(data, hint) for data, hint, _number in made]


class OverviewSession(DocumentSession):
    async def run(self, input, parameters):
        from modules.documents import engine
        png, _shown, _count = engine.overview(await body(input), pages=parameters['pages'],
                                              thumb_width=parameters['thumb_width'], columns=parameters['columns'])
        return binary(png, 'image/png', 'png')


class QrReadSession(DocumentSession):
    async def run(self, input, parameters):
        from modules.documents import engine
        region = tuple(parameters['region']) if parameters['region'] else None
        found = engine.read_qr(await body(input), region=region, max_pixels=parameters['max_pixels'],
                               max_version=parameters['max_version'], every=parameters['every'])
        return TextChunk('\n\n'.join(_describe(item) for item in found), type_hint='text/plain')


def _describe(item):
    """Найденный код текстом: строка сведений (версия, коррекция, положение `x,y,w,h` в пикселях), затем содержимое."""
    box = item['box']
    where = f'; box {box[0]},{box[1]},{box[2]},{box[3]}' if box else ''
    return f'QR version {item["version"]}, error correction {item["ecc"]}{where}\n{item["text"]}'


def effectors(settings):
    render = settings.render
    common = dict(execution=EXECUTION_POOL_ONLY, max_duration=DRAW_DURATION, routable=False, lossy=True)
    made = []
    for out, hint in (('png', 'image/png'), ('svg', 'image/svg+xml'), ('bmp', 'image/bmp')):
        made.append(Converter(name=f'converter_document_render_{out}', session=RenderSession,
                              pairs={fmt.hint: hint for fmt in formats.ALL},
                              parameters=(fonts_field(render.system_fonts), Field('pages', 'str', default='1'),
                                          Field('dpi', 'int', default=render.default_dpi),
                                          Field('out', 'str', default=out), Field('glyphs', 'str', default='text'),
                                          Field('background', 'str', default='')), **common))
    made.append(Converter(name='converter_document_overview', session=OverviewSession,
                          pairs={fmt.hint: 'image/png' for fmt in formats.ALL},
                          parameters=(fonts_field(render.system_fonts), Field('pages', 'str', default=''),
                                      Field('thumb_width', 'int', default=render.thumb_width),
                                      Field('columns', 'int', default=0)), **common))
    made.append(Converter(name='converter_document_qr_read', session=QrReadSession,
                          pairs={hint: 'text/plain' for hint in PHOTO_HINTS},
                          parameters=(Field('region', 'list', default=[]), Field('max_pixels', 'int', default=1000000),
                                      Field('max_version', 'int', default=20), Field('every', 'bool', default=False)),
                          **common))
    return made
