# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Проекция связей для LLM — сообщение «Каналы связи:» в ленте агента-отправителя (арх §7, фаза инструкций).

Истина о структуре — права на тул отправки; текст — вторичная проекция «кому в каких случаях писать». Мет нет:
сообщение узнаётся по устройству — первая строка заголовка (на любом из языков банка), строки «— <id>…». Одна строка на
адресата: повторная связь заменяет описание. Правка — «сравнить и заменить» по чанкам (кто-то мог поправить сообщение
между чтением и записью — тогда заново). Узлам-программам и корню графа проекция не нужна: у них нет LLM."""
from kernel.entities.activity import AgentActivity
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from modules.graphs import state, texts

ATTEMPTS = 8
BULLET = '— '


def _text(message):
    return ''.join(chunk.text for chunk in message.chunks if hasattr(chunk, 'text'))


def _lines(text):
    return text.replace('\r\n', '\n').replace('\r', '\n').split('\n')


def _find(activity_id):
    """Сообщение проекции в ленте → `(сообщение-снимок, строки)` либо `(None, None)`."""
    headers = texts.all_languages('channels_header')
    for message in state.CTX.kernel_get_feed_snapshot_non_atomic(activity_id).messages:
        lines = _lines(_text(message))
        if lines and lines[0].strip() in headers:
            return message, lines
    return None, None


def _is_line_of(line, target_value):
    stripped = line.strip()
    if not stripped.startswith(BULLET):
        return False
    rest = stripped[len(BULLET):]
    return rest.startswith(target_value) and rest[len(target_value):len(target_value) + 1] in (':', ' ')


def is_agent(activity):
    return isinstance(activity, AgentActivity)


def put(sender, target_value, line):
    """Добавить или заменить строку адресата → было ли изменение."""
    for _attempt in range(ATTEMPTS):
        message, lines = _find(sender.id)
        if message is None:
            fresh = Message((TextChunk(texts.text('channels_header') + '\n' + line),))
            state.CTX.kernel_add_message_atomic(sender.id, fresh)
            return True
        kept = [item for item in lines[1:] if not _is_line_of(item, target_value)]
        if line in lines[1:] and len(kept) == len(lines) - 2:
            return False
        new_text = '\n'.join([lines[0]] + kept + [line])
        exchanged, _current = state.CTX.kernel_compare_exchange_message_content_atomic(
            sender.id, message.id, (TextChunk(new_text),), message.chunks)
        if exchanged:
            return True
    raise RuntimeError(f'проекция связей агента {sender.id.value}: сообщение правили все {ATTEMPTS} попыток подряд')


def drop(sender, target_value):
    """Убрать строку адресата; последняя — сообщение целиком → было ли изменение (строки нет — не страшно)."""
    for _attempt in range(ATTEMPTS):
        message, lines = _find(sender.id)
        if message is None:
            return False
        kept = [item for item in lines[1:] if not _is_line_of(item, target_value)]
        if len(kept) == len(lines) - 1:
            return False
        if not [item for item in kept if item.strip()]:
            state.CTX.kernel_remove_message_atomic(sender.id, message.id)
            return True
        exchanged, _current = state.CTX.kernel_compare_exchange_message_content_atomic(
            sender.id, message.id, (TextChunk('\n'.join([lines[0]] + kept)),), message.chunks)
        if exchanged:
            return True
    raise RuntimeError(f'проекция связей агента {sender.id.value}: сообщение правили все {ATTEMPTS} попыток подряд')
