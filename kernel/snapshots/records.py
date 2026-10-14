# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Записи кадра снимка (арх 078 §3.3–§3.5: структуры 0x0101–0x0106; зона кадра 0x0200–0x021C; ТЗ 1.15 §2.8; записка
`design_snapshots_and_world_lock.md` §6; раскладка до байта — `docs_ru/design/design_snapshot_frame_format.md`).

Кадр — один блок 078: значения верхнего уровня по порядку — заголовок (0x0200), записи тел (`BODY` 0x0044,
структурный слой) в порядке номеров, остальные записи. Каждая запись — `Record` с версией раскладки первым полем.
Здесь — строители (чистые функции над готовыми значениями: ими пользуются и укладчик захвата, и golden без ядра) и
аксессоры полей (по ним читают тесты, инструменты и загрузка 1.15в). Записи структурного слоя (сообщение, чанки,
мета, тело) — его собственные виды, здесь только переэкспорт меток. Таблица `RECORDS` — единственный источник имён и
меток для реестра `docs_ru/dev/registries/SNAPSHOT_RECORDS.md`.

Сущности внутри записей едут записями структурного слоя; при разборе кадра стороной без ядра
(`DetachedUnpackContext.unpack_value_non_atomic`) вложенные сообщения и чанки становятся живыми объектами стороны
без ядра — аксессоры принимают обе формы.
"""
import collections

from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import Meta
from kernel.serialization.record import Record
from kernel.serialization.structural import kinds as _kinds
from kernel.serialization.structural.kinds import (BODY_PAYLOAD_BYTES, BODY_PAYLOAD_DEFERRED, BODY_PAYLOAD_FILE,
                                                   LABEL_BINARY_CHUNK_BODY_REF, LABEL_BINARY_CHUNK_FILE,
                                                   LABEL_BINARY_CHUNK_INLINE, LABEL_BODY, LABEL_MESSAGE, LABEL_META,
                                                   LABEL_TEXT_CHUNK, DeferredPayload)
from kernel.snapshots.model import DEFERRED_COLD, DEFERRED_KNOWN, DEFERRED_POLICY, FRAME_KINDS

#: Версия раскладки записей кадра (первое поле каждой записи) и версия формата кадра (поле заголовка).
VERSION = 1
FORMAT_VERSION = 2

#: Структуры мира (арх 078 §3.5) и записи кадра (зона 0x0200). Имя → метка → состав полей после версии.
LABEL_FEED = 0x0101
LABEL_ACTIVITY = 0x0102
LABEL_LINEAGE_CARD = 0x0103
LABEL_GLOBAL_VAR = 0x0105
LABEL_MODULE_STATE = 0x0106
LABEL_FRAME_HEADER = 0x0200
LABEL_TOOL_STATE = 0x0201
LABEL_NOTIFICATION = 0x0202
LABEL_PROCESS = 0x0203
LABEL_FACT = 0x0204
LABEL_KERNEL_STATE = 0x0205
LABEL_CHILD_FRAME = 0x0206
LABEL_ACTIVITY_CREATED = 0x0210
LABEL_ACTIVITY_REMOVED = 0x0211
LABEL_MESSAGE_ADDED = 0x0212
LABEL_MESSAGE_INSERTED = 0x0213
LABEL_MESSAGE_REMOVED = 0x0214
LABEL_MESSAGE_CHANGED = 0x0215
LABEL_MESSAGE_APPENDED = 0x0216
LABEL_META_SET = 0x0217
LABEL_META_DELETED = 0x0218
LABEL_GLOBAL_SET = 0x0219
LABEL_GLOBAL_DELETED = 0x021A
LABEL_PROCESS_APPEARED = 0x021B
LABEL_PROCESS_DISAPPEARED = 0x021C
LABEL_MESSAGE_TEXT_EXTENDED = 0x021D

#: Таблица записей кадра: (имя, метка, где встречается, поля после версии). Из неё собирается реестр.
RECORDS = (
    ('FEED', LABEL_FEED, 'I', 'поколение ленты, кортеж записей сообщений (0x0100)'),
    ('ACTIVITY', LABEL_ACTIVITY, 'I, внутри ACTIVITY_CREATED',
     'id, вид (agent/tool/room), id эмиттера, id комнаты, имя тула, модуль-владелец, аргументы, признак проверки при '
     'запуске, время создания, родословная (кортеж 0x0103), корневая ли, мета (0x0030), лента (0x0101; None у '
     'локальной комнаты — её лента едет у корневой — и у процессной комнаты, чья лента едет вложенным кадром '
     'сквозного контекста; иначе у процессной комнаты — лента-зеркало: копия ленты в снимке одна), id корневой '
     'комнаты, режим изоляции, состояние оболочки процессной комнаты (ordered/connecting/attached; последние три — у '
     'комнат, иначе None)'),
    ('LINEAGE_CARD', LABEL_LINEAGE_CARD, 'внутри ACTIVITY', 'вид (agent/tool/room), id активности, id комнаты, имя тула'),
    ('GLOBAL_VAR', LABEL_GLOBAL_VAR, 'I', 'имя, значение'),
    ('MODULE_STATE', LABEL_MODULE_STATE, 'I, P', 'имя модуля, вид (i/p), значение 078'),
    ('FRAME_HEADER', LABEL_FRAME_HEADER, 'I, P (первая запись)',
     'версия формата кадра, вид (I/P), номер, номер базы, время, pid, идентичность мира, эпоха мира, хеш ядра, среда, '
     'хеши модулей (кортеж пар), id контекста, выборка (None | кортеж id комнат), политика тел, режим процессов, флаги '
     'когерентности (None; 1.15д), хеш паспорта машины, id главной комнаты мира на момент кадра (None — главной нет '
     'или она вне выборки; формат 2)'),
    ('TOOL_STATE', LABEL_TOOL_STATE, 'I, P', 'id активности, вид (i/p), значение, модуль-владелец'),
    ('NOTIFICATION', LABEL_NOTIFICATION, 'I, P',
     'время, уровень, код, источник, нагрузка (значение 078 либо текст), контекст действия (кортеж текстов кадров)'),
    ('PROCESS', LABEL_PROCESS, 'I', 'режим перечня, pid, имя, жетон старта, родитель, путь'),
    ('FACT', LABEL_FACT, 'I, P', 'имя факта, время сбора, значение'),
    ('KERNEL_STATE', LABEL_KERNEL_STATE, 'I', 'счётчики таймаутов тулов ((id активности, тактов), …)'),
    ('CHILD_FRAME', LABEL_CHILD_FRAME, 'I, P', 'id комнаты у родителя (оболочка процессной комнаты), вид кадра ребёнка (I/P), номер, база, '
     'байты кадра ребёнка целиком (его заголовок несёт идентичность его мира)'),
    ('ACTIVITY_CREATED', LABEL_ACTIVITY_CREATED, 'P', 'запись ACTIVITY (лента и мета — на момент выдачи)'),
    ('ACTIVITY_REMOVED', LABEL_ACTIVITY_REMOVED, 'P', 'id, вид, id комнаты'),
    ('MESSAGE_ADDED', LABEL_MESSAGE_ADDED, 'P', 'id активности, запись сообщения (0x0100)'),
    ('MESSAGE_INSERTED', LABEL_MESSAGE_INSERTED, 'P', 'id активности, позиция, запись сообщения'),
    ('MESSAGE_REMOVED', LABEL_MESSAGE_REMOVED, 'P', 'id активности, id сообщения'),
    ('MESSAGE_CHANGED', LABEL_MESSAGE_CHANGED, 'P', 'id активности, запись сообщения (конечный вид)'),
    ('MESSAGE_APPENDED', LABEL_MESSAGE_APPENDED, 'P', 'id активности, id сообщения, кортеж записей добавленных чанков'),
    ('MESSAGE_TEXT_EXTENDED', LABEL_MESSAGE_TEXT_EXTENDED, 'P',
     'id активности, id сообщения, позиция чанка, id нового чанка (None — ленивый), добавка (текст), дельта меты '
     '(зарезервировано, None), кортеж записей чанков, добавленных после позиции (1.15г: стрим со склейкой — только хвост)'),
    ('META_SET', LABEL_META_SET, 'P', 'вид носителя (activity/message/chunk/module), id носителя, область, имя, владелец, значение'),
    ('META_DELETED', LABEL_META_DELETED, 'P', 'вид носителя, id носителя, область, имя, владелец'),
    ('GLOBAL_SET', LABEL_GLOBAL_SET, 'P', 'имя, значение'),
    ('GLOBAL_DELETED', LABEL_GLOBAL_DELETED, 'P', 'имя'),
    ('PROCESS_APPEARED', LABEL_PROCESS_APPEARED, 'P', 'режим перечня, pid, имя, жетон старта, родитель, путь, время'),
    ('PROCESS_DISAPPEARED', LABEL_PROCESS_DISAPPEARED, 'P', 'режим перечня, pid, имя, жетон старта, родитель, путь, время'),
)
#: Метки кадра, которые вправе стоять в кадре верхним уровнем (проверка подмены записей событием «кадр снят»).
FRAME_LABELS = frozenset(label for _name, label, _where, _fields in RECORDS) | {LABEL_BODY}

#: Заголовок кадра полями.
FrameHeader = collections.namedtuple('FrameHeader', 'kind number base time pid world epoch kernel_hash environment '
                                                    'module_hashes context_id selection bodies_policy processes coherence '
                                                    'machine_passport_hash main_room')
#: Полей заголовка с версией записи (хеш паспорта машины — восемнадцатое, ТЗ 1.15ж, пакет 6.1; главная комната —
#: девятнадцатое, формат 2: записка `design_bootstrap_and_run.md` §2.3).
HEADER_FIELDS = 19


def labels():
    """Имя → метка всех записей кадра (без видов структурного слоя)."""
    return {name: label for name, label, _where, _fields in RECORDS}


# --- заголовок ---------------------------------------------------------------------------------------------------

def header(*, kind, number, base, time, pid, world, epoch, kernel_hash, environment, module_hashes, context_id,
           selection, bodies_policy, processes, coherence=None, machine_passport_hash=None, main_room=None):
    if kind not in FRAME_KINDS:
        raise ValueError(f'вид кадра — одно из {FRAME_KINDS}, получено {kind!r}')
    return Record(LABEL_FRAME_HEADER, (VERSION, FORMAT_VERSION, kind, number, base, time, pid, tuple(world), epoch,
                                       kernel_hash, tuple(environment), tuple(module_hashes), context_id,
                                       None if selection is None else tuple(selection), bodies_policy, processes,
                                       coherence, machine_passport_hash, main_room))


def parse_header(record):
    """Заголовок кадра → `FrameHeader`; не заголовок или не по форме — `ValueError`."""
    if not isinstance(record, Record) or record.label != LABEL_FRAME_HEADER:
        raise ValueError('первая запись кадра — заголовок (0x0200)')
    fields = record.fields
    if len(fields) != HEADER_FIELDS or fields[0] != VERSION:
        raise ValueError(f'заголовок кадра: ожидается {HEADER_FIELDS} полей версии {VERSION}, получено {len(fields)}')
    if fields[1] != FORMAT_VERSION:
        raise ValueError(f'версия формата кадра {fields[1]!r} не поддерживается (знаю {FORMAT_VERSION})')
    if fields[2] not in FRAME_KINDS:
        raise ValueError(f'вид кадра {fields[2]!r} не существует')
    return FrameHeader(*fields[2:])


# --- структуры мира (I) -------------------------------------------------------------------------------------------

def feed(generation, messages):
    return Record(LABEL_FEED, (VERSION, generation, tuple(messages)))


def activity(identifier, kind, emitter, room, tool_name, tool_owner, arguments, launch_checked, created, lineage,
             is_root, meta, feed_record, root_id, isolation, shell_state=None):
    return Record(LABEL_ACTIVITY, (VERSION, identifier, kind, emitter, room, tool_name, tool_owner, tuple(arguments),
                                   bool(launch_checked), created, tuple(lineage), bool(is_root), meta, feed_record,
                                   root_id, isolation, shell_state))


#: Число полей записи активности (с версией): проверка формы у читателей.
ACTIVITY_FIELDS = 17


def lineage_card(kind, activity_id, room_id, tool_name):
    return Record(LABEL_LINEAGE_CARD, (VERSION, kind, activity_id, room_id, tool_name))


def meta_record(entries):
    """Запись меты структурного слоя (0x0030) из пар `(область, имя, владелец, значение)` — та же раскладка, что у
    `pack_meta`: кадр без ядра строится из тех же записей, что и с ядром."""
    return Record(LABEL_META, (_kinds.VERSION, tuple(tuple(entry) for entry in entries)))


def global_var(name, value):
    return Record(LABEL_GLOBAL_VAR, (VERSION, name, value))


def module_state(name, kind, value):
    return Record(LABEL_MODULE_STATE, (VERSION, name, kind, value))


def tool_state(activity_id, owner, kind, value):
    return Record(LABEL_TOOL_STATE, (VERSION, activity_id, kind, value, owner))


def state_of_kernel(timeout_counters):
    """Состояние ядра: счётчики таймаутов `((id активности, тактов), …)` — идентификатор текстом (как во всех
    записях кадра: объекты идентификаторов в 078 не укладываются)."""
    return Record(LABEL_KERNEL_STATE, (VERSION, tuple((_text(activity_id), int(ticks))
                                                      for activity_id, ticks in timeout_counters)))


def _text(identifier):
    return identifier if isinstance(identifier, str) else identifier.value


def notification(time, severity, code, source, payload, context):
    return Record(LABEL_NOTIFICATION, (VERSION, time, severity, code, source, payload, tuple(context)))


def process(mode, pid, name, start, parent, path):
    return Record(LABEL_PROCESS, (VERSION, mode, pid, name, start, parent, path))


def fact(name, time, value):
    return Record(LABEL_FACT, (VERSION, name, time, value))


def child_frame(room, kind, number, base, data):
    """Вложенный кадр дочернего мира: id комнаты у родителя (связь «оболочка ↔ линия ребёнка»), вид, номер и база
    кадра ребёнка, байты кадра целиком (идентичность мира — в его заголовке)."""
    if kind not in FRAME_KINDS:
        raise ValueError(f'вид вложенного кадра — одно из {FRAME_KINDS}, получено {kind!r}')
    return Record(LABEL_CHILD_FRAME, (VERSION, _text(room), kind, number, base, bytes(data)))


def child_frame_room(record):
    _expect(record, LABEL_CHILD_FRAME, 'вложенного кадра')
    return record.fields[1]


def child_frame_bytes(record):
    _expect(record, LABEL_CHILD_FRAME, 'вложенного кадра')
    return record.fields[5]


# --- записи P ----------------------------------------------------------------------------------------------------

def activity_created(activity_record):
    return Record(LABEL_ACTIVITY_CREATED, (VERSION, activity_record))


def activity_removed(activity_id, kind, room_id):
    return Record(LABEL_ACTIVITY_REMOVED, (VERSION, activity_id, kind, room_id))


def message_added(activity_id, message):
    return Record(LABEL_MESSAGE_ADDED, (VERSION, activity_id, message))


def message_inserted(activity_id, position, message):
    return Record(LABEL_MESSAGE_INSERTED, (VERSION, activity_id, position, message))


def message_removed(activity_id, message_id):
    return Record(LABEL_MESSAGE_REMOVED, (VERSION, activity_id, message_id))


def message_changed(activity_id, message):
    return Record(LABEL_MESSAGE_CHANGED, (VERSION, activity_id, message))


def message_appended(activity_id, message_id, chunks):
    return Record(LABEL_MESSAGE_APPENDED, (VERSION, activity_id, message_id, tuple(chunks)))


def message_text_extended(activity_id, message_id, position, chunk_id, addition, meta_delta, chunks):
    """Сообщение изменилось только в хвосте: текстовый чанк на `position` заменён чанком «прежний текст + `addition`»
    с идентификатором `chunk_id` (мета, подсказка и расширение — прежние; `meta_delta` зарезервирована — `None`),
    после него добавлены `chunks`."""
    return Record(LABEL_MESSAGE_TEXT_EXTENDED, (VERSION, activity_id, message_id, int(position), chunk_id, str(addition),
                                                meta_delta, tuple(chunks)))


def meta_set(carrier_kind, carrier_id, area, name, owner, value):
    return Record(LABEL_META_SET, (VERSION, carrier_kind, carrier_id, area, name, owner, value))


def meta_deleted(carrier_kind, carrier_id, area, name, owner):
    return Record(LABEL_META_DELETED, (VERSION, carrier_kind, carrier_id, area, name, owner))


def global_set(name, value):
    return Record(LABEL_GLOBAL_SET, (VERSION, name, value))


def global_deleted(name):
    return Record(LABEL_GLOBAL_DELETED, (VERSION, name))


def process_appeared(mode, pid, name, start, parent, path, time):
    return Record(LABEL_PROCESS_APPEARED, (VERSION, mode, pid, name, start, parent, path, time))


def process_disappeared(mode, pid, name, start, parent, path, time):
    return Record(LABEL_PROCESS_DISAPPEARED, (VERSION, mode, pid, name, start, parent, path, time))


# --- отложенные тела ----------------------------------------------------------------------------------------------

def deferred_payload(token, size, placement, path, fingerprint, hashes, hash_chunk_size, temperature, reason, head=None):
    return DeferredPayload(str(token), size, placement, path, fingerprint, hashes, hash_chunk_size, temperature, reason,
                           None if head is None else bytes(head))


def defer_body(body_record, *, token, placement, path, fingerprint, hashes, hash_chunk_size, temperature, reason,
               head=None):
    """Запись тела (0x0044) того же номера в форме `deferred` — тело в кадр не вложено, чанк ссылается как обычно."""
    if not isinstance(body_record, Record) or body_record.label != LABEL_BODY:
        raise ValueError('откладывается запись тела (0x0044)')
    number, _token, form, body_payload = body_record.fields[1:]
    if form == BODY_PAYLOAD_BYTES:
        size = len(body_payload)
    elif form == BODY_PAYLOAD_FILE:
        size = body_payload[2]
    else:
        size = body_payload[1]
    payload = deferred_payload(token, size, placement, path, fingerprint, hashes, hash_chunk_size, temperature, reason,
                               head)
    return Record(LABEL_BODY, (_kinds.BODY_VERSION, number, str(token), BODY_PAYLOAD_DEFERRED, tuple(payload)))


# --- аксессоры ------------------------------------------------------------------------------------------------------

def _chunk_record(chunk):
    """Запись чанка стороны без ядра (после разбора кадра): текст — всегда; бинарный с телом в памяти — вложенным
    телом; иное тело (файл, отложено) записью без тела не выражается — обращаться к чанку."""
    meta = meta_record(tuple((key.area, key.name, key.owner, value) for key, value in chunk.meta.all_pairs_raw()))
    identifier = str(chunk.id) if chunk.identifier_generated else None
    if isinstance(chunk, TextChunk):
        return Record(LABEL_TEXT_CHUNK, (_kinds.VERSION, identifier, chunk.type_hint, chunk.extension, chunk.text, meta))
    data = chunk.try_read_all(limit=chunk.size)
    if data is None:
        raise ValueError(f'чанк {chunk.visible_name}: тело не в памяти — записью не выражается, читай чанк')
    return Record(LABEL_BINARY_CHUNK_INLINE, (_kinds.VERSION, identifier, chunk.type_hint, chunk.extension, chunk.size,
                                              bytes(data), meta))


def activity_feed(record):
    _expect(record, LABEL_ACTIVITY, 'активности')
    return record.fields[13]


def activity_shell_state(record):
    """Состояние оболочки процессной комнаты (`SHELL_*`) либо `None` у локальной комнаты и не-комнат."""
    _expect(record, LABEL_ACTIVITY, 'активности')
    return record.fields[16]


def activity_meta(record):
    _expect(record, LABEL_ACTIVITY, 'активности')
    return record.fields[12]


def feed_messages(feed_record):
    _expect(feed_record, LABEL_FEED, 'ленты')
    return feed_record.fields[2]


def message_chunks(message):
    """Чанки сообщения: записи — у записи сообщения; у живого сообщения стороны без ядра — записи, собранные по нему."""
    if isinstance(message, Message):
        return tuple(_chunk_record(chunk) for chunk in message.chunks_non_atomic())
    _expect(message, LABEL_MESSAGE, 'сообщения')
    return message.fields[7]


def message_meta(message):
    if isinstance(message, Message):
        return message.meta
    _expect(message, LABEL_MESSAGE, 'сообщения')
    return message.fields[6]


def meta_pairs(meta):
    """Пары `(область, имя, владелец, значение)` из записи меты либо живой меты."""
    if isinstance(meta, Meta):
        return tuple((key.area, key.name, key.owner, value) for key, value in meta.all_pairs_raw())
    _expect(meta, LABEL_META, 'меты')
    return meta.fields[1]


def message_text(message):
    """Склейка текстов текстовых чанков сообщения (запись или живое)."""
    return ''.join(chunk.fields[4] for chunk in message_chunks(message) if chunk.label == LABEL_TEXT_CHUNK)


def message_of(record):
    """Сообщение из P-записи сообщения (добавлено / вставлено / изменено)."""
    if isinstance(record, Record) and record.label == LABEL_MESSAGE_INSERTED:
        return record.fields[3]
    if isinstance(record, Record) and record.label in (LABEL_MESSAGE_ADDED, LABEL_MESSAGE_CHANGED):
        return record.fields[2]
    raise ValueError('ожидается P-запись сообщения (добавлено / вставлено / изменено)')


def activity_of(record):
    _expect(record, LABEL_ACTIVITY_CREATED, 'создания активности')
    return record.fields[1]


def appended_chunks(record):
    _expect(record, LABEL_MESSAGE_APPENDED, 'добавки чанков')
    return record.fields[3]


def extended_chunks(record):
    """Чанки, добавленные после дописанного (запись «чанк дописан текстом»)."""
    _expect(record, LABEL_MESSAGE_TEXT_EXTENDED, 'дописывания текста')
    return record.fields[7]


def _expect(record, label, what):
    if not isinstance(record, Record) or record.label != label:
        raise ValueError(f'ожидается запись {what} (0x{label:04X}), получено {record!r:.60}')


__all__ = ['VERSION', 'FORMAT_VERSION', 'RECORDS', 'FRAME_LABELS', 'FrameHeader', 'labels', 'header', 'parse_header',
           'feed', 'activity', 'lineage_card', 'meta_record', 'global_var', 'module_state', 'tool_state', 'state_of_kernel',
           'notification', 'process', 'fact', 'child_frame', 'child_frame_room', 'child_frame_bytes', 'activity_shell_state',
           'ACTIVITY_FIELDS', 'activity_created', 'activity_removed', 'message_added',
           'message_inserted', 'message_removed', 'message_changed', 'message_appended', 'message_text_extended', 'meta_set',
           'meta_deleted',
           'global_set', 'global_deleted', 'process_appeared', 'process_disappeared', 'deferred_payload', 'defer_body',
           'activity_feed', 'activity_meta', 'feed_messages', 'message_chunks', 'message_meta', 'meta_pairs',
           'message_text', 'message_of', 'activity_of', 'appended_chunks', 'extended_chunks',
           'LABEL_FEED', 'LABEL_ACTIVITY', 'LABEL_LINEAGE_CARD', 'LABEL_GLOBAL_VAR', 'LABEL_MODULE_STATE',
           'LABEL_FRAME_HEADER', 'LABEL_TOOL_STATE', 'LABEL_NOTIFICATION', 'LABEL_PROCESS', 'LABEL_FACT',
           'LABEL_KERNEL_STATE', 'LABEL_CHILD_FRAME', 'LABEL_ACTIVITY_CREATED', 'LABEL_ACTIVITY_REMOVED',
           'LABEL_MESSAGE_ADDED', 'LABEL_MESSAGE_INSERTED', 'LABEL_MESSAGE_REMOVED', 'LABEL_MESSAGE_CHANGED',
           'LABEL_MESSAGE_APPENDED', 'LABEL_META_SET', 'LABEL_META_DELETED', 'LABEL_GLOBAL_SET', 'LABEL_GLOBAL_DELETED',
           'LABEL_PROCESS_APPEARED', 'LABEL_PROCESS_DISAPPEARED', 'LABEL_MESSAGE_TEXT_EXTENDED', 'LABEL_TEXT_CHUNK', 'LABEL_MESSAGE', 'LABEL_META',
           'LABEL_BODY', 'LABEL_BINARY_CHUNK_INLINE', 'LABEL_BINARY_CHUNK_BODY_REF', 'LABEL_BINARY_CHUNK_FILE',
           'BODY_PAYLOAD_BYTES', 'BODY_PAYLOAD_FILE', 'BODY_PAYLOAD_DEFERRED', 'DEFERRED_POLICY', 'DEFERRED_KNOWN',
           'DEFERRED_COLD', 'DeferredPayload']
