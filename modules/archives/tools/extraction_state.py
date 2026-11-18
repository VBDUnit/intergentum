# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""План и готовые члены извлечения в собственной ленте инструментальной активности."""
from dataclasses import dataclass

from kernel.blocks import BlockError
from kernel.entities.chunks import BinaryChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL, AREA_SEMILOCAL
from kernel.serialization import kernel_deserialize_value_non_atomic, kernel_serialize_value_non_atomic
from kernel.serialization.errors import SerializationError
from modules.archives import state, texts
from modules.archives.tools.common import GROUP, Refusal

VERSION = 1
TOOL_STATE = 'tool_state'


@dataclass
class ExtractionState:
    names: list
    unsafe: list
    completed: list


def _invalid():
    return Refusal(texts.text('checkpoint_invalid'))


def _missing():
    return Refusal(texts.text('checkpoint_body_missing'))


def _message(activity, record, chunks=()):
    data = kernel_serialize_value_non_atomic((VERSION, record))
    body = state.CTX.kernel_create_binary_chunk_from_bytes_atomic(data)
    message = Message((body, *chunks), author=activity.id)
    message.meta.set(AREA_SEMILOCAL, TOOL_STATE, True)
    message.meta.set(AREA_GLOBAL, 'compress.disable', 1)
    message.meta.set(AREA_GLOBAL, 'no_forward', True)
    return message


def write_plan(activity, source, plan):
    message = _message(activity, ('plan', source.id.value, plan.names, plan.unsafe))
    activity.feed.add_message_atomic(message)


def write_member(activity, position, chunk, progress):
    message = _message(activity, ('member', position), (chunk,))
    if progress is None:
        activity.feed.add_message_atomic(message)
    else:
        state.CTX.kernel_add_multi_messages_atomic(((activity.id, message), (activity.id, progress)))


def _is_state(message, author):
    return message.author == author and any(key.name == TOOL_STATE and key.owner == GROUP
                                            and key.area == AREA_SEMILOCAL and value is True
                                            for key, value in message.meta)


async def _record(chunks):
    if not chunks or not isinstance(chunks[0], BinaryChunk):
        raise _invalid()
    body = chunks[0]
    if body.is_corrupted:
        raise _missing()
    try:
        decoded = kernel_deserialize_value_non_atomic(await body.read_async(0, body.size))
    except BlockError as error:
        raise _missing() from error
    except SerializationError as error:
        raise _invalid() from error
    if not isinstance(decoded, tuple) or len(decoded) != 2 or type(decoded[0]) is not int or decoded[0] != VERSION:
        raise _invalid()
    record = decoded[1]
    if not isinstance(record, tuple) or not record:
        raise _invalid()
    return record


def _plan(record, chunks, source):
    if len(record) != 4 or record[0] != 'plan' or record[1] != source.id.value or len(chunks) != 1:
        raise _invalid()
    names, unsafe = record[2:]
    if not isinstance(names, list) or any(not isinstance(name, str) for name in names):
        raise _invalid()
    if not isinstance(unsafe, list) or any(not isinstance(pair, tuple) or len(pair) != 2
                                          or not all(isinstance(item, str) for item in pair) for pair in unsafe):
        raise _invalid()
    return ExtractionState(names, unsafe, [])


async def read_state(activity, source):
    plan = None
    for message in activity.feed.snapshot_non_atomic().messages:
        if not _is_state(message, activity.id):
            continue
        record = await _record(message.chunks)
        if plan is None:
            plan = _plan(record, message.chunks, source)
            continue
        position = len(plan.completed)
        if (len(record) != 2 or record[0] != 'member' or type(record[1]) is not int or record[1] != position
                or position >= len(plan.names) or len(message.chunks) != 2):
            raise _invalid()
        chunk = message.chunks[1]
        if not isinstance(chunk, BinaryChunk):
            raise _invalid()
        if chunk.is_corrupted:
            raise _missing()
        plan.completed.append(chunk)
    return plan
