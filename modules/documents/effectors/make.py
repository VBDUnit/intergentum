# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Создание и правка (арх §9): генераторы документов, графиков, формул и кодов, обработчик правки.

- `generator_document_office` — разметка → docx / pptx / xlsx (microooxml; родная диаграмма или автофигура Office
  — в новом документе, решение владельца 27.10), пул;
- `generator_document_pdf` — markdown или разметка → pdf (в т. ч. ГОСТ: профиль `gost-7.32`, `gost-2.105-eskd`,
  `gost-r-7.0.97`), пул;
- `converter_document_from_markup` — текст разметки и чанки картинок → документ, пул;
- `generator_document_chart` и `generator_document_formula` — график и формула → svg или png (растр — своя копия
  microimg), пул (решение владельца 27.10: честный тяжёлый график считается секунды);
- `generator_document_code` — QR и штрихкод → svg, в процессе (миллисекунды, чужих форматов не разбирает);
- `processor_document_apply` — правка на месте списком шагов `steps` (docx, xlsx; порядок слайдов pptx), пул;
- `processor_document_pdf_merge` — набор pdf → один pdf (страницы каждого — `pages`, по порядку), пул;
- `processor_document_pdf_split` — pdf → набор pdf (`ranges`; пусто — по странице), пул;
- `converter_document_to_pdf` — docx, pptx, xlsx → pdf (текст текстом, шрифты встроены), пул.

