# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Распознавание веб-страницы и её цена в контексте (ТЗ починки `fetch` 06.11; концепт 043 «Конвенция наличия простых
анализаторов») — в процессе системы, синхронно, по шапке.

- `analyzer_text_html_is_content` — HTML ли бинарный чанк (`sniff.is_html`); его опрашивает дверь распознавания ядра
  по маске `analyzer_*_is_content`. Ответ — `{'value': 'text/html', 'extensions': [...]}` или отказ `{'value': None}`.
  Шапки нет в памяти — отказ синхронной попытки, асинхронный комплект дочитает её.
- `get_text_html_tokens` — цена HTML-вложения в контексте: модели оно уходит плашкой с именем файла (стоковый финал
  инференса), содержимое агент читает `open`/`fetch`; цена — `[tokens].stub_tokens`, как у архивов."""
from kernel.multimodal import (UNIVERSAL_BINARY, Analyzer, AsyncSingleShotSession, Field, Schema, SingleShotSession,
                               SyncAttemptRefusedError)
from modules.universal_access import sniff

RECOGNIZED = Schema((Field('value', 'any'), Field('extensions', 'list', default=[])))
INT = Schema((Field('value', 'int'),))
#: Предел времени: чтение короткой шапки.
HEAD_DURATION = 1.0


def _answer(head, extension):
    if sniff.is_html(head, extension):
        return {'value': sniff.HTML, 'extensions': list(sniff.EXTENSIONS)}
    return {'value': None, 'extensions': []}


class IsHtmlSession(SingleShotSession):
    def process(self, input, parameters):
        head = input.try_read(0, min(input.size, sniff.head_bytes(input.extension)))
        if head is None:
            raise SyncAttemptRefusedError(f'head of {input.diagnostic_name} is not in memory')
        return _answer(head, input.extension)


class IsHtmlAsyncSession(AsyncSingleShotSession):
    async def process(self, input, parameters):
        head = await input.read_async(0, min(input.size, sniff.head_bytes(input.extension)))
        return _answer(head, input.extension)


class TokensSession(SingleShotSession):
    """Цена HTML-вложения в контексте модели — плашка (страница в контекст не разворачивается)."""

    def process(self, input, parameters):
        return {'value': parameters['stub_tokens']}


def effectors(normalize, stub_tokens):
    return [Analyzer(name=f'analyzer_{normalize(sniff.HTML)}_is_content', session=IsHtmlSession,
                     async_session=IsHtmlAsyncSession, universality=UNIVERSAL_BINARY, output_schema=RECOGNIZED,
                     cost=1, max_duration=HEAD_DURATION),
            Analyzer(name=f'get_{normalize(sniff.HTML)}_tokens', session=TokensSession, input_types=(sniff.HTML,),
                     parameters=(Field('stub_tokens', 'int', default=int(stub_tokens)),), output_schema=INT, cost=1,
                     max_duration=HEAD_DURATION)]
