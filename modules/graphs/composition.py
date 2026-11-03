# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сообщения состояния тулов модуля в их собственных лентах (канон: состояние тула — в его ленте; реестр 120,
`tool_state` — bool; письмо сессии канона 03.11). Метка `tool_state = True` — «это моё сообщение состояния», само
состояние — текст сообщения, строками, не похожими на вызов тула:

- `graphs: handled <id письма>` — письмо разобрано (узел, корень графа; `task` — задача графа отправлена);
- `graphs: graph` и строки `<имя> = <id>` — состав графа (корень `graph_io`).

Восстановление читает только эти сообщения."""
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_SEMILOCAL
from modules.graphs import common, state

TOOL_STATE_KEY = 'tool_state'
HANDLED = 'graphs: handled '
GRAPH = 'graphs: graph'
SEPARATOR = ' = '


def _is_state(message):
    return any(key.name == TOOL_STATE_KEY and key.area == AREA_SEMILOCAL and key.owner == common.MODULE
               and value is True for key, value in message.meta)


def _text(message):
    return ''.join(chunk.text for chunk in message.chunks if hasattr(chunk, 'text'))


def state_texts(activity_id):
    """Тексты сообщений состояния ленты по порядку."""
    return [_text(message) for message in state.CTX.kernel_get_feed_snapshot_non_atomic(activity_id).messages
            if _is_state(message)]


def write(activity_id, text):
    message = Message((TextChunk(text),), author=activity_id)
    message.meta.set(AREA_SEMILOCAL, TOOL_STATE_KEY, True)
    return state.CTX.kernel_add_message_atomic(activity_id, message)


def handled(activity_id):
    """Разобранные письма → множество значений id (и `task`)."""
    return {text[len(HANDLED):].strip() for text in state_texts(activity_id) if text.startswith(HANDLED)}


def mark_handled(activity_id, letter_value):
    write(activity_id, HANDLED + letter_value)


def write_graph(activity_id, created):
    write(activity_id, '\n'.join([GRAPH] + [f'{name}{SEPARATOR}{value.value}' for name, value in created.items()]))


def read_graph(activity_id):
    """Состав графа (имя → id) из ленты корня или `None`."""
    for text in state_texts(activity_id):
        lines = text.split('\n')
        if lines and lines[0] == GRAPH:
            out = {}
            for line in lines[1:]:
                name, _sep, raw = line.rpartition(SEPARATOR)
                identifier, _refusal = common.parse_id(raw)
                if name and identifier is not None:
                    out[name] = identifier
            return out
    return None
