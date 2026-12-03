# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Бекенд-часть просмотрщика документов (арх §6 `.gui/viewers`; решение владельца 27.10 — публичная функция модуля,
страница рисуется эффектором в пуле воркеров, не в процессе системы). Только рендер для показа, ничего не меняет.

Операции кадра:
- `info` — число страниц и формат (словарь);
- `page` (`args.page` — с нуля; `args.format` — `svg` по умолчанию или `png` с `args.dpi`) — одна страница: вектором
  (буквы — кривыми, контур каждого глифа в svg один раз, вхождения — ссылками; масштаб без потери резкости — арх §9
  `processor_document_render_page`: «растр или вектор») либо растром;
- `thumbs` (`args.from`, `args.count`, `args.width`) — превью подряд для полосы, списком байт png.

Ожидаемый отказ (не документ, нет такой страницы, зашифрован, битый файл) — ответ-структура `{'error': код}`: кадр
пишет человеку свою надпись по коду. Исключение — только поломка (неизвестная `op`).

Эффекторам идёт сам чанк из кадра (`api.chunk`, ответ сессии gui 28.10): тело в память не копируется."""
from kernel.multimodal import EffectorExecutionError
from modules.documents import formats, state
from modules.documents.tools.common import typed

OPS = ('info', 'page', 'thumbs')
SVG, PNG = 'svg', 'png'
STRUCT = 'application/vbdunit-intergentum-record'
NOT_DOCUMENT, NO_PAGE, ENCRYPTED, BROKEN = 'not_document', 'no_page', 'encrypted', 'broken'
PIXELS_PER_INCH = 72
MAX_THUMBS = 24


class _Refused(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def _effector(name):
    return state.CTX.kernel_get_effector_atomic(name)


async def _bytes(chunk):
    return bytes(await chunk.read_all_async())


async def _render(op, args, api):
    fmt = await formats.recognize_chunk(api.chunk)
    if fmt is None:
        raise _Refused(NOT_DOCUMENT)
    chunk = typed(api.chunk, fmt)
    found = await _effector('analyzer_document_view_info').invoke_async(chunk)
    count = found['pages']
    if count is None:
        raise _Refused(ENCRYPTED)
    if op == 'info':
        return STRUCT, {'page_count': count, 'format': found['format'], 'source_units': found['source_units']}
    render = _effector('converter_document_render_png')
    if op == 'page':
        index = int(args.get('page', 0))
        if not 0 <= index < count:
            raise _Refused(NO_PAGE)
        kind = str(args.get('format', SVG))
        if kind not in (SVG, PNG):
            raise ValueError(f'format is svg or png, got {kind!r}')
        if kind == SVG:
            made = await _effector('converter_document_render_svg').invoke_async(
                chunk, {'pages': str(index + 1), 'glyphs': 'curves', 'background': 'white'})
            return 'image/svg+xml', await _bytes(made[0])
        dpi = int(args.get('dpi', state.SETTINGS.render.default_dpi))
        made = await render.invoke_async(chunk, {'pages': str(index + 1), 'dpi': max(10, min(dpi, 600)),
                                                 'background': 'white'})
        return 'image/png', await _bytes(made[0])
    first = int(args.get('from', 0))
    amount = max(1, min(int(args.get('count', 8)), MAX_THUMBS))
    if not 0 <= first < count:
        raise _Refused(NO_PAGE)
    last = min(count, first + amount)
    width = int(args.get('width', state.SETTINGS.render.thumb_width))
    made = await render.invoke_async(chunk, {'pages': f'{first + 1}-{last}', 'background': 'white',
                                             'dpi': max(8, round(width * PIXELS_PER_INCH / 612))})
    return STRUCT, {'from': first, 'pages': [await _bytes(item) for item in made]}


async def render_document_view(chunk_id, op, args, api):
    """Публичная функция (асинхронная): `(content_type, payload)` — байты svg или png либо словарь."""
    if op not in OPS:
        raise ValueError(f'op is one of {", ".join(OPS)}, got {op!r}')
    try:
        return await _render(op, args, api)
    except _Refused as refusal:
        return STRUCT, {'error': refusal.code}
    except EffectorExecutionError:
        return STRUCT, {'error': BROKEN}


FUNCTIONS = (('render_document_view', render_document_view,
              'Бекенд просмотрщика документов: число страниц, страница вектором (svg) или растром, полоса превью.'),)
