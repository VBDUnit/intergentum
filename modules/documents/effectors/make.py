# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Создание и правка (арх §9): генераторы документов, графиков, формул и кодов, обработчик правки.

- `generator_document_office` — разметка → docx / pptx / xlsx (с вёрсткой — microooxml, лёгкий docx из markdown —
  microdocx; родная диаграмма или автофигура Office — в новом документе, решение владельца 27.10), пул;
- `generator_document_pdf` — markdown или разметка → pdf (в т. ч. ГОСТ: профиль `gost-7.32`, `gost-2.105-eskd`,
  `gost-r-7.0.97`), пул;
- `generator_document_chart` и `generator_document_formula` — график и формула → svg или png (растр — своя копия
  microimg), пул (решение владельца 27.10: честный тяжёлый график считается секунды);
- `generator_document_code` — QR и штрихкод → svg, в процессе (миллисекунды, чужих форматов не разбирает);
- `processor_document_apply` — правка на месте списком шагов `steps` (docx, xlsx; порядок слайдов pptx), пул;
- `processor_document_pdf_merge` — набор pdf → один pdf (страницы каждого — `pages`, по порядку), пул;
- `processor_document_pdf_split` — pdf → набор pdf (`ranges`; пусто — по странице), пул;
- `converter_document_to_pdf` — docx, pptx, xlsx → pdf (текст текстом, шрифты встроены), пул.

