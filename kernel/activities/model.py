# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модель менеджера активностей: нагрузки событий лент (арх 040 §4), режимы меты при замене содержимого
(арх 040 §3.1), отчёт слияния меты, равенство содержимого сообщения с образцом («сравнить и заменить»), канонический
текст вызова тула (арх 044 §5а), первое сообщение инструментальной активности (арх 020 §1)."""
import dataclasses

from kernel.entities.chunks import BinaryChunk, TextChunk
from kernel.entities.identifiers import Identifier
from kernel.entities.message import Message
from kernel.entities.meta import MERGE_KEEP, MERGE_OVERWRITE, MERGE_STRICT, isolated_value
from kernel.events.model import EventPayload
from kernel.lib import strict_yaml
from kernel.tools import printing

#: Режимы меты при замене содержимого сообщения (арх 040 §3.1); callable-режима нет намеренно.
REPLACE_ALL = 'replace_all'
PUBLIC_REPLACE_REST_MERGE = 'public_replace_rest_merge'
MERGE_SILENT = 'merge_silent'
KEEP_META = 'keep_meta'
META_MODES = (REPLACE_ALL, MERGE_OVERWRITE, MERGE_KEEP, MERGE_STRICT, PUBLIC_REPLACE_REST_MERGE, MERGE_SILENT, KEEP_META)


@dataclasses.dataclass(frozen=True, slots=True)
class ChunkLookup:
    """Найденный чанк; при отсутствии или неоднозначности chunk равен None."""

    chunk: TextChunk | BinaryChunk | None
    ambiguous: bool = False


BinaryChunkLookup = ChunkLookup


@dataclasses.dataclass(frozen=True, slots=True)
class ContentComparison:
    """Что должно совпасть у содержимого сообщения с образцом, чтобы «сравнить и заменить» заменило (ТЗ
    `TZ_kernel_message_compare_exchange`). Число чанков и вид (текст или бинарь) совпадают всегда. `body` — бинарные
    по телу: тот же блок, байты не читаются (атомарная операция диск не трогает). `identity` — тот же объект чанка."""

    order: bool = True
    text: bool = True
    body: bool = True
    type_hint: bool = True
    extension: bool = True
    meta: bool = True
    identity: bool = False


#: Сравнение по умолчанию: всё, кроме тождества объекта.
CONTENT_COMPARISON = ContentComparison()


def chunk_equal(current, comparand, comparison):
    """Равен ли чанк образцу по `comparison`."""
    if comparison.identity:
        return current is comparand
    if isinstance(current, TextChunk) != isinstance(comparand, TextChunk):
        return False
    if isinstance(current, TextChunk):
        if comparison.text and current.text != comparand.text:
            return False
    elif comparison.body and current.body_token != comparand.body_token:
        return False
    if comparison.type_hint and current.type_hint != comparand.type_hint:
        return False
    if comparison.extension and current.extension != comparand.extension:
        return False
    if comparison.meta and dict(current.meta.all_value_pairs_raw()) != dict(comparand.meta.all_value_pairs_raw()):
        return False
    return True


def chunks_equal(current, comparand, comparison):
    """Равны ли наборы чанков по `comparison`; без порядка — как мультимножества: каждому чанку образца — свой
    равный в текущем."""
    if len(current) != len(comparand):
        return False
    if comparison.order:
        return all(chunk_equal(a, b, comparison) for a, b in zip(current, comparand))
    free = list(current)
    for wanted in comparand:
        for index, candidate in enumerate(free):
            if chunk_equal(candidate, wanted, comparison):
                del free[index]
                break
        else:
            return False
    return True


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
    #: У добавления и вставки — id сообщения, после которого легло новое (`None` — оно первое в ленте): якорь вставки
    #: для зеркала (номера позиций у ленты и её зеркала не совпадают; ТЗ 1.15и, вердикт по вставкам).
    anchor_id: Identifier | None = None


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class MessagesPayload(EventPayload):
    """Нагрузка пачечных операций: кортеж `(activity_id, message)` — один повод на пачку."""

    items: tuple = ()
    activity_id: Identifier | None = None
    message_ids: tuple = ()
    #: У пачечной замены во «после»: id удалённых сообщений и id сообщения перед заменённым куском (`None` — кусок был
    #: в начале ленты); ТЗ 1.15и, вердикт по пачкам — зеркалу нужно знать, что убрать и куда класть новые.
    removed_ids: tuple = ()
    anchor_id: Identifier | None = None
    #: У замены куска с сохранёнными (ТЗ `module_compress`, Я1): якорь каждой вставки по порядку `items` — новые
    #: встают между сохранёнными, цепочкой от `anchor_id` их не уложить. Пусто — цепочка, как у прочих пачек.
    item_anchor_ids: tuple = ()
    #: У замены куска с сохранёнными (Я1-бис): `(activity_id, сообщение)` сохраняемых, которым заменены чанки —
    #: живые объекты, мета и id прежние; для зеркала — правки конечного вида.
    edited_items: tuple = ()


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class MessageChangePayload(EventPayload):
    """Нагрузка «перед/после изменением сообщения»: флаги `data_changed`/`meta_changed`, описание изменения; у правки
    меты во «после» — что изменилось в словаре (`meta_changes`: `MetaChange`; ТЗ 1.15и, пакет В)."""

    activity_id: Identifier | None = None
    message_id: Identifier | None = None
    message: Message | None = None
    data_changed: bool = False
    meta_changed: bool = False
    change: str = ''
    meta_changes: tuple = ()

    def for_handler(self):
        if not self.meta_changes:
            return self
        return dataclasses.replace(self, meta_changes=_event_changes(self.meta_changes))


def _event_changes(changes):
    # Отдельные данные подписчика не ссылаются на хранилище, журнал или другой обработчик.
    return tuple(c._replace(old=isolated_value(c.old), new=isolated_value(c.new),
                            raw=isolated_value(c.raw, scopes=True)) for c in changes)


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class MetaChangePayload(EventPayload):
    """Нагрузка «перед/после» изменением метасловаря носителя (ТЗ 1.15и, пакет В: для любого словаря — событие ядра):
    носитель (живая активность, чанк, сообщение вне ленты; у модуля — `('module', имя)`), сам словарь, описание
    мутации; во «после» — что изменилось (`MetaChange`: ключ, было → стало)."""

    carrier: object = None
    meta: object = None
    change: str = ''
    changes: tuple = ()
    #: У меты чанка — где он лежит в лентах: `((id активности, сообщение), …)` (вердикт (а), ТЗ 1.15и).
    placements: tuple = ()

    def for_handler(self):
        if not self.changes:
            return self
        return dataclasses.replace(self, changes=_event_changes(self.changes))



def added_messages(payload):
    """Пары `(activity_id, message)` события добавления в ленту — одиночной операции (`MessagePayload`) и пачки
    (`MessagesPayload`) одинаково, в порядке операции; событие без сообщения — пусто. Один разбор на всех подписчиков
    `MESSAGE_ADDED_EVENTS` (ТЗ 1.15ж, пакет 1.5: N-02). Ветка замены у «заменить или добавить» несёт
    `MessageChangePayload` — это правка, не добавление (ТЗ 1.15и): здесь пусто, её разбирает `feed_changes`."""
    if isinstance(payload, MessagesPayload):
        return tuple(payload.items)
    if isinstance(payload, MessagePayload):
        return ((payload.activity_id, payload.message),) if payload.message is not None else ()
    if isinstance(payload, MessageChangePayload):
        return ()
    raise TypeError(f'нагрузка события добавления — MessagePayload, MessageChangePayload или MessagesPayload, '
                    f'получено {type(payload).__name__}')


#: Виды изменения ленты для зеркала (ТЗ 1.15и, пакет А): правка — конечный вид сообщения; удаление — по id;
#: вставка — сообщение и якорь (id, после которого оно легло; `None` — в начало).
FEED_EDITED = 'edited'
FEED_REMOVED = 'removed'
FEED_INSERTED = 'inserted'
FEED_CHANGE_KINDS = (FEED_EDITED, FEED_REMOVED, FEED_INSERTED)


@dataclasses.dataclass(frozen=True, slots=True)
class FeedChange:
    """Изменение ленты, кроме добавления в конец, — второй уровень канала между мирами (объект 0x040A,
    `kernel/channels/kinds.py`). Чья лента — не поле: получатель адресует свою (как при накате хвоста в зеркало).
    `message` у правки — живое сообщение ленты отправителя: конечный вид укладывается при отправке, поэтому несколько
    правок подряд, ещё лежащих в очереди, сходятся в одну (схлопывание хвоста очереди)."""

    kind: str
    message_id: Identifier
    message: Message | None = None
    anchor_id: Identifier | None = None

    def __post_init__(self):
        if self.kind not in FEED_CHANGE_KINDS:
            raise ValueError(f'вид изменения ленты — один из {FEED_CHANGE_KINDS}, получено {self.kind!r}')
        if not isinstance(self.message_id, Identifier):
            raise TypeError(f'id сообщения изменения — Identifier, получено {type(self.message_id).__name__}')
        if (self.message is None) != (self.kind == FEED_REMOVED):
            raise ValueError(f'изменение «{self.kind}»: сообщение есть у правки и вставки и только у них')
        if self.message is not None and self.message.id != self.message_id:
            raise ValueError(f'изменение «{self.kind}»: id {self.message_id.value} не совпадает с id сообщения '
                             f'{self.message.id.value}')
        if self.anchor_id is not None and (self.kind != FEED_INSERTED or not isinstance(self.anchor_id, Identifier)):
            raise ValueError('якорь — Identifier и только у вставки')

    @property
    def id(self):
        """Id сообщения, которого касается изменение: по нему изменение видно в докладах, как сообщение."""
        return self.message_id

    def absorbs(self, newer):
        """Более поздняя правка того же живого сообщения ничего не добавляет к этой, ещё не отправленной: конечный вид
        уложится при отправке (схлопывание правок при стриминге, ТЗ 1.15и)."""
        return (self.kind == FEED_EDITED and isinstance(newer, FeedChange) and newer.kind == FEED_EDITED
                and newer.message is self.message)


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
class ToolCreatePayload(ActivityPayload):
    """Нагрузка «перед/после созданием инструментальной активности» (ТЗ `module_compress`, Я2; решение архитектора
    28.10): сверх `ActivityPayload` — `body`, тело, которое побежит (`async def(**аргументы)`). В «перед» оно
    подменяемо: синхронный обработчик вправе отдать другое тело (обёртку над этим) — ядро запускает то, что осталось
    в нагрузке после всех подписчиков; зачем подменяют, ядро не знает."""

    body: object = None

    SUBSTITUTABLE = frozenset(('body',))


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class ActivityDeletePayload(EventPayload):
    """Нагрузка «перед/после удалением активности»: идентификатор, эмиттер, последнее сообщение (живое)."""

    activity_id: Identifier | None = None
    kind: str = ''
    emitter_id: Identifier | None = None
    room_id: Identifier | None = None
    last_message: Message | None = None
    is_root: bool = False


def first_message_parts(tool_name, arguments, texts, secret_names=(), placeholder=''):
    """Первое сообщение инструментальной активности (арх 020 §1; приложение к ТЗ 1.10 §6) — части по порядку:
    текст (валидный строгий YAML) и чанки-вложения сразу за строкой с их именем. Вводная и завершающая строки —
    комментарии на языке системы; без аргументов — одна строка-комментарий."""
    plain, payload = printing.split_payload(arguments)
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
            line = strict_yaml.format_pair(name, printing.format_chunks(value), typed=False)
            if '\n' not in line:
                line += f'   # {chunk.type_hint or chunk.extension}'
            buffer.append(line)
        else:
            buffer.append(strict_yaml.format_pair(name, printing.format_chunks(value), typed=False))
        parts.append('\n'.join(buffer))
        buffer = []
        parts.extend(value)
    buffer.append(texts['footer'])
    if payload is not None:
        # Нагрузка — вторым документом (секреты заглушает вызывающий — `masked_arguments`, на каждом уровне).
        inner_plain, inner_payload = printing.split_payload(payload.arguments)
        buffer.append('---')
        buffer.append(printing.format_tool_call(payload.tool_name, inner_plain, inner_payload))
        parts.append('\n'.join(buffer))
        parts.extend(printing.call_chunks(inner_plain, inner_payload))
        return tuple(parts)
    parts.append('\n'.join(buffer))
    return tuple(parts)
