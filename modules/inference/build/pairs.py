# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Пары «вызов ↔ результат» (арх §7.1 п.4, канон v26.55): нативная пара — когда она полная, иначе текст.

Сообщения-ответы распознаватель ставит подряд сразу под сообщением-вызовом (110 §1), поэтому блок ответов X — это
сообщения с `answer`, идущие сразу за X. Пара полная, когда у каждого чанка `tool_calls` в X есть непустой ответ блока
с тем же `recognizer.call_id`, а у каждого ответа блока такой вызов есть (текстовых вызовов в X нет). Вызов полной
пары уходит структурой (имя и аргументы — разбором эталона парсером ядра), идентификатор — свой при совпадении штампа
с провайдером и моделью запроса, иначе детерминированно переформатированный под диалект."""
import hashlib

from modules.inference.build import view


def answer_block(messages, index):
    """Ответы, идущие сразу за сообщением `index`: `(список (позиция, сообщение, мета), позиция после блока)`."""
    block = []
    position = index + 1
    while position < len(messages):
        values = view.meta(messages[position])
        if values.get(view.ANSWER_KEY) is not True or view.is_slot(messages[position], values):
            break
        block.append((position, messages[position], values))
        position += 1
    return block


def native_calls(message):
    """Чанки `tool_calls` сообщения: `(чанк, call_id, штамп)`."""
    out = []
    for chunk in message.chunks:
        if view.chunk_value(chunk, view.FIELD_KEY) == view.FIELD_TOOL_CALLS:
            out.append((chunk, view.chunk_value(chunk, view.CALL_ID_KEY), view.chunk_value(chunk, view.STAMP_KEY)))
    return out


def complete(calls, block):
    """Полная ли пара: множества идентификаторов вызовов и ответов совпадают, у всех — непустые ответы."""
    if not calls or not block or any(call_id is None for _, call_id, _ in calls):
        return False
    answered = [values.get(view.RECOGNIZER_CALL_ID_KEY) for _, _, values in block]
    return sorted(str(item) for item in answered) == sorted(str(call_id) for _, call_id, _ in calls)


def reformat_id(call_id, quirks):
    """Идентификатор чужого вызова под правила диалекта: префикс + хеш-хвост заданной длины (детерминированно)."""
    if not quirks.call_id_length:
        return call_id
    tail = hashlib.sha1(str(call_id).encode('utf-8')).hexdigest()[:quirks.call_id_length]
    return quirks.call_id_prefix + tail


def structured_call(ctx, chunk, call_id, stamp, own_stamp, quirks):
    """`{'id', 'name', 'arguments'}` из эталонного текста чанка; не разбирается — `None` (тогда пара текстом)."""
    try:
        documents = ctx.kernel_parse_strict_yaml_non_atomic(chunk.text)
    except ValueError:
        return None
    first = documents[0] if documents else None
    if not isinstance(first, dict) or not isinstance(first.get('tool'), str):
        return None
    arguments = {key: value for key, value in first.items() if key != 'tool'}
    return {'id': call_id if stamp == own_stamp else reformat_id(call_id, quirks), 'name': first['tool'],
            'arguments': arguments}
