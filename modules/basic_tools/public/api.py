# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Публичные функции модуля: защищённые ключи монтажа, смысл тула для связей, разбор письма и цель ожидания."""
from kernel.entities.chunks import TextChunk
from kernel.entities.meta import AREA_SEMILOCAL
from modules.basic_tools import state
from modules.basic_tools.common import MODULE
from modules.basic_tools.tools.deliver import LETTER_KEY, SENDER_LINE_FIELD

LINK_MESSAGE = 'message'
LINK_WAIT = 'wait'
TARGET_ARGUMENT = 'target_activity_id'
#: Смысл тулов для связей (арх §8 + В16: `cancel_wait` — это сообщение ожидающему).
SEMANTICS = {
    'send_message': {'kind': LINK_MESSAGE, 'target_argument': TARGET_ARGUMENT},
    'send_message_interroom': {'kind': LINK_MESSAGE, 'target_argument': TARGET_ARGUMENT},
    'cancel_wait': {'kind': LINK_MESSAGE, 'target_argument': TARGET_ARGUMENT},
    'wait_activity': {'kind': LINK_WAIT, 'target_argument': TARGET_ARGUMENT},
    'wait_agent': {'kind': LINK_WAIT, 'target_argument': TARGET_ARGUMENT},
    'wait_tool': {'kind': LINK_WAIT, 'target_argument': TARGET_ARGUMENT},
}


def basic_tools_protected_meta_keys():
    """Кортеж пар `(ключ меты, only_if_empty)` из `[protected].meta_keys`."""
    return tuple(state.PROTECTED)


def get_tool_link_semantics(tool_name):
    """Смысл тула для связей: словарь `{kind, target_argument}` либо `None` (рассылки и прочие тулы — не связь)."""
    semantics = SEMANTICS.get(str(tool_name).casefold()) if isinstance(tool_name, str) else None
    return dict(semantics) if semantics is not None else None


def get_active_wait_target(execution_id):
    """Фактическая цель живого ожидания с таким id исполнения либо None."""
    found, waiting = state.WAITERS.try_get(execution_id)
    if (not found or waiting.loop is None or waiting.death is not None or waiting.cancel is not None
            or waiting.interrupted):
        return None
    return waiting.target_id


def basic_tools_read_letter(message, *, with_chunks=False):
    """Письмо почтового тула (`send_message`, `send_message_interroom`) → `{from, text, variants}` либо `None`: по мете
    `letter`, которую пишет только этот модуль (чужой полулокальный ключ с тем же именем — не письмо; текст, похожий на
    письмо, — тоже). Годится и живое сообщение, и снимок ленты. `text` собирается из всех текстовых частей по порядку.
    `with_chunks=True` добавляет к результату `chunks` в порядке сообщения. Список вариантов и старая строка «от:»
    убираются из первого текста в обеих проекциях."""
    meta = message.meta
    pairs = meta.pairs() if hasattr(meta, 'pairs') else meta          # живое сообщение — `Meta`; снимок — пары
    letter = next((value for key, value in pairs
                   if key.area == AREA_SEMILOCAL and key.name == LETTER_KEY and key.owner == MODULE), None)
    if not isinstance(letter, dict):
        return None
    variants = list(letter.get('variants') or ())
    chunks = message.chunks if not callable(getattr(message, 'chunks', None)) else message.chunks_non_atomic()
    sender_line = letter.get(SENDER_LINE_FIELD, True)  # письма до 03.11
    parts = []
    body = chunks
    for index, chunk in enumerate(chunks):
        if not isinstance(chunk, TextChunk):
            continue
        text = chunk.text
        if not parts and (sender_line or variants):
            lines = text.split('\n')
            if sender_line:
                lines = lines[1:]
            if variants:
                lines = lines[:-(len(variants) + 2)]   # пустая строка, заголовок и список
            text = '\n'.join(lines)
            if with_chunks and text != chunk.text:
                body = chunks[:index] + ((TextChunk(text),) if text else ()) + chunks[index + 1:]
        parts.append(text)
    result = {'from': letter.get('from'), 'text': '\n'.join(part for part in parts if part), 'variants': variants}
    if with_chunks:
        result['chunks'] = body
    return result
