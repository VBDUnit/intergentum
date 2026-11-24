# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Содержимое документа (арх §9): разбор и анализаторы глубже шапки — в пуле воркеров.

Разбор `converter_<тип>_extract` — немаршрутизируемый конвертер, у которого один вход даёт несколько выходов (решение
владельца 28.10 вместо «извлекателя»-обработчика): документ → markdown (или псевдо-html) и картинки в исходном виде;
`part='tables'` — только таблицы (markdown или csv), `part='images'` — только картинки. Разбор составного типа в
автоподготовке под модель не участвует (`routable=false`, документ в инференс идёт плашкой). Скрытое — по режиму: `ignore` по умолчанию,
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
INT = Schema((Field('value', 'int'),))
STR = Schema((Field('value', 'str'),))
BOOL = Schema((Field('value', 'bool'),))


class ExtractSession(DocumentSession):
    async def run(self, input, parameters):
        from modules.documents import engine
        data = await body(input)
        part = parameters['part']
        if part == 'tables':
            found = engine.tables(data, pages=parameters['pages'], table_format=parameters['table_format'])
            hint = 'text/csv' if parameters['table_format'] == 'csv' else 'text/markdown'
            return [TextChunk(table, type_hint=hint) for table in found['tables']]
        made = []
        if part == 'content':
            hint = 'text/html' if parameters['format'] == 'html' else 'text/markdown'
            if parameters['source_sections']:
                try:
                    for text, unit, label, hidden in engine.read_sections(
                            data, fmt=parameters['format'], pages=parameters['pages'],
                            hidden=parameters['hidden'], indexed=parameters['indexed']):
                        chunk = TextChunk(text, type_hint=hint)
                        chunk.meta.set(AREA_SEMILOCAL, 'documents.source_unit', unit)
                        chunk.meta.set(AREA_SEMILOCAL, 'documents.source', label)
                        chunk.meta.set(AREA_SEMILOCAL, 'source.location', label)
                        if hidden:
                            chunk.meta.set(AREA_SEMILOCAL, 'documents.hidden_found', True)
                        made.append(chunk)
                except engine.Refusal as error:
                    return [_section_refusal(hint, error.key, error.values)]
                except Exception as error:
                    kind = engine.error_kind(error)
                    if kind is None:
                        raise
                    key = 'too_heavy' if kind == 'limit' else 'broken'
                    return [_section_refusal(hint, key, {'error': str(error)})]
            else:
                content = engine.read(data, fmt=parameters['format'], pages=parameters['pages'],
                                      hidden=parameters['hidden'])
                made.append(TextChunk(content['text'], type_hint=hint))
        if part == 'images' or parameters['with_images']:
            picked, _total = engine.images(data, limit=parameters['max_images'])
            made += [binary(blob, hint) for blob, hint in picked]
        return made


def _section_refusal(hint, key, values):
    chunk = TextChunk('', type_hint=hint)
    chunk.meta.set(AREA_SEMILOCAL, 'documents.refusal', [key, values])
    chunk.meta.set(AREA_SEMILOCAL, 'source.refusal', True)
    return chunk


class InfoSession(DocumentSession):
    async def run(self, input, parameters):
        from modules.documents import engine
        found = engine.info(await body(input))
        what = parameters['measure']
        if what == 'info':
            return found
        return {'value': found[what] if found[what] is not None else (0 if what == 'pages' else False)}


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
                  Field('with_images', 'bool', default=False), Field('table_format', 'str', default='markdown'),
                  Field('max_images', 'int', default=settings.search.max_images),
                  Field('source_sections', 'bool', default=False), Field('indexed', 'bool', default=False), fonts)
    outputs = TEXT_OUTPUTS + IMAGE_HINTS + (OTHER_HINT,)
    made = [Converter(name=f'converter_{normalize(fmt.hint)}_extract', session=ExtractSession,
                      pairs=tuple((fmt.hint, output) for output in outputs), parameters=parameters, lossy=False,
                      **common)
            for fmt in formats.ALL]
    for what, schema in (('info', INFO), ('pages', INT), ('format', STR), ('encrypted', BOOL)):
        made.append(Analyzer(name=f'analyzer_document_{what}', session=InfoSession, input_types=formats.ALL_HINTS,
                             parameters=(Field('measure', 'str', default=what), fonts), output_schema=schema, cost=100,
                             **common))
    return made
