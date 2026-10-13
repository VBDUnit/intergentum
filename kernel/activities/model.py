# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модель менеджера активностей: нагрузки событий лент (арх 040 §4), режимы меты при замене содержимого
(арх 040 §3.1), отчёт слияния меты, канонический текст вызова тула (арх 044 §5а), первое сообщение
инструментальной активности (арх 020 §1)."""
import dataclasses

from kernel.entities.activity import PAYLOAD_ARGUMENT
from kernel.entities.identifiers import Identifier
from kernel.entities.message import Message
from kernel.events.model import EventPayload
from kernel.lib import strict_yaml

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

    activity_id: Identifier | None = None
    message_id: Identifier | None = None
    message: Message | None = None
    position: int | None = None


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class MessagesPayload(EventPayload):
    """Нагрузка пачечных операций: кортеж `(activity_id, message)` — один повод на пачку."""

    items: tuple = ()
    activity_id: Identifier | None = None
    message_ids: tuple = ()


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class MessageChangePayload(EventPayload):
    """Нагрузка «перед/после изменением сообщения»: флаги `data_changed`/`meta_changed`, описание изменения."""

    activity_id: Identifier | None = None
    message_id: Identifier | None = None
    message: Message | None = None
    data_changed: bool = False
    meta_changed: bool = False
    change: str = ''


def added_messages(payload):
    """Пары `(activity_id, message)` события добавления в ленту — одиночной операции (`MessagePayload`; у
    «заменить или добавить» ветка замены несёт `MessageChangePayload` с тем же сообщением) и пачки (`MessagesPayload`)
    одинаково, в порядке операции; событие без сообщения — пусто. Один разбор на всех подписчиков
    `MESSAGE_ADDED_EVENTS` (ТЗ 1.15ж, пакет 1.5: N-02)."""
    if isinstance(payload, MessagesPayload):
        return tuple(payload.items)
    if isinstance(payload, (MessagePayload, MessageChangePayload)):
        return ((payload.activity_id, payload.message),) if payload.message is not None else ()
    raise TypeError(f'нагрузка события добавления — MessagePayload, MessageChangePayload или MessagesPayload, '
                    f'получено {type(payload).__name__}')


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class ActivityPayload(EventPayload):
    """Нагрузка «перед/после созданием активности»: параметры создания и (после) идентификатор; `restored` —
    активность влита из снимка (вливание I-кадра или накат хвоста P; вердикт В-5 к 1.15в), не создана заново."""

    activity_id: Identifier | None = None
    kind: str = ''
    emitter_id: Identifier | None = None
    room_id: Identifier | None = None
    params: object = None                   # ToolLaunchParams | AgentActivityParams | параметры корневой комнаты
    root_activity_id: Identifier | None = None
    restored: bool = False


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class ActivityDeletePayload(EventPayload):
    """Нагрузка «перед/после удалением активности»: идентификатор, эмиттер, последнее сообщение (живое)."""

    activity_id: Identifier | None = None
    kind: str = ''
    emitter_id: Identifier | None = None
    room_id: Identifier | None = None
    last_message: Message | None = None
    is_root: bool = False


def _payload_of(arguments):
    """Разделить аргументы вызова на обычные и нагрузку под `tool` (разобранный вызов; приложение §4а)."""
    plain = []
    payload = None
    for name, value in arguments:
        if name == PAYLOAD_ARGUMENT and not isinstance(value, (str, tuple)):
            payload = value
        else:
            plain.append((name, value))
    return tuple(plain), payload


def format_tool_call(tool_name, arguments, secret_names=(), placeholder=''):
    """Эталонный синтаксис печати вызова (арх 044 §5а) — строгий YAML: `tool:` + аргументы; многострочные значения —
    блок-литералом; аргументы-вложения — видимые имена по одному на строку; секретные — заглушкой; нагрузка тула
    высшего порядка (`tool`) — отдельным документом после `---`, как её написала бы модель.
    Возвращает `(текст, кортеж чанков-аргументов)`."""
    plain, payload = _payload_of(arguments)
    lines = [strict_yaml.format_pair('tool', tool_name)]
    chunks = []
    for name, value in plain:
        if isinstance(value, str):
            lines.append(strict_yaml.format_pair(name, placeholder if name in secret_names else value, typed=False))
        else:
            lines.append(strict_yaml.format_pair(name, '\n'.join(chunk.visible_name for chunk in value), typed=False))
            chunks.extend(value)
    text = '\n'.join(lines)
    if payload is not None:
        inner_text, inner_chunks = format_tool_call(payload.tool_name, payload.arguments)
        text = f'{text}\n---\n{inner_text}'
        chunks.extend(inner_chunks)
    return text, tuple(chunks)


def first_message_parts(tool_name, arguments, texts, secret_names=(), placeholder=''):
    """Первое сообщение инструментальной активности (арх 020 §1; приложение к ТЗ 1.10 §6) — части по порядку:
    текст (валидный строгий YAML) и чанки-вложения сразу за строкой с их именем. Вводная и завершающая строки —
    комментарии на языке системы; без аргументов — одна строка-комментарий."""
    plain, payload = _payload_of(arguments)
    if not plain and payload is None:
        return (texts['no_arguments'].format(name=tool_name),)
    parts = []
    buffer = [texts['header'].format(name=tool_name)]
    for name, value in plain:
        if isinstance(value, str):
            buffer.append(strict_yaml.format_pair(name, placeholder if name in secret_names else value, typed=False))
            continue
        if len(value) == 1:
            chunk = value[0]
            line = strict_yaml.format_pair(name, chunk.visible_name, typed=False)
            if '\n' not in line:
                line += f'   # {chunk.type_hint or chunk.extension}'
            buffer.append(line)
        else:
            buffer.append(strict_yaml.format_pair(name, '\n'.join(chunk.visible_name for chunk in value), typed=False))
        parts.append('\n'.join(buffer))
        buffer = []
        parts.extend(value)
    buffer.append(texts['footer'])
    if payload is not None:
        # Нагрузка — вторым документом (секреты уже заглушены по регистрации корневого тула при маскировании).
        inner_text, inner_chunks = format_tool_call(payload.tool_name, payload.arguments)
        buffer.append('---')
        buffer.append(inner_text)
        parts.append('\n'.join(buffer))
        parts.extend(inner_chunks)
        return tuple(parts)
    parts.append('\n'.join(buffer))
    return tuple(parts)
