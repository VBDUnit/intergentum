# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Распознавание архива и цена в контексте (арх §9, §6) — в процессе системы, синхронно, по шапке.

Распознавание отвечает парой «подсказка, расширения» (арх 043 §7а) или отказом `{'value': None}`; сигнатуры — у
либы (`archivelib.sniff`). Цена в контексте — цена плашки (`[tokens].stub_tokens`): архив уходит модели плашкой с
именем файла, содержимое агент смотрит тулами (арх §6). Правил инференса модулю не нужно: ни один его эффектор не
маршрутизируется, и стоковый финал инференса сам кладёт плашку (решение владельца 28.10)."""
from kernel.multimodal import (UNIVERSAL_BINARY, Analyzer, AsyncSingleShotSession, Field, Schema, SingleShotSession,
                               SyncAttemptRefusedError)
from modules.archives import formats
from modules.archives.effectors.common import HEAD_DURATION

RECOGNIZED = Schema((Field('value', 'any'), Field('extensions', 'list', default=[])))
INT = Schema((Field('value', 'int'),))


def answer(fmt):
    if fmt is None:
        return {'value': None, 'extensions': []}
    return {'value': fmt.hint, 'extensions': list(fmt.extensions)}


def _sync(chunk):
    head = formats.head_of(chunk)
    if head is None:
        raise SyncAttemptRefusedError(f'head of {chunk.diagnostic_name} is not in memory')
    return formats.recognize(head)


def _only(fmt, name):
    return fmt if fmt is not None and fmt.name == name else None


class IsArchiveSession(SingleShotSession):
    """Любой бинарный чанк: архив ли это — какого формата (по шапке)."""

    def process(self, input, parameters):
        return answer(_sync(input))


class IsArchiveAsyncSession(AsyncSingleShotSession):
    async def process(self, input, parameters):
        return answer(await formats.recognize_chunk(input))


class IsFormatSession(SingleShotSession):
    """Архив ли формата `format` (параметр задан паспортом конкретного анализатора)."""

    def process(self, input, parameters):
        return answer(_only(_sync(input), parameters['format']))


class IsFormatAsyncSession(AsyncSingleShotSession):
    async def process(self, input, parameters):
        return answer(_only(await formats.recognize_chunk(input), parameters['format']))


class TokensSession(SingleShotSession):
    """Цена архива в контексте модели — плашка (содержимое в контекст не разворачивается)."""

    def process(self, input, parameters):
        return {'value': parameters['stub_tokens']}


def effectors(settings, normalize):
    """Паспорта в порядке канона: распознавание → токены. `normalize` — нормализация подсказки ядром."""
    made = [Analyzer(name='analyzer_archive_is_content', session=IsArchiveSession, async_session=IsArchiveAsyncSession,
                     universality=UNIVERSAL_BINARY, output_schema=RECOGNIZED, cost=1, max_duration=HEAD_DURATION)]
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
