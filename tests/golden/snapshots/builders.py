# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Строители golden-кадров (ТЗ 1.15 §2.8): записи кадра с фиксированными значениями без ядра — сущности стороны без
ядра с фиксированными идентификаторами и временем. Таблица `CASES` — имя → строитель, возвращающий кортеж значений
блока (заголовок, тела, записи). Один и тот же случай строится в одни и те же байты."""
from tests._support.chunk_records import recorded_chunk
import datetime

from kernel.entities.chunks import TextChunk
from kernel.serialization.structural.detached_chunk import DetachedBinaryChunk
from kernel.entities.identifiers import ChunkId, MessageId
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL, AREA_SEMILOCAL
from kernel.serialization.format import EMPTY_MAGIC
from kernel.serialization.structural import RECIPIENT_DURABLE_STORAGE, PackContext, PackModes
from kernel.snapshots import FRAME_I, FRAME_P, BODIES_EMBED, BODIES_SKIP, PROCESSES_NONE, PROCESSES_ALL
from kernel.snapshots import records as fr

UTC = datetime.timezone.utc
WHEN = datetime.datetime(2026, 9, 5, 19, 9, 2, 1992, tzinfo=UTC)
LATER = WHEN + datetime.timedelta(seconds=5)
WORLD = ('fmaos-golden', 1992, 905)
EPOCH = '19920905' * 4
KERNEL_HASH = '05091992' * 4
#: Хеш паспорта машины — 32 байта (ТЗ 1.15ж, пакет 6.1).
MACHINE_PASSPORT_HASH = bytes.fromhex('1992' '0905' '09' '05' '19' '92') * 4
ENVIRONMENT = ('Linux', '6.0', 'x86_64', '3.13.0')
CONTEXT_ID = 'capture_0509'
ROOM_ID = 'room_golden_0509199200_bcd_fixed_room'
ROOT_ID = 'agent_golden_0509199200_bcd_fixed_root'
TOOL_ID = 'tool_golden_0509199200_bcd_fixed_tool'
MESSAGE_ID = 'msg_golden_0509199200_bcd_fixed_case'
MESSAGE_ID_2 = 'msg_golden_0509199200_bcf_second_case'
CHUNK_ID = 'chunk_golden_0509199200_bcd_fixed_case'
CHUNK_ID_2 = 'chunk_golden_0509199200_bcf_second_case'
BODY = bytes(range(256)) * 2


def _modes():
    return PackModes(recipient=RECIPIENT_DURABLE_STORAGE, dedup_bodies=True, file_ref_threshold=0)


def _header(kind, number, base, selection=None, bodies=BODIES_EMBED, processes=PROCESSES_NONE, module_hashes=(),
            main_room=None):
    return fr.header(kind=kind, number=number, base=base, time=WHEN, pid=1992, world=WORLD, epoch=EPOCH,
                     kernel_hash=KERNEL_HASH, environment=ENVIRONMENT, module_hashes=module_hashes,
                     context_id=CONTEXT_ID, selection=selection, bodies_policy=bodies, processes=processes,
                     machine_passport_hash=MACHINE_PASSPORT_HASH, main_room=main_room)


def _message(context, identifier, *chunks):
    message = Message(tuple(chunks), author=None, identifier=MessageId(identifier), time=WHEN)
    message.meta.restore_pairs_raw(((AREA_SEMILOCAL, 'mod_a.tag', 'mod_a', 'v'),))
    return context.pack_message_non_atomic(message)


def _meta(pairs=()):
    return fr.meta_record(((AREA_GLOBAL, 'g', None, 1),) + tuple(pairs))


def _root(context, messages):
    feed = fr.feed(3, tuple(messages))
    return fr.activity(ROOT_ID, 'agent', None, ROOM_ID, None, None, (), False, WHEN, (), True, _meta(), feed, None, None)


def _room(context):
    """Комната с корневой: ленты у неё нет (лента комнаты — лента корневой, едет у корневой; записка §8.8 п.4)."""
    return fr.activity(ROOM_ID, 'room', None, None, 'golden_room', 'mod_a', (('x', 'строка'),), False, WHEN, (), False,
                       _meta(), None, ROOT_ID, 'local')


def _tool(context):
    """Инструментальная активность, порождённая корневой: карточка родословной — только внутри записи активности."""
    card = fr.lineage_card('agent', ROOT_ID, ROOM_ID, None)
    return fr.activity(TOOL_ID, 'tool', ROOT_ID, ROOM_ID, 'golden_tool', 'mod_a', (('x', 'строка'),), False, WHEN,
                       (card,), False, _meta(), fr.feed(1, ()), None, None)


def empty_world_i():
    return (_header(FRAME_I, 1, None), fr.state_of_kernel(()))


def world_with_module_i():
    context = PackContext(_modes())
    text = recorded_chunk(TextChunk('привет, мир', type_hint='text/plain'), ChunkId(CHUNK_ID))
    message = _message(context, MESSAGE_ID, text)
    records = (_header(FRAME_I, 1, None, module_hashes=(('mod_a', KERNEL_HASH),)), _room(context),
               _root(context, (message,)), _tool(context),
               fr.global_var('kernel_pause', False),
               fr.module_state('mod_a', 'i', {'count': 5, 'names': ('a', 'b')}),
               fr.tool_state(TOOL_ID, 'mod_a', 'i', {'step': 1}),
               fr.state_of_kernel(((TOOL_ID, 3),)),
               fr.notification(WHEN, 'INFO', 'mod_a.hello', 'mod_a', 'текст', ('module_function:mod_a',)),
               fr.process(PROCESSES_ALL, 1992, 'python', 905, 1, '/usr/bin/python'),
               fr.fact('cpu_count', WHEN, 8))
    bodies = context.finish_non_atomic().bodies
    return records[:1] + bodies + records[1:]


def p_with_every_record():
    context = PackContext(_modes())
    binary = recorded_chunk(DetachedBinaryChunk(BODY, type_hint='image/png', extension='png'), ChunkId(CHUNK_ID_2))
    text = recorded_chunk(TextChunk('добавлено'), ChunkId(CHUNK_ID))
    added = _message(context, MESSAGE_ID, text, binary)
    changed = _message(context, MESSAGE_ID_2, TextChunk('изменено'))
    appended = (context.pack_chunk_non_atomic(TextChunk(' хвост')),)
    records = (_header(FRAME_P, 2, 1, processes=PROCESSES_ALL),
               fr.activity_created(_root(context, ())),
               fr.activity_removed(TOOL_ID, 'tool', ROOM_ID),
               fr.message_added(ROOT_ID, added),
               fr.message_inserted(ROOT_ID, 0, changed),
               fr.message_removed(ROOT_ID, MESSAGE_ID_2),
               fr.message_changed(ROOT_ID, changed),
               fr.message_appended(ROOT_ID, MESSAGE_ID, appended),
               fr.message_text_extended(ROOT_ID, MESSAGE_ID_2, 0, CHUNK_ID, ' дописано', None,
                                        (context.pack_chunk_non_atomic(TextChunk('после', type_hint='text/x-code')),)),
               fr.meta_set('activity', ROOT_ID, AREA_SEMILOCAL, 'flag', 'mod_a', 2),
               fr.meta_deleted('message', MESSAGE_ID, AREA_SEMILOCAL, 'gone', 'mod_a'),
               fr.global_set('snap_a', 3),
               fr.global_deleted('snap_gone'),
               fr.module_state('mod_a', 'p', {'count': 6}),
               fr.tool_state(TOOL_ID, 'mod_a', 'p', {'step': 2}),
               fr.notification(LATER, 'WARNING', 'mod_a.slow', 'mod_a', 'медленно', ()),
               fr.process_appeared(PROCESSES_ALL, 2026, 'child', 906, 1992, None, LATER),
               fr.process_disappeared(PROCESSES_ALL, 2025, 'gone', 904, 1992, None, LATER),
               fr.fact('memory', LATER, (1024, 512)),
               fr.child_frame(ROOM_ID, FRAME_I, 5, None, b'\x19\x92\x09\x05'))
    bodies = context.finish_non_atomic().bodies
    return records[:1] + bodies + records[1:]


def p_with_mirror_changes():
    """Хвост оболочки процессной комнаты (ТЗ 1.15и §1.4): записи о зеркале адресуют оболочку — добавление первым
    уровнем канала, правка (конечный вид) и удаление вторым; вид записей тот же, что у ленты своей активности."""
    context = PackContext(_modes())
    added = _message(context, MESSAGE_ID_2, TextChunk('в зеркале'))
    changed = _message(context, MESSAGE_ID, TextChunk('правка у ребёнка 0x7C8'))
    records = (_header(FRAME_P, 3, 1),
               fr.message_added(ROOM_ID, added),
               fr.message_changed(ROOM_ID, changed),
               fr.message_removed(ROOM_ID, MESSAGE_ID_2))
    bodies = context.finish_non_atomic().bodies
    return records[:1] + bodies + records[1:]


def degenerate_p():
    return ()


def frame_with_body_heads():
    """Отложенное тело с шапкой (`bodies_head`): первые 64 байта тела едут в записи тела, сам байт тела — нет."""
    context = PackContext(_modes())
    known = recorded_chunk(DetachedBinaryChunk(BODY, type_hint='image/png', extension='png'), ChunkId(CHUNK_ID_2))
    message = _message(context, MESSAGE_ID, known)
    bodies = context.finish_non_atomic().bodies
    deferred = fr.defer_body(bodies[0], token='0905', placement='in_memory', path=None, fingerprint=None, hashes=None,
                             hash_chunk_size=None, temperature='hot', reason=fr.DEFERRED_POLICY, head=BODY[:64])
    return (_header(FRAME_I, 1, None, bodies=BODIES_SKIP), deferred, _root(context, (message,)))


def frame_with_deferred_bodies():
    context = PackContext(_modes())
    known = recorded_chunk(DetachedBinaryChunk(BODY, type_hint='image/png', extension='png'), ChunkId(CHUNK_ID_2))
    message = _message(context, MESSAGE_ID, known)
    bodies = context.finish_non_atomic().bodies
    deferred = fr.defer_body(bodies[0], token='1992', placement='own_file', path='/fmaos/swap/cold-1992.swap',
                             fingerprint=(len(BODY), 1700000000000000000), hashes=None, hash_chunk_size=None,
                             temperature='cold', reason=fr.DEFERRED_POLICY)
    return (_header(FRAME_I, 1, None, bodies=BODIES_SKIP), deferred, _root(context, (message,)))


CASES = {
    'empty_world_i': (empty_world_i, FRAME_I),
    'world_with_module_i': (world_with_module_i, FRAME_I),
    'p_with_every_record': (p_with_every_record, FRAME_P),
    'degenerate_p': (degenerate_p, FRAME_P),
    'p_with_mirror_changes': (p_with_mirror_changes, FRAME_P),
    'frame_with_deferred_bodies': (frame_with_deferred_bodies, FRAME_I),
    'frame_with_body_heads': (frame_with_body_heads, FRAME_I),
}


def build(name):
    return tuple(CASES[name][0]())


def kind_of(name):
    return CASES[name][1]


__all__ = ['CASES', 'build', 'kind_of', 'EMPTY_MAGIC']
