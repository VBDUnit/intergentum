# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Фикстура стенда бутстрапа: поддельный инференс под именем `inference` — пишет ответ тем же порядком, что настоящий
(`modules/inference/pipeline/answer.py`): на каждое сообщение от `stdin` в ленте агента ответ рождается ПУСТЫМ
вставкой за этим сообщением с `inference.token_receiving = true`, дописывается двумя кусками и последним изменением
перещёлкивает флаг в `false` (гарантия М-5, реестр 120). Текст ответа — `ответ: <вход заглавными>`."""
from kernel.activities import MESSAGE_ADDED_EVENTS, added_messages
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message, ServiceAuthor
from kernel.entities.meta import AREA_SEMILOCAL
from kernel.events import FORM_SYNC

TOKEN_RECEIVING_KEY = 'inference.token_receiving'
CTX = []


async def _answer(agent_id, anchor_id, text):
    ctx = CTX[0]
    message = Message((), author=agent_id)
    message.meta.set(AREA_SEMILOCAL, TOKEN_RECEIVING_KEY, True)
    message_id = ctx.kernel_insert_message_after_atomic(agent_id, anchor_id, message)
    ctx.kernel_append_chunk_atomic(agent_id, message_id, TextChunk('ответ: '), concatenate=True)
    ctx.kernel_append_chunk_atomic(agent_id, message_id, TextChunk(text.upper()), concatenate=True)
    ctx.kernel_get_message_atomic(agent_id, message_id).meta.set(AREA_SEMILOCAL, TOKEN_RECEIVING_KEY, False)


def _on_added(payload):
    ctx = CTX[0]
    for activity_id, message in added_messages(payload):
        if message.author != ServiceAuthor.STDIN:
            continue
        text = ''.join(chunk.text for chunk in message.chunks_non_atomic() if isinstance(chunk, TextChunk))
        ctx.kernel_spawn_task_non_atomic(_answer, activity_id, message.id, text, name='boot_stream: ответ')
    return None


def init(ctx):
    CTX[:] = [ctx]
    for name in MESSAGE_ADDED_EVENTS:
        ctx.kernel_subscribe_atomic(name, _on_added, FORM_SYNC)
    return None


def unload(ctx):
    CTX.clear()
    return None


def get_i_state(ctx, capture, tool_activities):
    return None


def get_p_state(ctx, capture, tool_activities, prev_i, prev_p_list):
    return None


def restore_state(ctx, i_state, p_state_list, load_params):
    return None


def get_tool_i_state(ctx, capture, tool_activity):
    return None


def get_tool_p_state(ctx, capture, tool_activity, prev_i, prev_p_list):
    return None


def restore_tool_state(ctx, tool_activity, i_state, p_states, load_params):
    return None
