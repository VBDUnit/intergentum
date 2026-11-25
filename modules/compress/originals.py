# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сохранение бинарных оригиналов в раскладке успешного сжатия ленты."""
import itertools
import re

from kernel.entities.chunks import BinaryChunk
from kernel.entities.identifiers import ChunkId, Identifier, custom_tail
from kernel.entities.message import ChunkStub, Message
from kernel.entities.meta import AREA_GLOBAL, AREA_SEMILOCAL

MARK = 'compress.old_chunks'
INFO = 'compress.old_chunks.info'
ATTACHMENT = 'compress.original_attachment'
CAPTION = 'compress.attachment_caption'
DRAFT = 'files.draft'
IMPORT = 'import'
NO_FORWARD = 'no_forward'
HIDDEN = 'inference.hidden'
MISSING_EXTENSION = '__missing_extension__'
NUMBERED = re.compile(r' \((?:[2-9]|[1-9][0-9]+)\)(?=\.|$)')


def _globals(pairs):
    return {key.name: value for key, value in pairs if key.area == AREA_GLOBAL}


def source_message(message):
    pairs = message.meta.pairs() if hasattr(message.meta, 'pairs') else message.meta
    for key, value in pairs:
        if key.area == AREA_SEMILOCAL and key.owner == 'compress' and key.name == INFO \
                and isinstance(value, dict) and isinstance(value.get('source'), str):
            return {'source': value['source'], 'author_is_activity': value.get('author_is_activity', True)}
    return {'source': message.id.value, 'author_is_activity': isinstance(message.author, Identifier)}


def attachment_value(chunk, name):
    return next((value for key, value in chunk.meta.pairs() if key.area == AREA_SEMILOCAL
                 and key.owner == 'compress' and key.name == name), None)


def attachment_source(chunk, message, preserve):
    """Источник уже известной производной либо двоичный вход, который будет сохранён при вливании."""
    saved = attachment_value(chunk, ATTACHMENT)
    if saved is not None:
        return saved
    if not isinstance(chunk, BinaryChunk):
        return None
    if not preserve or message is None:
        return {'available': False}
    return {'source': source_message(message)['source'], 'chunk': chunk.id.value, 'name': chunk.visible_name}


def common_attachment(sources):
    """A result with several distinct sources cannot designate one of them as its original."""
    sources = [source for source in sources if source is not None]
    if not sources:
        return None
    first = sources[0]
    return first if all(source == first for source in sources) else {'available': False}


def _placement(chunk, values, origin):
    draft = values.get(DRAFT)
    return (chunk.id, DRAFT in values, draft if isinstance(draft, str) else None,
            origin['source'] if IMPORT in values else None)


def _new_message(source, chunks, values, origin, *, archive=False):
    author = source.author if isinstance(source.author, Identifier) else None
    message = Message(chunks, author=author)
    message.meta.set_many(AREA_GLOBAL, [(NO_FORWARD, True), *values.items()])
    if archive or IMPORT in values:
        message.meta.set(AREA_SEMILOCAL, INFO, origin)
    return message


def _draft_result(source, chunks, values, origin, original_chunks):
    """Один владелец пути черновика. Новые бинарные представления получают отдельное обычное размещение."""
    old_first = next((chunk for chunk in source.chunks if isinstance(chunk, BinaryChunk)), None)
    stays = old_first is not None and any(chunk is old_first for chunk in chunks)
    visible = (chunk for chunk in chunks
               if stays or not isinstance(chunk, BinaryChunk) or id(chunk) not in original_chunks)
    detached = {key: values[key] for key in (IMPORT, HIDDEN) if key in values}
    used_source = False
    for ordinary, run in itertools.groupby(
            visible, key=lambda chunk: isinstance(chunk, BinaryChunk) and id(chunk) not in original_chunks):
        part = tuple(run)
        if not ordinary and not used_source:
            yield source.id, part
            used_source = True
        else:
            yield _new_message(source, part, detached, origin)


def _contents(layout, live):
    """Итоговое размещение чанков. Сохраняемые записи берутся из актуального снимка."""
    for item in layout:
        if isinstance(item, Message):
            pairs = item.meta.pairs()
            info = item.meta.try_get(AREA_SEMILOCAL, INFO)[1] or {'source': item.id.value}
            yield item.chunks_non_atomic(), _globals(pairs), info
        else:
            message_id = item[0] if isinstance(item, tuple) else item
            source = live[message_id]
            chunks = item[1] if isinstance(item, tuple) else source.chunks
            yield chunks, _globals(source.meta), source_message(source)


def _file_name(chunk):
    # Договор файловой проекции лент о файлах без расширения.
    if chunk.extension == MISSING_EXTENSION:
        return custom_tail(chunk.id) or chunk.id.value
    return chunk.visible_name