Конвертер читает тела вложений в воркере и передаёт библиотеке словарь с видимыми именами.
Имена рядов и столбцов едут списком пар «имя — значения» (`columns`, `series`)."""
from kernel.entities.chunks import TextChunk
from kernel.multimodal import (EXECUTION_IN_PROCESS_ONLY, EXECUTION_POOL_ONLY, Converter, EffectorInputError,
                               Field, Generator, Processor, Schema, SingleShotSession, UNIVERSAL_BINARY,
                               UNIVERSAL_BINARY_AND_TEXT)
from kernel.entities.meta import AREA_SEMILOCAL
from modules.documents import formats, texts
from modules.documents.effectors.common import (CODE_DURATION, DRAW_DURATION, PARSE_DURATION, DocumentSession, binary,
                                                body, fonts_field)

OFFICE_INPUT = Schema((Field('content', 'str', default=''), Field('markup', 'str', default='markdown'),
                       Field('format', 'str'), Field('profile', 'any', default=None), Field('images', 'dict', default={}),
                       Field('formulas', 'bool', default=False), Field('chart', 'any', default=None), Field('shape', 'any', default=None)))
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
MARKUP_HINTS = {'html': 'text/html', 'markdown': 'text/markdown'}
MARKUP_BY_HINT = {hint: markup for markup, hint in MARKUP_HINTS.items()}
#: Записи `Document.warnings` — в мете чанка, агенту в ответе тула.
WARNINGS_KEY = 'documents.warnings'
CELL_ADDRESSES_KEY = 'documents.edited_cells'


def _document_result(data, extension, warnings):
    chunk = binary(data, formats.BY_NAME[extension].hint, extension)
    records = [
        {'code': w.code, 'part': w.part, 'ref': w.ref, 'message': w.message, 'count': w.count}
        for w in warnings
    ]
    if records:
        chunk.meta.set(AREA_SEMILOCAL, WARNINGS_KEY, records)
    return chunk


def _create(source, to, language=texts.DEFAULT_LANGUAGE):
    from modules.documents import engine
    _read, ooxml, _docx, pdf, _viz = engine.libs()
    try:
        if source.get('chart'):
            document = engine.office_with_chart(source['chart'], to)
        elif source.get('shape'):
            document = engine.office_with_shape(source['shape'], to)
        else:
            document = engine.made(source['content'], to=to, markup=source['markup'], profile=source['profile'],
                                   images=source['images'], formulas=source.get('formulas', False))
    except ooxml.CellFormulaError as error:
        raise EffectorInputError(f"{error.address}: {texts.text_in(language, error.key, **error.values)}") from error
    except (ooxml.MalformedError, ooxml.UnsupportedError, pdf.MalformedError, pdf.UnsupportedError) as error:
        raise EffectorInputError(str(error)) from error
    return _document_result(document.bytes, to, document.warnings)


class CreateSession(DocumentSession):
    async def run(self, input, parameters):
        return _create(input, input.get('format', 'pdf'))


async def _image_bodies(objects):
    named = {}
    for chunk in objects:
        name = chunk.visible_name
        if isinstance(chunk, TextChunk):
            raise EffectorInputError(f'provide {name!r} as an image attachment')
        other = named.setdefault(name, chunk)
        if other.id != chunk.id:
            raise EffectorInputError(f'two different attachments are named {name!r}; rename one and update its reference')
    return {name: await body(chunk) for name, chunk in named.items()}


class MarkupSession(DocumentSession):
    async def run(self, input, parameters):
        chunks = input if isinstance(input, (list, tuple)) else [input]
        source, *objects = chunks
        to = parameters['format']
        if to not in formats.BY_NAME:
            raise EffectorInputError(f'unsupported output format {to!r}')
        if not isinstance(source, TextChunk) or source.type_hint not in MARKUP_BY_HINT:
            raise EffectorInputError('the first input must be a Markdown or HTML text chunk')
        markup = MARKUP_BY_HINT[source.type_hint]
        if to in ('pptx', 'xlsx') and markup != 'html':
            raise EffectorInputError(f'{to} requires HTML markup')

        images = await _image_bodies(objects)
        return _create(dict(content=source.text, markup=markup,
                            profile=parameters['profile'], images=images, formulas=parameters['formulas']), to, parameters['language'])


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
        chunks = input if isinstance(input, (list, tuple)) else [input]
        source, *objects = chunks
        if isinstance(source, TextChunk) or source.type_hint not in formats.OFFICE_HINTS:
            raise EffectorInputError('the first input must be an Office document')
        images = await _image_bodies(objects)
        viz = engine.libs()[-1]
        try:
            data, fmt, done, warnings = engine.edit(await body(source), list(parameters['steps']), images=images)
        except viz.CellFormulaError as error:
            language = parameters['language']
            raise EffectorInputError(f"{error.address}: {texts.text_in(language, error.key, **error.values)}") from error
        except (viz.MalformedError, viz.UnsupportedError) as error:
            raise EffectorInputError(str(error)) from error
        result = _document_result(data, fmt, warnings)
        addresses = [value for step, value in zip(parameters['steps'], done) if step['op'] == 'set_cell']
        if addresses:
            result.meta.set(AREA_SEMILOCAL, CELL_ADDRESSES_KEY, addresses)
        return result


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
        data, warnings = engine.office_to_pdf(await body(input))
        return _document_result(data, 'pdf', warnings)


def effectors(settings):
    """Паспорта: генераторы документов → графики, формулы, коды → правка → склейка, разбивка, перевод в pdf."""
    pool = dict(execution=EXECUTION_POOL_ONLY, routable=False)
    plot = settings.plot
    language = Field('language', 'str', default=texts.DEFAULT_LANGUAGE)
    picture = (Field('format', 'str', default=plot.default_format), Field('width', 'int', default=plot.chart_width))
    return [
        Converter(name='converter_document_from_markup', session=MarkupSession, lossy=True,
                  universality=UNIVERSAL_BINARY_AND_TEXT, output_types=(*formats.OFFICE_HINTS, formats.PDF.hint),
                  parameters=(Field('format', 'str'), Field('profile', 'any', default=None), Field('formulas', 'bool', default=False), language),
                  max_duration=PARSE_DURATION, **pool),
        Generator(name='generator_document_office', session=CreateSession, output_types=formats.OFFICE_HINTS,
                  input_schema=OFFICE_INPUT, max_duration=PARSE_DURATION, **pool),
        Generator(name='generator_document_pdf', session=CreateSession, output_types=(formats.PDF.hint,),
                  input_schema=PDF_INPUT, max_duration=PARSE_DURATION, **pool),
        Generator(name='generator_document_chart', session=ChartSession, output_types=PICTURES,
                  input_schema=CHART_INPUT, parameters=picture, max_duration=DRAW_DURATION, **pool),
        Generator(name='generator_document_formula', session=FormulaSession, output_types=PICTURES,
                  input_schema=FORMULA_INPUT, parameters=picture, max_duration=DRAW_DURATION, **pool),
        Generator(name='generator_document_code', session=CodeSession, output_types=('image/svg+xml',),
                  input_schema=CODE_INPUT, execution=EXECUTION_IN_PROCESS_ONLY, routable=False,
                  max_duration=CODE_DURATION),
        Processor(name='processor_document_apply', session=ApplySession, types=formats.OFFICE_HINTS,
                  parameters=(Field('steps', 'list'), language), max_duration=PARSE_DURATION, universality=UNIVERSAL_BINARY,
                  **pool),
        Processor(name='processor_document_pdf_merge', session=MergeSession, types=(formats.PDF.hint,),
                  parameters=(Field('pages', 'list', default=[]),), max_duration=PARSE_DURATION, **pool),
        Processor(name='processor_document_pdf_split', session=SplitSession, types=(formats.PDF.hint,),
                  parameters=(Field('ranges', 'list', default=[]),), max_duration=PARSE_DURATION, **pool),
        Converter(name='converter_document_to_pdf', session=ToPdfSession,
                  pairs={hint: formats.PDF.hint for hint in formats.OFFICE_HINTS},
                  parameters=(fonts_field(settings.render.system_fonts),), lossy=True, max_duration=PARSE_DURATION,
                  **pool),
    ]
