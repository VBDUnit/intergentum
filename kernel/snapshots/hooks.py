# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Крючок журнала снимков (записка §5.2): объект с методами `note_*`, который подсистема снимков при старте отдаёт
менеджерам активностей, оповещений, глобальных и репортёру меты (`kernel.entities.meta.set_change_reporter`);
менеджеры зовут его, если он есть. Внутри — оценка веса записи и `journal.append` (проверка «есть живые контексты»
— в журнале, одним флагом). Крючок не берёт замков: его зовут и из-под замка ключа меты.

Оценка веса — без чтения тел: фиксированная часть плюс длина текстов чанков; бинарный чанк — фиксированная цена
(его тело держит блок, а не журнал: гигантское тело в журнале весит столько же, сколько ссылка на него).
"""
from kernel.entities.activity import Activity
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.chunks import Chunk
from kernel.entities.meta import CARRIER_ACTIVITY, CARRIER_CHUNK, CARRIER_MESSAGE
from kernel.snapshots.journal import (APPEND_OVERSIZED, Departure, is_shell, ENTRY_CHILD_FRAME, ENTRY_ACTIVITY_CREATED, ENTRY_ACTIVITY_REMOVED, ENTRY_GLOBAL, ENTRY_META,
                                      ENTRY_MESSAGE_ADDED, ENTRY_MESSAGE_CHANGED, ENTRY_MESSAGE_INSERTED,
                                      ENTRY_MESSAGE_REMOVED, ENTRY_NOTIFICATION, ENTRY_PROCESS_APPEARED,
                                      ENTRY_PROCESS_DISAPPEARED)

#: Оценка веса записи журнала в байтах: ссылки и служебные поля записи (порядок — десятки слов объекта).
ENTRY_WEIGHT = 92
#: Бинарный чанк в сообщении — фиксированная цена ссылки на блок.
BINARY_CHUNK_WEIGHT = 92
#: Текст чанка — по 2 байта на символ (внутреннее представление строки; точность — оценка, не учёт).
TEXT_CHAR_WEIGHT = 2


def message_weight(message):
    total = ENTRY_WEIGHT
    for chunk in message.chunks_non_atomic():
        total += len(chunk.text) * TEXT_CHAR_WEIGHT if isinstance(chunk, TextChunk) else BINARY_CHUNK_WEIGHT
    return total


def value_weight(value):
    if isinstance(value, str):
        return len(value) * TEXT_CHAR_WEIGHT
    if isinstance(value, (bytes, bytearray, memoryview)):
        return len(value)
    return 0


class SnapshotHooks:
    """Крючок менеджеров: каждая `note_*` — одна запись журнала."""

    __slots__ = ('_journal',)

    def __init__(self, journal):
        self._journal = journal

    @property
    def journal(self):
        return self._journal

    # --- активности и ленты (под KernelLock) ---

    def note_activity_created(self, activity):
        self._journal.append(ENTRY_ACTIVITY_CREATED, activity, ENTRY_WEIGHT)

    def note_activity_removed(self, activity):
        """Уход активности: факты о ней — сейчас, пока она такая, какой жила (`Departure`)."""
        departure = Departure(activity.id, activity.kind, activity.room_id, is_shell(activity))
        self._journal.append(ENTRY_ACTIVITY_REMOVED, departure, ENTRY_WEIGHT)

    def note_message_placed(self, activity_id, room_id, message, index):
        kind = ENTRY_MESSAGE_ADDED if index is None else ENTRY_MESSAGE_INSERTED
        self._journal.append(kind, (activity_id, room_id, message, index), message_weight(message))

    def note_message_removed(self, activity_id, room_id, message_id):
        self._journal.append(ENTRY_MESSAGE_REMOVED, (activity_id, room_id, message_id), ENTRY_WEIGHT)

    def note_message_changed(self, activity_id, room_id, message, append_from, meta_changed, extended=None):
        """`append_from` — добавка чанков с позиции; `extended` — `(позиция, начало, ID источника, ID результата, конец)` дописанного
        текстового чанка (склейка при стриминге, 1.15г); иное — изменение конечного вида."""
        self._journal.append(ENTRY_MESSAGE_CHANGED,
                             (activity_id, room_id, message, append_from, bool(meta_changed), extended),
                             ENTRY_WEIGHT + (extended[4] - extended[1]) * TEXT_CHAR_WEIGHT if extended else message_weight(message))

    # --- мета (под замком ключа меты; репортёр) ---

    def report_meta(self, meta, area, name, owner, found, old, keep, new, raw=None, *, addresses=None):
        if raw is not None:                     # журнал пишет хранилище как есть: с записями скоупов (`MetaChange.raw`)
            found, old, keep, new = raw
        carrier = meta.carrier
        if carrier is None:
            carrier = _carrier_of(meta.container())
            if carrier is None:
                return
        self._journal.append(ENTRY_META, (carrier[0], carrier[1], area, name, owner, bool(found), old, bool(keep), new, addresses),
                             ENTRY_WEIGHT + value_weight(new) + value_weight(old))

    # --- глобальные (из тела акта, вне замков) ---

    def note_global_change(self, name, value, deleted, has_previous, previous):
        self._journal.append(ENTRY_GLOBAL, (name, value, bool(deleted), bool(has_previous), previous),
                             ENTRY_WEIGHT + value_weight(value))

    # --- оповещения (под KernelLock) ---

    def note_notification(self, entry):
        self._journal.append(ENTRY_NOTIFICATION, entry, ENTRY_WEIGHT + value_weight(entry.payload))

    # --- вложенные кадры детей (поток читателя канала; 1.15д) ---

    def note_child_frame(self, context_id, room, kind, number, base, data, token=None):
        """`False` — кадр тяжелее потолка журнала и уронен один (ТЗ 1.15ж, пакет 1.8: snap-10а): базы прочих
        читателей целы — это линия ребёнка, её чинит каскад («полный» ребёнку)."""
        outcome = self._journal.append(ENTRY_CHILD_FRAME, (context_id, room, kind, number, base, data, token),
                                       ENTRY_WEIGHT + len(data), lose_readers=False)
        return outcome != APPEND_OVERSIZED

    # --- процессы (задача цикла) ---

    def note_process(self, appeared, mode, info, time):
        kind = ENTRY_PROCESS_APPEARED if appeared else ENTRY_PROCESS_DISAPPEARED
        self._journal.append(kind, (mode, info, time), ENTRY_WEIGHT)


def _carrier_of(container):
    """Носитель меты по контейнерному ребру: активность, сообщение, чанк; иное — `None` (не адресуется в кадре).
    Идентификатор чанка, ещё не рождённый (ленивый), не рождается здесь: под замком ключа меты актов нет."""
    if isinstance(container, Activity):
        return CARRIER_ACTIVITY, container.id.value
    if isinstance(container, Message):
        return CARRIER_MESSAGE, container.id.value
    if isinstance(container, Chunk):
        if not container.identifier_generated:
            return None
        return CARRIER_CHUNK, container.id.value
    return None


__all__ = ['SnapshotHooks', 'ENTRY_WEIGHT', 'message_weight', 'value_weight']