Картинки для вставки приходят во входе генератора байтами (`images`: ссылка → байты) — в пределах потолка структуры
менеджера мультимодальности. Имена рядов и столбцов задаёт агент на любом языке, а ключи структуры менеджера — только
`snake_case` латиницей: такие данные едут списком пар «имя — значения» (`columns`, `series`), ключи словарей — свои."""
from kernel.multimodal import (EXECUTION_IN_PROCESS_ONLY, EXECUTION_POOL_ONLY, Converter, Field, Generator, Processor,
                               Schema, SingleShotSession)
from kernel.entities.meta import AREA_SEMILOCAL
from modules.documents import formats
from modules.documents.effectors.common import (CODE_DURATION, DRAW_DURATION, PARSE_DURATION, DocumentSession, binary,
                                                body, fonts_field)

OFFICE_INPUT = Schema((Field('content', 'str', default=''), Field('markup', 'str', default='markdown'),
                       Field('format', 'str'), Field('profile', 'any', default=None), Field('images', 'dict', default={}),
                       Field('chart', 'any', default=None), Field('shape', 'any', default=None)))
PDF_INPUT = Schema((Field('content', 'str'), Field('markup', 'str', default='markdown'),
                    Field('profile', 'any', default=None), Field('images', 'dict', default={})))
CHART_INPUT = Schema((Field('kind', 'str'), Field('type', 'str'), Field('data', 'any'),
                      Field('projection', 'str', default=''), Field('theme', 'str', default=''),
                      Field('title', 'str', default=''), Field('xlabel', 'str', default=''),
                      Field('ylabel', 'str', default=''), Field('legend', 'bool', default=False),
                      Field('x', 'str', default=''), Field('y', 'str', default=''), Field('hue', 'str', default=''),
                      Field('ci', 'any', default=None)))
FORMULA_INPUT = Schema((Field('formula', 'str'), Field('size', 'int', default=24)))
CODE_INPUT = Schema((Field('data', 'str'), Field('symbology', 'str', default='qr'), Field('ecc', 'str', default='M'),
                     Field('version', 'any', default=None), Field('shape', 'str', default=''),
                     Field('eye_shape', 'str', default=''), Field('gradient', 'str', default=''),
                     Field('logo', 'any', default=None), Field('frame', 'str', default='')))
PICTURES = ('image/svg+xml', 'image/png')
#: Предупреждения создания (канал `Document.warnings` семейства microdoc 1.4.0) — в мете чанка, агенту в ответе тула.
WARNINGS_KEY = 'documents.warnings'


def _created(document, hint, extension):
    """Документ либы → чанк; что из разметки не подействовало — словами в мету (документ при этом создан)."""
    from modules.documents import engine
    chunk = binary(document.bytes, hint, extension)
    warnings = engine.warnings_of(document)
    if warnings:
        chunk.meta.set(AREA_SEMILOCAL, WARNINGS_KEY, warnings)
    return chunk


class OfficeSession(DocumentSession):
    async def run(self, input, parameters):
        from modules.documents import engine
        to = input['format']
        if input.get('chart'):
            data = engine.office_with_chart(input['chart'], to)
        elif input.get('shape'):
            data = engine.office_with_shape(input['shape'], to)
        else:
            return _created(engine.made(input['content'], to=to, markup=input['markup'], profile=input.get('profile'),
                                        images=input.get('images') or None), formats.BY_NAME[to].hint, to)
        return binary(data, formats.BY_NAME[to].hint, to)


class PdfSession(DocumentSession):
    async def run(self, input, parameters):
        from modules.documents import engine
        return _created(engine.made(input['content'], to='pdf', markup=input['markup'], profile=input.get('profile'),
                                    images=input.get('images') or None), formats.PDF.hint, 'pdf')


def _picture(svg, parameters):
    from modules.documents import engine
    if parameters['format'] == 'svg':
        return binary(svg.encode('utf-8'), 'image/svg+xml', 'svg')
    return binary(engine.svg_to_png(svg, parameters['width']), 'image/png', 'png')


class ChartSession(DocumentSession):
    async def run(self, input, parameters):
        from modules.documents import engine
        svg, _warnings = engine.plot(dict(input))
        return _picture(svg, parameters)


class FormulaSession(DocumentSession):
    async def run(self, input, parameters):
        from modules.documents import engine
        svg, _notes = engine.formula(input['formula'], size=input['size'])
        return _picture(svg, parameters)


class CodeSession(SingleShotSession):
    def process(self, input, parameters):
        from modules.documents import engine
        return binary(engine.code(dict(input)).encode('utf-8'), 'image/svg+xml', 'svg')


class ApplySession(DocumentSession):
    async def run(self, input, parameters):
        from modules.documents import engine
        data, fmt, _done = engine.edit(await body(input), list(parameters['steps']))
        return binary(data, formats.BY_NAME[fmt].hint, fmt)


class MergeSession(DocumentSession):
    async def run(self, input, parameters):
        from modules.documents import engine
        chunks = list(input) if isinstance(input, (list, tuple)) else [input]
        pages = list(parameters['pages']) + [''] * (len(chunks) - len(parameters['pages']))
        data = engine.merge_pdf([(await body(chunk), spec) for chunk, spec in zip(chunks, pages)])
        return binary(data, formats.PDF.hint, 'pdf')


class SplitSession(DocumentSession):
    async def run(self, input, parameters):
        from modules.documents import engine
        return [binary(part, formats.PDF.hint, 'pdf')
                for part in engine.split_pdf(await body(input), parameters['ranges'])]


class ToPdfSession(DocumentSession):
    async def run(self, input, parameters):
        from modules.documents import engine
        return binary(engine.office_to_pdf(await body(input)), formats.PDF.hint, 'pdf')


def effectors(settings):
    """Паспорта: генераторы документов → графики, формулы, коды → правка → склейка, разбивка, перевод в pdf."""
    pool = dict(execution=EXECUTION_POOL_ONLY, routable=False)
    plot = settings.plot
    picture = (Field('format', 'str', default=plot.default_format), Field('width', 'int', default=plot.chart_width))
    return [
        Generator(name='generator_document_office', session=OfficeSession, output_types=formats.OFFICE_HINTS,
                  input_schema=OFFICE_INPUT, max_duration=PARSE_DURATION, **pool),
        Generator(name='generator_document_pdf', session=PdfSession, output_types=(formats.PDF.hint,),
                  input_schema=PDF_INPUT, max_duration=PARSE_DURATION, **pool),
        Generator(name='generator_document_chart', session=ChartSession, output_types=PICTURES,
                  input_schema=CHART_INPUT, parameters=picture, max_duration=DRAW_DURATION, **pool),
        Generator(name='generator_document_formula', session=FormulaSession, output_types=PICTURES,
                  input_schema=FORMULA_INPUT, parameters=picture, max_duration=DRAW_DURATION, **pool),
        Generator(name='generator_document_code', session=CodeSession, output_types=('image/svg+xml',),
                  input_schema=CODE_INPUT, execution=EXECUTION_IN_PROCESS_ONLY, routable=False,
                  max_duration=CODE_DURATION),
        Processor(name='processor_document_apply', session=ApplySession, types=formats.OFFICE_HINTS,
                  parameters=(Field('steps', 'list'),), max_duration=PARSE_DURATION, **pool),
        Processor(name='processor_document_pdf_merge', session=MergeSession, types=(formats.PDF.hint,),
                  parameters=(Field('pages', 'list', default=[]),), max_duration=PARSE_DURATION, **pool),
        Processor(name='processor_document_pdf_split', session=SplitSession, types=(formats.PDF.hint,),
                  parameters=(Field('ranges', 'list', default=[]),), max_duration=PARSE_DURATION, **pool),
        Converter(name='converter_document_to_pdf', session=ToPdfSession,
                  pairs={hint: formats.PDF.hint for hint in formats.OFFICE_HINTS},
                  parameters=(fonts_field(settings.render.system_fonts),), lossy=True, max_duration=PARSE_DURATION,
                  **pool),
    ]
