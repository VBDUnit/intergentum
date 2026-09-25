# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модель менеджера активностей: нагрузки событий лент (арх 040 §4), режимы меты при замене содержимого
(арх 040 §3.1), отчёт слияния меты, канонический текст вызова тула (арх 044 §5а), первое сообщение
инструментальной активности (арх 020 §1)."""
import dataclasses

from kernel.events.model import EventPayload

#: Режимы меты при замене содержимого сообщения (арх 040 §3.1); callable-режима нет намеренно.
REPLACE_ALL = 'replace_all'
MERGE_OVERWRITE = 'merge_overwrite'
MERGE_KEEP = 'merge_keep'
MERGE_STRICT = 'merge_strict'
PUBLIC_REPLACE_REST_MERGE = 'public_replace_rest_merge'
MERGE_SILENT = 'merge_silent'
KEEP_META = 'keep_meta'
META_MODES = (REPLACE_ALL, MERGE_OVERWRITE, MERGE_KEEP, MERGE_STRICT, PUBLIC_REPLACE_REST_MERGE, MERGE_SILENT, KEEP_META)


@dataclasses.dataclass(frozen=True, slots=True)
class MetaMergeReport:
    """Итог слияния меты при замене содержимого: что заменено / не заменено / чужих ключей не видно."""

    replaced: tuple = ()
    kept: tuple = ()
    invisible: int = 0


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class MessagePayload(EventPayload):
    """Нагрузка событий добавления/вставки/удаления сообщения: живой объект, позиция (у добавления)."""

    activity_id: object = None
    message_id: object = None
    message: object = None
    position: int | None = None


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class MessagesPayload(EventPayload):
    """Нагрузка пачечных операций: кортеж `(activity_id, message)` — один повод на пачку."""

    items: tuple = ()
    activity_id: object = None
    message_ids: tuple = ()


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class MessageChangePayload(EventPayload):
    """Нагрузка «перед/после изменением сообщения»: флаги `data_changed`/`meta_changed`, описание изменения."""

    activity_id: object = None
    message_id: object = None
    message: object = None
    data_changed: bool = False
    meta_changed: bool = False
    change: str = ''


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class ActivityPayload(EventPayload):
    """Нагрузка «перед/после созданием активности»: параметры создания и (после) идентификатор."""

    activity_id: object = None
    kind: str = ''
    emitter_id: object = None
    room_id: object = None
    params: object = None
    root_activity_id: object = None


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class ActivityDeletePayload(EventPayload):
    """Нагрузка «перед/после удалением активности»: идентификатор, эмиттер, последнее сообщение (живое)."""

    activity_id: object = None
    kind: str = ''
    emitter_id: object = None
    room_id: object = None
    last_message: object = None
    is_root: bool = False


def format_tool_call(tool_name, arguments):
    """Эталонный синтаксис печати вызова (арх 044 §5а): `tool:` + аргументы отступами; многострочные значения
    и chunks-имена — блок-литералом по одному на строку. Возвращает `(текст, кортеж чанков-аргументов)`."""
    lines = [f'tool: {tool_name}']
    chunks = []
    for name, value in arguments:
        if isinstance(value, str):
            if '\n' in value:
                lines.append(f'{name}: |')
                lines.extend(f'  {line}' for line in value.split('\n'))
            else:
                lines.append(f'{name}: {value}')
        else:
            lines.append(f'{name}: |')
            for chunk in value:
                lines.append(f'  {chunk.visible_name}')
                chunks.append(chunk)
    return '\n'.join(lines), tuple(chunks)


def format_first_message(tool_name, arguments):
    """Первое сообщение инструментальной активности (арх 020 §1): нейтрально — «вызов состоялся», без обещаний."""
    if not arguments:
        return f'тул `{tool_name}` вызван без аргументов', ()
    body, chunks = format_tool_call(tool_name, arguments)
    _, _, rest = body.partition('\n')
    return f'тул `{tool_name}` с аргументами:\n{rest}', chunks
