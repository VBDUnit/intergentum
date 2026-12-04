# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Распознавание MHTML по шапке и подготовка статического представления в пуле."""
from kernel.entities.chunks import TextChunk
from kernel.multimodal import (EXECUTION_POOL_ONLY, UNIVERSAL_BINARY, Analyzer, AsyncSingleShotSession, Converter,
                               Field, Schema, SingleShotSession, SyncAttemptRefusedError)
from kernel.serialization.structural.detached_chunk import DetachedBinaryChunk
from modules.universal_access.effectors.recognize import RECOGNIZED, TokensSession
from modules.universal_access.lib import web_preview

PREPARE = 'converter_any_web_page_preview'
REFERENCES = 'analyzer_any_web_page_preview_references'


def _archive(chunk, head):
    matched = web_preview.archive_header(bytes(head), chunk.extension, chunk.type_hint)
    return {'value': web_preview.MHTML if matched else None, 'extensions': list(web_preview.MHTML_EXTENSIONS)}


class IsArchive(SingleShotSession):
    def process(self, input, parameters):
        head = input.try_read(0, min(input.size, web_preview.HEADER_BYTES))
        if head is None:
            raise SyncAttemptRefusedError('MHTML header is not in memory')
        return _archive(input, head)


class IsArchiveAsync(AsyncSingleShotSession):
    async def process(self, input, parameters):
        head = await input.read_async(0, min(input.size, web_preview.HEADER_BYTES))
        return _archive(input, head)


class References(AsyncSingleShotSession):
    async def process(self, input, parameters):
        if input.size > web_preview.MAX_SOURCE:
            return {'error': 'too-large', 'names': []}
        return web_preview.image_references(bytes(await input.read_all_async()), parameters['charset'],
                                            parameters['limit'])


class Prepare(AsyncSingleShotSession):
    async def process(self, input, parameters):
        if input.size > web_preview.MAX_SOURCE:
            return TextChunk('too-large', type_hint='text/plain')
        result = web_preview.prepare(bytes(await input.read_all_async()), parameters['archive'], parameters['charset'],
                                     parameters['limit'], parameters['names'])
        if result['error'] is not None:
            return TextChunk(result['error'], type_hint='text/plain')
        return DetachedBinaryChunk(result['data'], type_hint='text/html', extension='html')


def effectors(normalize, stub_tokens):
    mime = web_preview.MHTML
    return (
        Analyzer(name=f'analyzer_{normalize(mime)}_is_content', session=IsArchive, async_session=IsArchiveAsync,
                 universality=UNIVERSAL_BINARY, output_schema=RECOGNIZED, cost=1, max_duration=1.0),
        Analyzer(name=f'get_{normalize(mime)}_tokens', session=TokensSession, input_types=(mime,),
                 parameters=(Field('stub_tokens', 'int', default=int(stub_tokens)),),
                 output_schema=Schema((Field('value', 'int'),)), cost=1, max_duration=1.0),
        Analyzer(name=REFERENCES, session=References, universality=UNIVERSAL_BINARY, execution=EXECUTION_POOL_ONLY,
                 parameters=(Field('charset', 'str'), Field('limit', 'int')),
                 output_schema=Schema((Field('error', 'str'), Field('names', 'list'))), max_duration=20.0),
        Converter(name=PREPARE, session=Prepare, universality=UNIVERSAL_BINARY, execution=EXECUTION_POOL_ONLY,
                  output_types=('text/html', 'text/plain'), lossy=True,
                  parameters=(Field('archive', 'bool'), Field('charset', 'str'), Field('limit', 'int'),
                              Field('names', 'list', default=[])),
                  max_duration=20.0),
    )
