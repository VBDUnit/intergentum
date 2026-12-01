# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Содержимое документа (арх §9): разбор и анализаторы глубже шапки — в пуле воркеров.

Разбор `converter_<тип>_extract` — немаршрутизируемый конвертер, у которого один вход даёт несколько выходов (решение
владельца 28.10 вместо «извлекателя»-обработчика): документ → markdown (или псевдо-html) и картинки в исходном виде;
`part='tables'` — только таблицы (markdown или csv), `part='images'` — только картинки.
При `part='content', source_sections=True` извлекатель отдаёт текстовые чанки по исходным страницам, слайдам и листам.
Документ в инференс идёт плашкой (`routable=False`). Скрытое — по режиму: `ignore` по умолчанию,
`report` и `extract` — с пометкой, не вперемешку с видимым (арх §7 `read_document`).

Анализаторы `pages`, `format`, `encrypted` и сводный `info` открывают документ библиотекой (решение владельца 27.10:
глубже шапки — в пуле)."""
from kernel.entities.chunks import TextChunk
from kernel.entities.meta import AREA_SEMILOCAL
from kernel.multimodal import EXECUTION_POOL_ONLY, Analyzer, Converter, Field, Schema
from modules.documents import formats
from modules.documents.effectors.common import (IMAGE_HINTS, OTHER_HINT, PARSE_DURATION, DocumentSession, binary,
                                                body, fonts_field)

PARTS = ('content', 'tables', 'images')
TEXT_OUTPUTS = ('text/markdown', 'text/html', 'text/csv')
INFO = Schema((Field('format', 'str'), Field('pages', 'any'), Field('encrypted', 'bool'), Field('has_media', 'any'),
               Field('has_tables', 'any')))
VIEW_INFO = Schema((Field('format', 'str'), Field('pages', 'any'), Field('source_units', 'list')))
INT = Schema((Field('value', 'int'),))
OPTIONAL_INT = Schema((Field('value', 'any'),))
STR = Schema((Field('value', 'str'),))
BOOL = Schema((Field('value', 'bool'),))
SEARCH = Schema((Field('matches', 'list'), Field('refusal', 'any')))


class ExtractSession(DocumentSession):
    async def run(self, input, parameters):
        from modules.documents import engine
        data = await body(input)
        try:
            return self._extract(engine, data, parameters)
        except engine.Refusal as refusal:
            chunk = TextChunk('', type_hint='text/markdown')
            chunk.meta.set(AREA_SEMILOCAL, engine.REFUSAL_KEY, [refusal.key, refusal.values])
            return [chunk]

    def _extract(self, engine, data, parameters):
        part = parameters['part']
        if part == 'tables':
            found = engine.tables(data, pages=parameters['pages'], table_format=parameters['table_format'],
                                  show_uncertain=parameters['show_uncertain'])
            hint = 'text/csv' if parameters['table_format'] == 'csv' else 'text/markdown'
            tables = []
            for table, location in zip(found['tables'], found['locations']):
                chunk = TextChunk(table, type_hint=hint)
                if location:
                    chunk.meta.set(AREA_SEMILOCAL, engine.SOURCE_KEY, location)
                tables.append(chunk)
            return tables
        made = []
        if part == 'content':
            try:
                made = self._content(engine, data, parameters)
            except Exception as error:
                if not parameters['source_sections']:
                    raise
                hint = 'text/html' if parameters['format'] == 'html' else 'text/markdown'
                if isinstance(error, engine.Refusal):
                    return [_section_refusal(hint, error.key, error.values)]
                kind = engine.error_kind(error)
                if kind is None:
                    raise
                return [_section_refusal(hint, 'too_heavy' if kind == 'limit' else 'read_failed', {})]
        if part == 'images' or parameters['with_images']:
            picked = engine.images(data, limit=parameters['max_images'], pages=parameters['pages'] if part == 'images' else '')
            made += [binary(blob, hint) for blob, hint in picked]
        return made

    def _content(self, engine, data, parameters):
        options = dict(fmt=parameters['format'], pages=parameters['pages'], hidden=parameters['hidden'],
                       indexed=parameters['indexed'], show_uncertain=parameters['show_uncertain'])
        if parameters['source_sections']:
            contents = engine.read_sections(data, **options)
        else:
            contents = (engine.read(data, **options),)
        hint = 'text/html' if options['fmt'] == 'html' else 'text/markdown'
        chunks = []
        for content in contents:
            chunk = TextChunk(content['text'], type_hint=hint)
            if 'source_unit' in content:
                chunk.meta.set(AREA_SEMILOCAL, engine.SOURCE_UNIT_KEY, content['source_unit'])
                chunk.meta.set(AREA_SEMILOCAL, engine.SOURCE_KEY, content['source'])
                chunk.meta.set(AREA_SEMILOCAL, 'source.location', content['source'])
            if content['hidden_found']:
                chunk.meta.set(AREA_SEMILOCAL, engine.HIDDEN_KEY, True)
            chunks.append(chunk)
        return chunks


def _section_refusal(hint, key, values):
    chunk = TextChunk('', type_hint=hint)
    chunk.meta.set(AREA_SEMILOCAL, 'documents.refusal', [key, values])
    chunk.meta.set(AREA_SEMILOCAL, 'source.refusal', True)
    return chunk


class InfoSession(DocumentSession):
    async def run(self, input, parameters):
        from modules.documents import engine
        data = await body(input)
        what = parameters['measure']
        if what == 'view_info':
            return engine.view_info(data)
        if what == 'pages':
            return {'value': engine.page_count(data) or 0}
        if what == 'source_count':
            return {'value': engine.source_count(data)}
        if what == 'sheet_number':
            return {'value': engine.sheet_number(data, parameters['sheet']) or 0}
        found = engine.info(data, brief=parameters['brief'])
        if what == 'info':
            return found
        return {'value': found[what] if found[what] is not None else False}


class LayoutSession(DocumentSession):
    async def run(self, input, parameters):
        from modules.documents import engine
        return engine.layout_facts(await body(input), parameters['page'])


class SearchSession(DocumentSession):
    async def run(self, input, parameters):
        from modules.documents import engine
        data = await body(input)
        try:
            found = engine.search_document(data, parameters['query'], pages=parameters['pages'],
                                           snippet=parameters['snippet'], limit=parameters['limit'],
                                           show_uncertain=parameters['show_uncertain'],
                                           pptx_show_uncertain=parameters['pptx_show_uncertain'])
        except engine.Refusal as refusal:
            return {'matches': [], 'refusal': [refusal.key, refusal.values]}
        return {'matches': [[label, text] for label, text in found], 'refusal': None}


def effectors(settings, normalize):
    """Паспорта: разбор по формату → анализаторы сведений."""
    common = dict(execution=EXECUTION_POOL_ONLY, max_duration=PARSE_DURATION, routable=False)
    # Раскладка страниц зависит от шрифтов (другие метрики — другой перенос строк): число страниц и чтение по страницам
    # обязаны раскладывать теми же шрифтами, что рисование (`[render].system_fonts`), иначе две правды о страницах —
    # просмотрщик спрашивал третью страницу документа, которую рендер не рисовал (12.11, отчёт NVIDIA: 3 против 2).
    fonts = fonts_field(settings.render.system_fonts)
    read = settings.read
    parameters = (Field('part', 'str', default='content'), Field('format', 'str', default=read.default_format),
                  Field('pages', 'str', default=''), Field('hidden', 'str', default=read.hidden_mode),
                  Field('indexed', 'bool', default=False), Field('source_sections', 'bool', default=False),
                  Field('with_images', 'bool', default=False), Field('table_format', 'str', default='markdown'),
                  Field('max_images', 'int', default=settings.search.max_images),
                  fonts)
    outputs = TEXT_OUTPUTS + IMAGE_HINTS + (OTHER_HINT,)
    made = [Converter(name=f'converter_{normalize(fmt.hint)}_extract', session=ExtractSession,
                      pairs=tuple((fmt.hint, output) for output in outputs), parameters=parameters + (
                          Field('show_uncertain', 'bool', default=(read.pptx_show_uncertain if fmt is formats.PPTX
                                                                   else read.pdf_show_uncertain)),), lossy=False,
                      **common)
            for fmt in formats.ALL]
    for what, schema in (('info', INFO), ('view_info', VIEW_INFO), ('pages', INT), ('source_count', OPTIONAL_INT), ('sheet_number', INT),
                         ('format', STR), ('encrypted', BOOL)):
        made.append(Analyzer(name=f'analyzer_document_{what}', session=InfoSession, input_types=formats.ALL_HINTS,
                             parameters=(Field('measure', 'str', default=what), Field('brief', 'bool', default=False),
                                         Field('sheet', 'str', default=''), fonts), output_schema=schema, cost=100,
                             **common))
    layout = Schema((Field('format', 'str'), Field('source', 'int'), Field('name', 'str'),
                     Field('images', 'int'), Field('shapes', 'int'), Field('tables', 'any'),
                     Field('header', 'any'), Field('footer', 'any'), Field('header_page', 'any'),
                     Field('footer_page', 'any'), Field('outside', 'bool'), Field('anchors', 'int')))
    made.append(Analyzer(name='analyzer_document_layout', session=LayoutSession, input_types=formats.ALL_HINTS,
                         parameters=(Field('page', 'int'), fonts), output_schema=layout, cost=100, **common))
    made.append(Analyzer(name='analyzer_document_search', session=SearchSession, input_types=formats.ALL_HINTS,
                         parameters=(Field('query', 'str'), Field('pages', 'str', default=''), Field('snippet', 'int'),
                                     Field('limit', 'int'), Field('show_uncertain', 'bool',
                                                                  default=read.pdf_show_uncertain),
                                     Field('pptx_show_uncertain', 'bool', default=read.pptx_show_uncertain), fonts),
                         output_schema=SEARCH, cost=100, **common))
    return made
