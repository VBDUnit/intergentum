# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Виды структур захода 1.11а: мета, чанки (тело внутри / по ссылке на запись тела / в файле), запись тела,
сообщение (`design_structural_serialization.md` §3.5). Метки — числа канона арх 078 §3.3–§3.5 плюс `0x0043`
(тело в файле) и `0x0044` (запись тела); первое поле каждой записи — версия раскладки вида.

Функции видов не держат состояния: всё, что зависит от передачи (режимы, дедупликация, удержание, ядро или
его отсутствие), спрашивается у контекста. Укладчик бинарного чанка существует в двух вариантах: синхронный
(тело в памяти или ссылкой) и асинхронный (тело из файла байтами).
"""
import collections

from kernel.entities.chunks import BinaryChunk, Chunk, DetachedBinaryChunk, TextChunk
from kernel.entities.identifiers import KINDS, ChunkId, IdentifierError, MessageId
from kernel.entities.message import Message, ServiceAuthor
from kernel.entities.meta import AREAS, Meta, MetaError
from kernel.serialization.record import Record
from kernel.serialization.structural.modes import META_ALL
from kernel.serialization.structural.registry import (DanglingBodyError, PackNeedsAsyncError, StructureError,
                                                      StructureKind, kernel_register_structure_kind_non_atomic)
from kernel.serialization.structural.values import (LABEL_OBJECT_LINK, LABEL_SHARED_OBJECT, refuse_service_pack,
                                                    refuse_service_unpack)

LABEL_META = 0x0030
LABEL_BINARY_CHUNK_BODY_REF = 0x0040
LABEL_TEXT_CHUNK = 0x0041
LABEL_BINARY_CHUNK_INLINE = 0x0042
LABEL_BINARY_CHUNK_FILE = 0x0043
LABEL_BODY = 0x0044
LABEL_MESSAGE = 0x0100

#: Вид файла в ссылке: собственный файл системы / чужой файл.
FILE_OWN = 'own'
FILE_FOREIGN = 'foreign'
FILE_KINDS = (FILE_OWN, FILE_FOREIGN)

#: Тело байтами: после базового слоя — `bytes`; внутри процесса (без базового слоя) — представление памяти чанка.
BYTES_LIKE = (bytes, memoryview)
#: Форма тела в записи тела.
BODY_PAYLOAD_BYTES = 'bytes'
BODY_PAYLOAD_FILE = 'file'

#: Ссылка на файл тела: вид файла, путь, хранимый отпечаток (размер и время изменения в наносекундах), таблица
#: crc32 кусков или `None`, размер куска таблицы или `None`.
FileReference = collections.namedtuple('FileReference', 'kind path size mtime_ns hashes hash_chunk_size')

AUTHOR_NONE = 'none'
AUTHOR_ACTIVITY = 'activity'
AUTHOR_SERVICE = 'service'

VERSION = 1


def _fields(record, count, what):
    fields = record.fields
    if len(fields) != count:
        raise StructureError(f'запись {what}: ожидается {count} полей, получено {len(fields)}')
    return fields


def _check_str(value, what, allow_none=False):
    if value is None and allow_none:
        return None
    if not isinstance(value, str):
        raise StructureError(f'{what}: ожидается строка, получено {type(value).__name__}')
    return value


def _identifier(kind, text):
    if text is None:
        return None
    try:
        return kind(_check_str(text, 'идентификатор'))
    except IdentifierError as error:
        raise StructureError(f'идентификатор в записи негоден: {error}') from None


def _id_text(entity, context):
    """Идентификатор в записи. Ленивый идентификатор, которого ещё нет, сторона без ядра не рождает (случайность —
    только актом ядра): запись едет без него, получатель родит свой (найдено пулом воркеров, заход 1.11г)."""
    if not context.modes.keep_ids:
        return None
    if context.kernel is None and not getattr(entity, 'identifier_generated', True):
        return None
    return str(entity.id)


# --- мета (0x0030) -----------------------------------------------------------------------------------------------

def pack_meta(meta, context):
    if not isinstance(meta, Meta):
        raise TypeError(f'мета — Meta, получено {type(meta).__name__}')
    pairs = meta.all_pairs_raw() if context.modes.meta_areas == META_ALL else meta.pairs()
    entries = tuple((key.area, key.name, key.owner, value) for key, value in pairs)
    return Record(LABEL_META, (VERSION, entries))


def unpack_meta(record, context):
    _version, entries = _fields(record, 2, 'меты')
    if not isinstance(entries, tuple):
        raise StructureError('запись меты: записи ключей — кортеж')
    checked = []
    for entry in entries:
        if not isinstance(entry, tuple) or len(entry) != 4:
            raise StructureError('запись меты: каждая запись ключа — (область, имя, владелец, значение)')
        area, name, owner, value = entry
        if area not in AREAS:
            raise StructureError(f'запись меты: область {area!r} не существует')
        checked.append((area, _check_str(name, 'имя ключа меты'), _check_str(owner, 'владелец ключа меты', True), value))
    meta = context.new_meta()
    try:
        meta.restore_pairs_raw(checked)
    except MetaError as error:
        raise StructureError(f'запись меты негодна: {error}') from error
    return meta


# --- текстовый чанк (0x0041) ------------------------------------------------------------------------------------

def pack_text_chunk(chunk, context):
    if not isinstance(chunk, TextChunk):
        raise TypeError(f'текстовый чанк — TextChunk, получено {type(chunk).__name__}')
    return Record(LABEL_TEXT_CHUNK, (VERSION, _id_text(chunk, context), chunk.type_hint, chunk.extension, chunk.text,
                                     pack_meta(chunk.meta, context)))


def unpack_text_chunk(record, context):
    _version, identifier, hint, extension, text, meta_record = _fields(record, 6, 'текстового чанка')
    chunk = context.make_text_chunk(_check_str(text, 'текст чанка'), _check_str(hint, 'подсказка типа', True),
                                    _check_str(extension, 'расширение'), _identifier(ChunkId, identifier))
    _restore_meta(chunk, meta_record, context)
    return chunk


def _restore_meta(entity, meta_record, context):
    if not isinstance(meta_record, Record) or meta_record.label != LABEL_META:
        raise StructureError('мета сущности — запись меты')
    restored = unpack_meta(meta_record, context)
    entity.meta.restore_pairs_raw((key.area, key.name, key.owner, value) for key, value in restored.all_pairs_raw())


# --- бинарный чанк: тело внутри (0x0042) / по ссылке на запись тела (0x0040) / в файле (0x0043) ----------------

def _is_binary(chunk):
    return isinstance(chunk, (BinaryChunk, DetachedBinaryChunk))


def _file_tuple(reference):
    return (reference.kind, reference.path, reference.size, reference.mtime_ns, reference.hashes,
            reference.hash_chunk_size)


def _reference_from(fields, what):
    kind, path, size, mtime_ns, hashes, hash_chunk = fields
    if kind not in FILE_KINDS:
        raise StructureError(f'{what}: вид файла {kind!r} не существует')
    _check_str(path, f'{what}: путь')
    if type(size) is not int or type(mtime_ns) is not int:
        raise StructureError(f'{what}: отпечаток — размер и время изменения целыми')
    if hashes is not None and (not isinstance(hashes, tuple) or type(hash_chunk) is not int):
        raise StructureError(f'{what}: таблица хешей — кортеж с размером куска')
    return FileReference(kind, path, size, mtime_ns, hashes, hash_chunk)


def _binary_record(chunk, context, plan, data):
    """Запись бинарного чанка по плану тела: при дедупликации тело уходит записью тела, чанк — ссылкой на неё."""
    head = (VERSION, _id_text(chunk, context), chunk.type_hint, chunk.extension, chunk.size)
    meta_record = pack_meta(chunk.meta, context)
    if plan.reference is None:
        payload_kind, payload = BODY_PAYLOAD_BYTES, data
    else:
        payload_kind, payload = BODY_PAYLOAD_FILE, _file_tuple(plan.reference)
    if context.modes.dedup_bodies:
        number = context.body_number(chunk.body_token, payload_kind, payload)
        return Record(LABEL_BINARY_CHUNK_BODY_REF, head + (number, meta_record))
    if plan.reference is None:
        return Record(LABEL_BINARY_CHUNK_INLINE, head + (data, meta_record))
    return Record(LABEL_BINARY_CHUNK_FILE, head + payload + (meta_record,))


def pack_binary_chunk(chunk, context):
    """Синхронно: тело в памяти — байтами, тело в файле — ссылкой; тело из файла байтами — нужен `pack_async`."""
    if not _is_binary(chunk):
        raise TypeError(f'бинарный чанк — BinaryChunk или DetachedBinaryChunk, получено {type(chunk).__name__}')
    plan = context.plan_body(chunk)
    data = None
    if plan.reference is None:
        if context.modes.dedup_bodies and context.body_known(chunk.body_token):
            data = b''                                 # тело уже уехало записью: читать повторно незачем
        else:
            data = chunk.try_read_all_atomic(limit=chunk.size)      # представление памяти тела: без копии
            if data is None:
                raise PackNeedsAsyncError(f'тело чанка {chunk.visible_name} не в памяти: укладка байтами — '
                                          f'асинхронно (pack_chunk_async)')
    return _binary_record(chunk, context, plan, data)


async def pack_binary_chunk_async(chunk, context):
    if not _is_binary(chunk):
        raise TypeError(f'бинарный чанк — BinaryChunk или DetachedBinaryChunk, получено {type(chunk).__name__}')
    plan = context.plan_body(chunk)
    data = None
    if plan.reference is None:
        if context.modes.dedup_bodies and context.body_known(chunk.body_token):
            data = b''
        else:
            data = await chunk.read_all_async(limit=chunk.size)     # как отдал чанк: байты файла или вид памяти
    return _binary_record(chunk, context, plan, data)


def _binary_name(identifier, extension):
    return f'{identifier if identifier is not None else "<без id>"}.{extension}'


def _finish_binary(chunk, meta_record, context):
    _restore_meta(chunk, meta_record, context)
    return chunk


def unpack_binary_inline(record, context):
    _version, identifier, hint, extension, size, data, meta_record = _fields(record, 7, 'бинарного чанка с телом внутри')
    if not isinstance(data, BYTES_LIKE) or len(data) != size:
        raise StructureError(f'чанк {_binary_name(identifier, extension)}: тело {len(data) if isinstance(data, BYTES_LIKE) else "?"} '
                             f'байт не совпадает с размером {size}')
    chunk = context.make_binary_from_bytes(data, _check_str(hint, 'подсказка типа', True), _check_str(extension, 'расширение'),
                                           _identifier(ChunkId, identifier))
    return _finish_binary(chunk, meta_record, context)


def _unpack_binary_file_fields(record):
    fields = _fields(record, 12, 'бинарного чанка с телом в файле')
    _version, identifier, hint, extension, size = fields[:5]
    reference = _reference_from(fields[5:11], f'чанк {_binary_name(identifier, extension)}')
    if reference.size != size:
        raise StructureError(f'чанк {_binary_name(identifier, extension)}: размер файла {reference.size} не совпадает с '
                             f'размером тела {size}')
    return identifier, hint, extension, reference, fields[11]


def unpack_binary_file(record, context):
    identifier, hint, extension, reference, meta_record = _unpack_binary_file_fields(record)
    chunk = context.make_binary_from_file(reference, _check_str(hint, 'подсказка типа', True),
                                          _check_str(extension, 'расширение'), _identifier(ChunkId, identifier),
                                          _binary_name(identifier, extension))
    return _finish_binary(chunk, meta_record, context)


async def unpack_binary_file_async(record, context):
    identifier, hint, extension, reference, meta_record = _unpack_binary_file_fields(record)
    chunk = await context.make_binary_from_file_async(reference, _check_str(hint, 'подсказка типа', True),
                                                      _check_str(extension, 'расширение'), _identifier(ChunkId, identifier),
                                                      _binary_name(identifier, extension))
    return _finish_binary(chunk, meta_record, context)


def _body_ref_parts(record, context):
    _version, identifier, hint, extension, size, number, meta_record = _fields(record, 7, 'бинарного чанка по ссылке на тело')
    name = _binary_name(identifier, extension)
    payload_kind, payload = context.body(number, name)
    if payload_kind == BODY_PAYLOAD_BYTES:
        if not isinstance(payload, BYTES_LIKE) or len(payload) != size:
            raise StructureError(f'чанк {name}: тело записи №{number} не совпадает с размером {size}')
        reference = None
    else:
        reference = _reference_from(payload, f'чанк {name}')
        if reference.size != size:
            raise StructureError(f'чанк {name}: размер файла {reference.size} не совпадает с размером тела {size}')
    return (identifier, _check_str(hint, 'подсказка типа', True), _check_str(extension, 'расширение'), payload, reference,
            meta_record, name)


def unpack_binary_body_ref(record, context):
    identifier, hint, extension, payload, reference, meta_record, name = _body_ref_parts(record, context)
    if reference is None:
        chunk = context.make_binary_from_bytes(payload, hint, extension, _identifier(ChunkId, identifier))
    else:
        chunk = context.make_binary_from_file(reference, hint, extension, _identifier(ChunkId, identifier), name)
    return _finish_binary(chunk, meta_record, context)


async def unpack_binary_body_ref_async(record, context):
    identifier, hint, extension, payload, reference, meta_record, name = _body_ref_parts(record, context)
    if reference is None:
        chunk = context.make_binary_from_bytes(payload, hint, extension, _identifier(ChunkId, identifier))
    else:
        chunk = await context.make_binary_from_file_async(reference, hint, extension, _identifier(ChunkId, identifier), name)
    return _finish_binary(chunk, meta_record, context)


# --- запись тела (0x0044): только кормится контексту восстановления, сама сущностью не становится ---------------

def pack_body(payload, context):
    raise StructureError('запись тела рождает контекст укладки при дедупликации, напрямую она не укладывается')


def unpack_body(record, context):
    _version, number, payload_kind, payload = _fields(record, 4, 'тела')
    if type(number) is not int or payload_kind not in (BODY_PAYLOAD_BYTES, BODY_PAYLOAD_FILE):
        raise StructureError('запись тела: номер — целое, форма — байты или файл')
    if payload_kind == BODY_PAYLOAD_BYTES and not isinstance(payload, BYTES_LIKE):
        raise StructureError(f'запись тела №{number}: байты ожидались, получено {type(payload).__name__}')
    if payload_kind == BODY_PAYLOAD_FILE:
        _reference_from(payload, f'запись тела №{number}')
    return number, payload_kind, payload


# --- сообщение (0x0100) -------------------------------------------------------------------------------------------

def pack_chunk(chunk, context):
    if isinstance(chunk, TextChunk):
        return pack_text_chunk(chunk, context)
    if _is_binary(chunk):
        return pack_binary_chunk(chunk, context)
    raise TypeError(f'чанк — TextChunk, BinaryChunk или DetachedBinaryChunk, получено {type(chunk).__name__}')


async def pack_chunk_async(chunk, context):
    if isinstance(chunk, TextChunk):
        return pack_text_chunk(chunk, context)
    if _is_binary(chunk):
        return await pack_binary_chunk_async(chunk, context)
    raise TypeError(f'чанк — TextChunk, BinaryChunk или DetachedBinaryChunk, получено {type(chunk).__name__}')


def _author_fields(author):
    if author is None:
        return AUTHOR_NONE, None
    if isinstance(author, ServiceAuthor):
        return AUTHOR_SERVICE, author.value
    return AUTHOR_ACTIVITY, author.value


def _author_from(kind, value):
    if kind == AUTHOR_NONE:
        return None
    if kind == AUTHOR_SERVICE:
        try:
            return ServiceAuthor(value)
        except ValueError:
            raise StructureError(f'служебный автор {value!r} не существует') from None
    if kind == AUTHOR_ACTIVITY:
        text = _check_str(value, 'идентификатор автора')
        prefix = text.split('_', 1)[0]
        id_kind = KINDS.get(prefix)
        if id_kind is None:
            raise StructureError(f'автор сообщения: идентификатор {text!r} неизвестного вида')
        return _identifier(id_kind, text)
    raise StructureError(f'вид автора {kind!r} не существует')


def _message_head(message, context):
    if not isinstance(message, Message):
        raise TypeError(f'сообщение — Message, получено {type(message).__name__}')
    author_kind, author_value = _author_fields(message.author)
    return (VERSION, _id_text(message, context), author_kind, author_value, message.time, message.change_counter,
            pack_meta(message.meta, context))


def _message_children(message):
    return message.chunks_non_atomic()


def pack_message(message, context):
    """Чанки — через обход значений контекста: чанк, встреченный и в сообщении, и рядом, едет один раз."""
    head = _message_head(message, context)
    chunks = tuple(context.pack_value_non_atomic(chunk) for chunk in _message_children(message))
    return Record(LABEL_MESSAGE, head + (chunks,))


async def pack_message_async(message, context):
    head = _message_head(message, context)
    chunks = []
    for chunk in _message_children(message):
        chunks.append(await context.pack_value_async(chunk))
    return Record(LABEL_MESSAGE, head + (tuple(chunks),))


def _message_parts(record):
    _version, identifier, author_kind, author_value, time, _generation, meta_record, chunks = _fields(record, 8, 'сообщения')
    if not isinstance(chunks, tuple) or not all(isinstance(item, Record) for item in chunks):
        raise StructureError('запись сообщения: чанки — кортеж записей')
    return identifier, _author_from(author_kind, author_value), time, meta_record, chunks


def unpack_message(record, context):
    identifier, author, time, meta_record, chunk_records = _message_parts(record)
    chunks = [context.unpack_non_atomic(item) for item in chunk_records]
    message = context.make_message(chunks, author, _identifier(MessageId, identifier), time)
    _restore_meta(message, meta_record, context)
    return message


async def unpack_message_async(record, context):
    identifier, author, time, meta_record, chunk_records = _message_parts(record)
    chunks = []
    for item in chunk_records:
        chunks.append(await context.unpack_async(item))
    message = context.make_message(chunks, author, _identifier(MessageId, identifier), time)
    _restore_meta(message, meta_record, context)
    return message


KINDS_OF_THIS_LAYER = (
    StructureKind(LABEL_META, VERSION, pack_meta, unpack_meta, entity_types=(Meta,)),
    StructureKind(LABEL_TEXT_CHUNK, VERSION, pack_text_chunk, unpack_text_chunk, entity_types=(TextChunk,)),
    StructureKind(LABEL_BINARY_CHUNK_INLINE, VERSION, pack_binary_chunk, unpack_binary_inline, pack_binary_chunk_async,
                  entity_types=(BinaryChunk, DetachedBinaryChunk)),
    StructureKind(LABEL_BINARY_CHUNK_FILE, VERSION, pack_binary_chunk, unpack_binary_file, pack_binary_chunk_async,
                  unpack_binary_file_async),
    StructureKind(LABEL_BINARY_CHUNK_BODY_REF, VERSION, pack_binary_chunk, unpack_binary_body_ref, pack_binary_chunk_async,
                  unpack_binary_body_ref_async),
    StructureKind(LABEL_BODY, VERSION, pack_body, unpack_body),
    StructureKind(LABEL_MESSAGE, VERSION, pack_message, unpack_message, pack_message_async, unpack_message_async,
                  entity_types=(Message,), children=_message_children),
    StructureKind(LABEL_SHARED_OBJECT, VERSION, refuse_service_pack, refuse_service_unpack),
    StructureKind(LABEL_OBJECT_LINK, VERSION, refuse_service_pack, refuse_service_unpack),
)

for _kind in KINDS_OF_THIS_LAYER:
    kernel_register_structure_kind_non_atomic(_kind)
del _kind

__all__ = ['LABEL_META', 'LABEL_BINARY_CHUNK_BODY_REF', 'LABEL_TEXT_CHUNK', 'LABEL_BINARY_CHUNK_INLINE',
           'LABEL_BINARY_CHUNK_FILE', 'LABEL_BODY', 'LABEL_MESSAGE', 'LABEL_SHARED_OBJECT', 'LABEL_OBJECT_LINK', 'FILE_OWN', 'FILE_FOREIGN', 'FileReference',
           'BODY_PAYLOAD_BYTES', 'BODY_PAYLOAD_FILE', 'Chunk']
