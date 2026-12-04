# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Утверждение о веб-странице для движка правил (ТЗ починки `fetch` 06.11): `html.is_content` — чанк хранит HTML, по
первым байтам (`sniff.is_html`, то же правило, что у анализатора распознавания). Синхронное: шапка всегда в памяти;
нет её — ошибка проверки с объяснением, не «ложь». Аргумент — чанк или набор чанков (тогда верно для каждого);
текстовый чанк судится по тексту."""
from kernel.entities.chunks import TextChunk
from kernel.rules.kit import fail
from modules.universal_access import sniff


def _chunks(argument):
    if hasattr(argument, 'try_read') or isinstance(argument, TextChunk):
        return (argument,)
    if isinstance(argument, (list, tuple)) and argument and all(hasattr(item, 'try_read') or
                                                                isinstance(item, TextChunk) for item in argument):
        return tuple(argument)
    return None


def _head(chunk):
    limit = sniff.head_bytes(chunk.extension)
    if isinstance(chunk, TextChunk):
        return chunk.text[:limit].encode('utf-8')
    head = chunk.try_read(0, min(chunk.size, limit))
    if head is None:
        raise ValueError(f'{chunk.visible_name}: the head is not in memory')
    return bytes(head)


def is_content(argument, ctx=None):
    chunks = _chunks(argument)
    if chunks is None:
        return fail(ctx, f'аргумент не чанк: {type(argument).__name__}',
                    f'the argument is not a chunk: {type(argument).__name__}')
    for chunk in chunks:
        if not sniff.is_html(_head(chunk), chunk.extension):
            return fail(ctx, f'{chunk.visible_name} — не веб-страница', f'{chunk.visible_name} is not a web page')
    return True


def assertions():
    return [dict(name='html.is_content', body=is_content, schema=(), sync_allowed=True,
                 description='чанк хранит веб-страницу (HTML) — по первым байтам',
                 prose={'ru': lambda params: 'это веб-страница (HTML)',
                        'en': lambda params: 'is a web page (HTML)'})]
