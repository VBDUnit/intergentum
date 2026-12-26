# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Строители случаев golden-набора транспорта (ТЗ 1.11б §3 п.5): сущности без ядра с фиксированными
идентификаторами и временем (как у golden структурного слоя), протоколы без ядра. Текстовые случаи — байты
кодирования сообщений текстовым протоколом; нативные — блоки 078 единиц (сообщений и объектов).

Эталоны — данные канона: правка строителя меняет байты и требует вердикта архитектора.
"""
from tests._support.chunk_records import recorded_chunk
from kernel.entities.chunks import TextChunk
from kernel.serialization.structural.detached_chunk import DetachedBinaryChunk
from kernel.entities.identifiers import ChunkId, MessageId
from kernel.entities.message import Message, ServiceAuthor
from kernel.entities.meta import AREA_SEMILOCAL
from kernel.serialization.structural import (DetachedUnpackContext, PackModes, RECIPIENT_PROCESS_WITH_KERNEL)
from kernel.transport import NativeTransportProtocol, TextTransportProtocol
from tests.golden.serialization_078.structural.builders import CHUNK_ID, CHUNK_ID_2, CHUNK_ID_3, MESSAGE_ID, WHEN

#: Тело бинарного чанка — 64 байта с полным набором значений в начале, чтобы заглушка и data-URI были показательны.
BODY = bytes(range(64))


def _text(text, identifier=CHUNK_ID):
    return recorded_chunk(TextChunk(text), ChunkId(identifier))


def _binary(body=BODY, hint='image/png', extension='png', identifier=CHUNK_ID_2):
    return recorded_chunk(DetachedBinaryChunk(body, type_hint=hint, extension=extension), ChunkId(identifier))


def _message(chunks, meta=False):
    message = Message(tuple(chunks), author=ServiceAuthor.STDIN, identifier=MessageId(MESSAGE_ID), time=WHEN)
    if meta:
        message.meta.restore_pairs_raw(((AREA_SEMILOCAL, 'mod_m.kind', 'mod_m', 'note'),))
    return message


def _text_protocol(limit=-1):
    return TextTransportProtocol(unpack_context=DetachedUnpackContext(), inline_binary_limit=limit)


def _native_protocol():
    return NativeTransportProtocol(pack_modes=PackModes(recipient=RECIPIENT_PROCESS_WITH_KERNEL),
                                   unpack_context=DetachedUnpackContext())


# --- текстовый протокол: имя → байты ---

def text_single_line():
    return _text_protocol().encode_message(_message([_text('привет, мир')]))[0]


def text_concatenated_chunks():
    return _text_protocol().encode_message(_message([_text('a'), _text('b', CHUNK_ID_2), _text('c', CHUNK_ID_3)]))[0]


def text_multiline_with_live_vt():
    return _text_protocol().encode_message(_message([_text('строка 1\nстрока 2\vжив\v\vдвойной\n')]))[0]


def text_binary_stub():
    return _text_protocol().encode_message(_message([_text('до'), _binary(), _text('после', CHUNK_ID_3)]))[0]


def text_binary_data_uri():
    return _text_protocol(limit=64).encode_message(_message([_binary()]))[0]


def text_empty_message():
    return _text_protocol().encode_message(_message([]))[0]


def text_meta_dropped():
    return _text_protocol().encode_message(_message([_text('с метой')], meta=True))[0]


def text_two_json_messages():
    protocol = _text_protocol()
    first = protocol.encode_message(_message([_text('{"jsonrpc": "2.0", "id": 1}')]))[0]
    second = protocol.encode_message(_message([_text('{"jsonrpc": "2.0", "id": 2}', CHUNK_ID_2)]))[0]
    return bytes(first) + bytes(second)


# --- нативный протокол: имя → блок 078 ---

def native_message_text_binary_meta():
    return _native_protocol().encode_message(_message([_text('a'), _binary(), _text('b', CHUNK_ID_3)], meta=True))[0]


def native_empty_message():
    return _native_protocol().encode_message(_message([]))[0]


def native_object_nested():
    return _native_protocol().encode_object({'n': 1, 'items': [1, 'два', (3, None)], 'flag': True})[0]


def native_object_with_message_inside():
    return _native_protocol().encode_object({'msg': _message([_text('внутри')]), 'chunk': _binary()})[0]


def native_object_shared_chunk():
    chunk = _binary()
    return _native_protocol().encode_object([chunk, chunk])[0]


TEXT_CASES = {
    'single_line': text_single_line,
    'concatenated_chunks': text_concatenated_chunks,
    'multiline_with_live_vt': text_multiline_with_live_vt,
    'binary_stub': text_binary_stub,
    'binary_data_uri': text_binary_data_uri,
    'empty_message': text_empty_message,
    'meta_dropped': text_meta_dropped,
    'two_json_messages': text_two_json_messages,
}

NATIVE_CASES = {
    'message_text_binary_meta': native_message_text_binary_meta,
    'empty_message': native_empty_message,
    'object_nested': native_object_nested,
    'object_with_message_inside': native_object_with_message_inside,
    'object_shared_chunk': native_object_shared_chunk,
}


def build_text(name):
    return bytes(TEXT_CASES[name]())


def build_native(name):
    return bytes(NATIVE_CASES[name]())
