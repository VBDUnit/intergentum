# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Текстовый источник convert_document: проверка входного файла и строгое декодирование."""
import re

from kernel.entities.chunks import TextChunk
from modules.documents import engine, state

# Объём UTF-8, соответствующий праву на текст разметки в 250 000 символов.
MAX_SOURCE_BYTES = 1_000_000
_TEXT_HINTS = ('text/markdown', 'text/html', 'text/plain', 'text/x-markdown')
_TEXT_EXTENSIONS = ('md', 'markdown', 'html', 'htm', 'txt')
_UNSPECIFIED_HINTS = ('', 'application/octet-stream')
_NON_TEXT = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]')


async def read_async(chunk):
    """Прочитать разметку из чанка. Имя и MIME указывают кандидата, проверка идёт по содержимому."""
    if isinstance(chunk, TextChunk):
        return chunk.text
    name = chunk.visible_name
    hint = (chunk.type_hint or '').split(';', 1)[0].strip().casefold()
    named_text = hint in _UNSPECIFIED_HINTS and chunk.extension.casefold() in _TEXT_EXTENSIONS
    if hint not in _TEXT_HINTS and not named_text:
        raise engine.Refusal('source_text_kind', name=name)
    if not 1 <= chunk.size <= MAX_SOURCE_BYTES:
        raise engine.Refusal('source_text_size', name=name, limit=MAX_SOURCE_BYTES)

    detected = await state.CTX.kernel_detect_content_type_or_ambiguity_async(chunk, chunk.extension)
    if detected.ambiguous or (detected.content_type is not None and detected.content_type not in _TEXT_HINTS):
        raise engine.Refusal('source_text_binary', name=name)
    data = bytes(await chunk.read_all_async(limit=MAX_SOURCE_BYTES))
    try:
        codec, _confidence = state.CTX.kernel_detect_text_encoding_non_atomic(data)
        text = data.decode(codec)
    except UnicodeError:
        raise engine.Refusal('source_text_encoding', name=name) from None
    if _NON_TEXT.search(text):
        raise engine.Refusal('source_text_binary', name=name)
    if not text or len(text.encode('utf-8')) > MAX_SOURCE_BYTES:
        raise engine.Refusal('source_text_size', name=name, limit=MAX_SOURCE_BYTES)
    return text
