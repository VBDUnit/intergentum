# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Строители golden-случаев структурного слоя: сущности без ядра с фиксированными идентификаторами и временем.
Таблица `CASES` — имя → строитель, возвращающий кортеж записей блока. Один и тот же случай обязан строиться в
одни и те же байты (детерминизм проверяет contract-тест)."""
import datetime
import decimal
import fractions

from kernel.entities.chunks import TextChunk
from kernel.serialization.structural.detached_chunk import DetachedBinaryChunk
from kernel.entities.identifiers import ChunkId, MessageId
from kernel.entities.message import Message, ServiceAuthor
from kernel.entities.meta import DOOR_DETACHED, AREA_GLOBAL, AREA_LOCAL, AREA_SEMILOCAL, Meta
from kernel.serialization.structural import (BODY_FILE_REF, FILE_FOREIGN, FILE_OWN, RECIPIENT_PROCESS_WITH_KERNEL,
                                             RECIPIENT_PROCESS_WITHOUT_KERNEL, FileBody, FileReference, PackContext,
                                             PackModes)

UTC = datetime.timezone.utc
CHUNK_ID = 'chunk_golden_0509199200_bcd_fixed_case'
CHUNK_ID_2 = 'chunk_golden_0509199200_bcf_second_case'
CHUNK_ID_3 = 'chunk_golden_0509199200_bcg_third_case'
MESSAGE_ID = 'msg_golden_0509199200_bcd_fixed_case'
WHEN = datetime.datetime(2026, 9, 25, 12, 30, 15, 123456, tzinfo=UTC)
BODY = bytes(range(256)) * 4
RICH = {'dec': decimal.Decimal('-1.10'), 'frac': fractions.Fraction(1, 3), 'when': WHEN,
        'span': datetime.timedelta(days=1, microseconds=7), 'tuple': (1, (2, 3)), 'set': {1, 2},
        'nested': {'k': [True, None, 2.5], (1, 'x'): 'v'}, 'big': 3 ** 100}


def _modes(**overrides):
    values = dict(recipient=RECIPIENT_PROCESS_WITH_KERNEL, dedup_bodies=False, file_ref_threshold=0)
    values.update(overrides)
    return PackModes(**values)


def _meta():
    meta = Meta(DOOR_DETACHED)
    meta.restore_pairs_raw(((AREA_GLOBAL, 'g', None, 1), (AREA_SEMILOCAL, 's', 'mod_a', 'from_a'),
                            (AREA_LOCAL, 'l', 'mod_a', 'local_a'), (AREA_LOCAL, 'l', 'mod_b', 'local_b'),
                            (AREA_SEMILOCAL, 'rich', 'mod_b', RICH), (AREA_SEMILOCAL, 'k', 'kernel', 'kernel_owned')))
    return meta


def _with_meta(entity):
    entity.meta.restore_pairs_raw(((AREA_SEMILOCAL, 'mod_a.tag', 'mod_a', 'v'),))
    return entity


def meta_three_areas():
    return (PackContext(_modes()).pack_meta_non_atomic(_meta()),)


def text_chunk():
    chunk = _with_meta(TextChunk('многострочный\nтекст с \v и 日本語', type_hint='text/markdown', extension='md',
                                 identifier=ChunkId(CHUNK_ID)))
    return (PackContext(_modes()).pack_text_chunk_non_atomic(chunk),)


def binary_inline():
    chunk = _with_meta(DetachedBinaryChunk(BODY, type_hint='image/png', extension='png', identifier=ChunkId(CHUNK_ID)))
    return (PackContext(_modes()).pack_chunk_non_atomic(chunk),)


def binary_file_own():
    reference = FileReference(FILE_OWN, '/fmaos/swap/cold-deadbeef.swap', 5000, 1700000000000000000, None, None)
    chunk = _with_meta(DetachedBinaryChunk(FileBody(reference), type_hint='application/octet-stream',
                                           identifier=ChunkId(CHUNK_ID)))
    context = PackContext(_modes(recipient=RECIPIENT_PROCESS_WITHOUT_KERNEL, own_file_body=BODY_FILE_REF))
    return (context.pack_chunk_non_atomic(chunk),)


def binary_file_foreign_hashed():
    reference = FileReference(FILE_FOREIGN, '/data/video.mp4', 3_000_000, 1700000000123456789, (1, 2, 3), 1_048_576)
    chunk = _with_meta(DetachedBinaryChunk(FileBody(reference), type_hint='video/mp4', extension='mp4',
                                           identifier=ChunkId(CHUNK_ID)))
    context = PackContext(_modes(foreign_file_body=BODY_FILE_REF))
    return (context.pack_chunk_non_atomic(chunk),)


def body_dedup():
    chunk = DetachedBinaryChunk(BODY, identifier=ChunkId(CHUNK_ID))
    other = DetachedBinaryChunk(BODY[:100], identifier=ChunkId(CHUNK_ID_2))
    context = PackContext(_modes(dedup_bodies=True))
    first = context.pack_chunk_non_atomic(chunk)
    second = context.pack_chunk_non_atomic(chunk)
    third = context.pack_chunk_non_atomic(other)
    return context.finish_non_atomic().bodies + (first, second, third)


def message():
    chunks = (TextChunk('a', identifier=ChunkId(CHUNK_ID)),
              DetachedBinaryChunk(BODY[:64], type_hint='image/png', extension='png', identifier=ChunkId(CHUNK_ID_2)),
              TextChunk('b', identifier=ChunkId(CHUNK_ID_3)))
    item = Message(chunks, author=ServiceAuthor.STDIN, identifier=MessageId(MESSAGE_ID), time=WHEN)
    item.meta.restore_pairs_raw(((AREA_SEMILOCAL, 'mod_m.kind', 'mod_m', 'note'),))
    return (PackContext(_modes()).pack_message_non_atomic(item),)


CASES = {
    'meta_three_areas': meta_three_areas,
    'text_chunk': text_chunk,
    'binary_inline': binary_inline,
    'binary_file_own': binary_file_own,
    'binary_file_foreign_hashed': binary_file_foreign_hashed,
    'body_dedup': body_dedup,
    'message': message,
}


def build(name):
    return tuple(CASES[name]())
