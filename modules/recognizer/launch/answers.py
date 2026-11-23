# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сообщения-ответы на попытку вызова (ТЗ 2.3 §2.7, арх модуля §5 п.5): слот и заполненный отказ — свободные
сообщения с метой до вставки (`kernel_insert_message_after_atomic`). n вызовов — n ответов подряд под сообщением-вызовом
в порядке вызовов: каждый следующий ставится под предыдущим ответом."""
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL, AREA_LOCAL, AREA_SEMILOCAL
from modules.recognizer import state
from modules.recognizer.launch.common import (ANSWER_CALL_ID_KEY, ANSWER_KEY, ARGS_KEY, AUTHOR_OVERRIDE_KEY,
                                             CALL_INDEX_KEY, COMPRESS_DISABLE_KEY, FINGERPRINT_KEY, REFUSED_KEY, TOOL_KEY)


def slot(tool_activity_id, tool, index, call_id, args_text, fingerprint):
    """Слот запуска: 0 чанков, автор — созданная активность; `compress.disable` +1 (снимает пересылка)."""
    message = Message((), author=tool_activity_id)
    _common(message, tool, index, call_id)
    set_call_details(message, args_text, fingerprint)
    message.meta.increment(AREA_GLOBAL, COMPRESS_DISABLE_KEY)
    return message


def set_call_details(message, args_text, fingerprint):
    """Короткая подпись для показа и отдельный локальный отпечаток для переспроса."""
    if state.SETTINGS.answer.answer_meta_args:
        message.meta.set(AREA_SEMILOCAL, ARGS_KEY, args_text)
    if fingerprint is not None:
        message.meta.set(AREA_LOCAL, FINGERPRINT_KEY, fingerprint)


def refusal(caller_id, tool, index, call_id, text):
    """Заполненный отказ: текст причины, автор — вызвавшая активность; `compress.disable` не трогается."""
    message = Message((TextChunk(text),), author=caller_id)
    _common(message, tool, index, call_id)
    message.meta.set(AREA_SEMILOCAL, REFUSED_KEY, True)
    return message


def _common(message, tool, index, call_id):
    message.meta.set(AREA_SEMILOCAL, ANSWER_KEY, True)
    message.meta.set(AREA_GLOBAL, AUTHOR_OVERRIDE_KEY, state.SETTINGS.answer.author_override)
    message.meta.set(AREA_SEMILOCAL, TOOL_KEY, tool)
    message.meta.set(AREA_SEMILOCAL, CALL_INDEX_KEY, index)
    if call_id is not None:
        message.meta.set(AREA_SEMILOCAL, ANSWER_CALL_ID_KEY, call_id)
