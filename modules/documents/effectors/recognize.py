# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Распознавание документа и цена в контексте (арх §9, §6) — в процессе системы, без библиотек.

Распознавание отвечает парой «подсказка, расширения» (арх 043 §7а) или отказом `{'value': None}`. Синхронно — по
шапке (она всегда в памяти): pdf — по сигнатуре; docx, pptx, xlsx — если объявление типов пакета (`[Content_Types].xml`)
целиком в шапке. Шапка не решила (zip) — синхронная попытка отказывает, асинхронное тело читает оглавление zip в хвосте
файла и по нему объявление типов (окнами, без разбора документа).

Цена в контексте — цена плашки (`[tokens].stub_tokens`): документ уходит модели плашкой с именем файла, содержимое
агент получает тулами (арх §6, `.inference_politics`: правило «документ — плашка», и для провайдера, который примет
pdf нативно)."""
from kernel.multimodal import (UNIVERSAL_BINARY, Analyzer, AsyncSingleShotSession, Field, Schema, SingleShotSession,
                               SyncAttemptRefusedError)
from modules.documents import formats
from modules.documents.effectors.common import HEAD_DURATION

RECOGNIZED = Schema((Field('value', 'any'), Field('extensions', 'list', default=[])))
INT = Schema((Field('value', 'int'),))


def answer(fmt):
    if fmt is None or fmt == formats.UNDECIDED:
        return {'value': None, 'extensions': []}
    return {'value': fmt.hint, 'extensions': list(fmt.extensions)}


def _head(chunk):
    head = formats.head_of(chunk)
    if head is None:
        raise SyncAttemptRefusedError(f'head of {chunk.diagnostic_name} is not in memory')
    return head


def _sync(chunk):
    fmt = formats.recognize(_head(chunk))
    if fmt == formats.UNDECIDED:
        raise SyncAttemptRefusedError('the head does not settle the zip: read its directory and [Content_Types].xml')
    return fmt


def _only(fmt, name):
    return fmt if fmt is not None and fmt != formats.UNDECIDED and fmt.name == name else None


class IsDocumentSession(SingleShotSession):
    """Любой бинарный чанк: документ ли это — какого формата (по шапке)."""

    def process(self, input, parameters):
        return answer(_sync(input))


class IsDocumentAsyncSession(AsyncSingleShotSession):
    async def process(self, input, parameters):
        return answer(await formats.recognize_chunk(input))


class IsFormatSession(SingleShotSession):
    """Документ ли формата `format` (параметр задан паспортом конкретного анализатора)."""

    def process(self, input, parameters):
        return answer(_only(_sync(input), parameters['format']))


class IsFormatAsyncSession(AsyncSingleShotSession):
    async def process(self, input, parameters):
        return answer(_only(await formats.recognize_chunk(input), parameters['format']))


class TokensSession(SingleShotSession):
    """Цена документа в контексте модели — плашка (содержимое в контекст не разворачивается)."""

    def process(self, input, parameters):
        return {'value': parameters['stub_tokens']}


def effectors(settings, normalize):
    """Паспорта в порядке канона: распознавание → токены. `normalize` — нормализация подсказки ядром."""
    made = [Analyzer(name='analyzer_document_is_content', session=IsDocumentSession,
                     async_session=IsDocumentAsyncSession, universality=UNIVERSAL_BINARY, output_schema=RECOGNIZED,
                     cost=1, max_duration=HEAD_DURATION)]
    for fmt in formats.ALL:
        made.append(Analyzer(name=f'analyzer_{normalize(fmt.hint)}_is_content', session=IsFormatSession,
                             async_session=IsFormatAsyncSession, universality=UNIVERSAL_BINARY,
                             parameters=(Field('format', 'str', default=fmt.name),), output_schema=RECOGNIZED, cost=1,
                             max_duration=HEAD_DURATION))
    stub = (Field('stub_tokens', 'int', default=settings.tokens.stub_tokens),)
    for fmt in formats.ALL:
        made.append(Analyzer(name=f'get_{normalize(fmt.hint)}_tokens', session=TokensSession, input_types=(fmt.hint,),
                             parameters=stub, output_schema=INT, cost=1, max_duration=HEAD_DURATION))
    return made