def _names(live):
    names = set()
    files = set()
    ids = set()
    for source in live.values():
        draft = DRAFT in _globals(source.meta)
        for chunk in source.chunks:
            if not isinstance(chunk, ChunkStub):
                continue
            names.add(chunk.visible_name)
            ids.add(chunk.id)
            if not draft:
                files.add(_file_name(chunk))
    # Каталог temp занимает одно имя. Файл temp проецируется под первым свободным псевдонимом.
    if 'temp' in files:
        suffix = 2
        while f'temp ({suffix})' in files:
            suffix += 1
        files.add(f'temp ({suffix})')
    return names | files, ids


def _reserve_names(ctx, layout, live, original_objects, archived):
    """Ядро правит сохраняемые сообщения до вставки архива. Производные заранее уступают имена оригиналам."""
    names, ids = _names(live)
    families = names | {name[:match.start()] + name[match.end():]
                        for name in names for match in NUMBERED.finditer(name)}
    renamed = {}
    archived_ids = {chunk.id for chunk in archived}

    def rename(chunk, current):
        if id(chunk) in original_objects and (chunk.id not in archived_ids or current):
            return chunk
        if chunk.id not in ids and not any(name in families for name in (chunk.visible_name, _file_name(chunk))):
            return chunk
        if id(chunk) not in renamed:
            replacement = ctx.kernel_copy_chunk_atomic(chunk, identifier=ChunkId.generate())
            while replacement.visible_name in names or _file_name(replacement) in names or replacement.id in ids:
                replacement = ctx.kernel_copy_chunk_atomic(chunk, identifier=ChunkId.generate())
            renamed[id(chunk)] = replacement
        return renamed[id(chunk)]

    for item in layout:
        if isinstance(item, tuple):
            message_id, chunks = item
            # На своём месте исходный чанк сохраняет имя при правке содержимого сообщения.
            current = {chunk.id for chunk in live[message_id].chunks}
            yield message_id, tuple(rename(chunk, chunk.id in current and id(chunk) in original_objects)
                                    for chunk in chunks)
        elif isinstance(item, Message):
            chunks = tuple(rename(chunk, False) for chunk in item.chunks_non_atomic())
            if any(left is not right for left, right in zip(chunks, item.chunks_non_atomic())):
                replacement = Message(chunks, author=item.author, identifier=item.id)
                for key, value in item.meta.pairs():
                    replacement.meta.set(key.area, key.name, value)
                yield replacement
            else:
                yield item
        else:
            yield item


def preserve(ctx, frozen, excluded, layout, snapshot):
    """Достраивает итоговую раскладку по разнице между замороженным входом и живыми размещениями."""
    live = {message.id: message for message in snapshot.messages}
    inputs = {message.id: message for message in frozen if message.id not in excluded}
    original_objects = {id(chunk) for message in inputs.values() for chunk in message.chunks}
    planned = []
    for item in layout:
        if isinstance(item, tuple) and DRAFT in _globals(inputs[item[0]].meta):
            source = inputs[item[0]]
            planned.extend(_draft_result(source, item[1], _globals(source.meta), source_message(source),
                                         {id(chunk) for chunk in source.chunks}))
        else:
            planned.append(item)

    outside = (message.id for message in snapshot.messages if message.id not in inputs)
    available = {_placement(chunk, values, origin)
                 for chunks, values, origin in _contents(itertools.chain(outside, planned), live)
                 for chunk in chunks
                 if isinstance(chunk, ChunkStub) or (isinstance(chunk, BinaryChunk) and id(chunk) in original_objects)}

    archives = []
    archived = []
    for source in inputs.values():
        values = _globals(source.meta)
        origin = source_message(source)
        missing = []
        draft = False
        first = True
        for chunk in source.chunks:
            if not isinstance(chunk, BinaryChunk):
                continue
            placement = _placement(chunk, values, origin)
            if placement not in available:
                missing.append(chunk)
                available.add(placement)
                draft = draft or (first and DRAFT in values)
            first = False
        kept = {IMPORT: values[IMPORT]} if IMPORT in values else {}
        kept.update({HIDDEN: True, 'compress.disable': 1})
        archived.extend(missing)
        if draft:
            archives.append(_new_message(source, (missing[0],), {**kept, DRAFT: values[DRAFT]}, origin,
                                         archive=True))
            missing = missing[1:]
        if missing:
            archives.append(_new_message(source, tuple(missing), kept, origin, archive=True))
    if archives:
        batch = archives[0].id.value
        for message in archives:
            info = message.meta.get(AREA_SEMILOCAL, INFO)
            message.meta.set_many(AREA_SEMILOCAL, [(MARK, True), (INFO, {**info, 'batch': batch})])
    return archives + list(_reserve_names(ctx, planned, live, original_objects, archived))
