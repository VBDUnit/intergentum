# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Правка сообщения из окна (решение владельца 12.11): новые чанки сообщения — по списку частей от редактора ленты.

Окно печатает в ленте своей GUI-активности вызов `edit_message(_interroom)` с аргументом `chunks` — все чанки
сообщения по порядку (`text` не передаётся: тул ставит его первым, и порядок «текст — файл — текст» потерялся бы).
Чанки лежат в сообщении вызова: распознаватель находит их по видимому имени восходящим поиском от ленты вызывающего
(как вложения `send_message`).

Части от окна:
- `{kind: 'text', text, from}` — текст; `from` — номер исходного чанка сообщения, чью мету и подсказку типа текст
  наследует (размышление остаётся размышлением: копия чанка ядра переносит мету с владельцами, окно чужую мету не
  пишет); нет `from` — новый текстовый чанк;
- `{kind: 'chunk', index, id}` — исходный чанк без изменений (вложение, блок вызова тула), копией (тот же блок байт);
- `{kind: 'upload', upload}` — новое вложение, загрузка окна.

Сверка «сообщение то же, что видел человек»: число чанков и id чанков, на которые ссылаются части, — как у
сообщения сейчас; иначе отказ «сообщение изменилось» (номера указывали бы не на те чанки). Между сборкой и CAS тула
сообщение ещё может смениться — такую правку тул применит поверх: аргумента «ожидаемое поколение» у тула нет.

Исполнено ли — по состоянию, не по тексту ответа: тул отказ возвращает текстом-итогом (защищённая мета, поколение
не совпало), окно смотрит, сменилось ли поколение сообщения (у удаления — ушло ли оно).

# CANON-QUESTION (решение владельца 12.11 — «проблема известна, пока не трогаем»): распознаватель сканирует на вызовы
# ВСЕ текстовые чанки сообщения окна, включая чанки аргумента. Правка сообщения с вызовом тула (блок вызова едет
# частью `chunk`) или с пересказом вызова в тексте даст в сообщении окна второй вызов; исполнится он, если у окна
# есть право на этот тул. Решение — пометка «данные аргумента, не вызов» на чанке у распознавателя."""
from kernel.activities.errors import ActivityNotFoundError, MessageNotFoundError
from kernel.entities.chunks import TextChunk
from kernel.entities.identifiers import (ChunkId, Identifier, IdentifierError, MessageId, check_custom_tail, custom_tail,
                                         new_identifier_with_custom_tail)

from modules.gui.server.commands import Refused

TEXT, CHUNK, UPLOAD = 'text', 'chunk', 'upload'


def message_id(value):
    try:
        return Identifier.parse(str(value), expected=(MessageId,))
    except IdentifierError:
        raise Refused('message_gone') from None


def parts_of(args):
    """Части правки → кортеж словарей проверенной формы; загрузки — их id (проверка «своя» — у вызывающего)."""
    out = []
    for part in args.get('chunks') or ():
        if not isinstance(part, dict):
            raise Refused('bad_command')
        kind = part.get('kind')
        if kind == TEXT:
            source = part.get('from')
            if source is not None and (not isinstance(source, int) or isinstance(source, bool)):
                raise Refused('bad_command')
            text = str(part.get('text', ''))
            if text:
                out.append({'kind': TEXT, 'text': text, 'from': source})
        elif kind == CHUNK:
            index = part.get('index')
            if not isinstance(index, int) or isinstance(index, bool):
                raise Refused('bad_command')
            chunk_id = part.get('id')
            out.append({'kind': CHUNK, 'index': index, 'id': str(chunk_id) if chunk_id else None})
        elif kind == UPLOAD:
            out.append({'kind': UPLOAD, 'upload': part.get('upload')})
        else:
            raise Refused('bad_command')
    return tuple(out)


def message_of(ctx, activity_id, mid):
    try:
        return ctx.kernel_get_message_atomic(activity_id, mid)
    except (MessageNotFoundError, ActivityNotFoundError):
        raise Refused('message_gone') from None


def build(ctx, activity_id, mid, count, parts, uploaded):
    """Части → (чанки нового содержимого, поколение сообщения до правки). `uploaded` — id загрузки → чанк."""
    message = message_of(ctx, activity_id, mid)
    generation = message.generation_atomic()
    originals = message.chunks_non_atomic()
    if count is not None and count != len(originals):
        raise Refused('message_changed')

    def original(index, chunk_id=None):
        if index < 0 or index >= len(originals):
            raise Refused('message_changed')
        chunk = originals[index]
        if chunk_id is not None and chunk.identifier_generated and chunk.id.value != chunk_id:
            raise Refused('message_changed')
        return chunk

    chunks = []
    for part in parts:
        if part['kind'] == TEXT:
            source = part['from']
            base = original(source) if source is not None else None
            if isinstance(base, TextChunk):
                chunks.append(ctx.kernel_copy_chunk_atomic(base, content=part['text']))
            else:
                chunks.append(TextChunk(part['text']))
        elif part['kind'] == CHUNK:
            chunks.append(ctx.kernel_copy_chunk_atomic(original(part['index'], part['id'])))
        else:
            chunks.append(uploaded[part['upload']])
    return distinct(ctx, chunks), generation


def distinct(ctx, chunks):
    """Видимые имена чанков вызова — разные: распознаватель находит чанк аргумента по имени, а копия чанка ядра
    несёт имя исходного (решение архитектора 21.10). Одно имя второй раз (вложение повторено в редакторе, текст
    из одного исходного чанка разрезан, загрузка с именем вложения) — копия с хвостом «имя-N» (хвост негоден — без
    хвоста)."""
    out, seen = [], set()
    for chunk in chunks:
        if chunk.visible_name in seen:
            stem = custom_tail(chunk.id)
            stem = stem if stem is not None else chunk.id.value
            n = 2
            while f'{stem}-{n}.{chunk.extension}' in seen:
                n += 1
            try:
                check_custom_tail(f'{stem}-{n}')
                identifier = new_identifier_with_custom_tail(ChunkId, f'{stem}-{n}')
            except ValueError:
                identifier = ChunkId.generate()
            chunk = ctx.kernel_copy_chunk_atomic(chunk, identifier=identifier)
        seen.add(chunk.visible_name)
        out.append(chunk)
    return tuple(out)


def changed(ctx, activity_id, mid, generation):
    """Сообщение после тула: ушло или его поколение сменилось — правка (удаление) состоялась."""
    try:
        return ctx.kernel_get_message_atomic(activity_id, mid).generation_atomic() != generation
    except (MessageNotFoundError, ActivityNotFoundError):
        return True
