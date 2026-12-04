# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Распознавание MHTML по шапке и подготовка статического представления в пуле."""
from kernel.multimodal import (EXECUTION_POOL_ONLY, UNIVERSAL_BINARY, Analyzer, AsyncSingleShotSession, Field,
                               Schema, SingleShotSession, SyncAttemptRefusedError)
from modules.universal_access.effectors.recognize import RECOGNIZED, TokensSession
from modules.universal_access.lib import web_preview

PREPARE = 'analyzer_web_page_preview'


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


class Prepare(AsyncSingleShotSession):
    async def process(self, input, parameters):
        if input.size > web_preview.MAX_SOURCE:
            return {'error': 'too-large', 'data': b''}
        source = bytes(await input.read_all_async())
        return web_preview.prepare(source, parameters['archive'], parameters['charset'], parameters['limit'])


def effectors(normalize, stub_tokens):
    mime = web_preview.MHTML
    return (
        Analyzer(name=f'analyzer_{normalize(mime)}_is_content', session=IsArchive, async_session=IsArchiveAsync,
                 universality=UNIVERSAL_BINARY, output_schema=RECOGNIZED, cost=1, max_duration=1.0),
        Analyzer(name=f'get_{normalize(mime)}_tokens', session=TokensSession, input_types=(mime,),
                 parameters=(Field('stub_tokens', 'int', default=int(stub_tokens)),),
                 output_schema=Schema((Field('value', 'int'),)), cost=1, max_duration=1.0),
        Analyzer(name=PREPARE, session=Prepare, universality=UNIVERSAL_BINARY, execution=EXECUTION_POOL_ONLY,
                 parameters=(Field('archive', 'bool'), Field('charset', 'str'), Field('limit', 'int')),
                 output_schema=Schema((Field('error', 'any'), Field('data', 'bytes'))), max_duration=20.0),
    )
