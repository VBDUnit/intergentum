# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Чтение записи целиком по пути её папки — для других модулей (письмо головной сессии 05.11: модуль смоук-прогонов
пишет сводку по записи отдельной копии системы).

Запись — чужая (не из списка своих записей): папка читается файловыми актами `fs.*`, своё хранилище и мир не
трогаются. Кадры разбирает сериализация ядра в сырые записи кадра (`kernel.snapshots.records`); мир на кадре модуль
досчитывает сам — I-кадр задаёт мир целиком, P-кадры до нужного накладываются по порядку (материализация ядра хвост P
не применяет: он накатывается только при вливании в живой мир, а вливать чужую запись нельзя). Наружу — только
значения 078 (канон 060: живые объекты публичными функциями не передаются).

Раскладка полей записей — по таблице записей кадра ядра (`records.RECORDS`) и структурным видам сериализации
(сообщение, чанки, мета)."""
import os

from kernel.entities.identifiers import Identifier, custom_tail
from kernel.serialization import kernel_deserialize_non_atomic
from kernel.serialization.format import EMPTY_MAGIC
from kernel.serialization.record import Record
from kernel.serialization.structural import kinds
from kernel.snapshots import records as fr

from modules.recorder import storage

#: Виды записей между кадрами для `recorder_get_records` → метка записи кадра.
RECORD_KINDS = {
    'notification': fr.LABEL_NOTIFICATION, 'activity_created': fr.LABEL_ACTIVITY_CREATED,
    'activity_removed': fr.LABEL_ACTIVITY_REMOVED, 'message_added': fr.LABEL_MESSAGE_ADDED,
    'message_inserted': fr.LABEL_MESSAGE_INSERTED, 'message_changed': fr.LABEL_MESSAGE_CHANGED,
    'message_removed': fr.LABEL_MESSAGE_REMOVED, 'message_appended': fr.LABEL_MESSAGE_APPENDED,
    'meta_set': fr.LABEL_META_SET, 'meta_deleted': fr.LABEL_META_DELETED, 'global_set': fr.LABEL_GLOBAL_SET,
    'global_deleted': fr.LABEL_GLOBAL_DELETED,
}
KIND_OF_LABEL = {label: kind for kind, label in RECORD_KINDS.items()}
#: Потолок куска записей за вызов.
MAX_COUNT = 1000


class TraceReadError(ValueError):
    """Папки нет, это не запись, позиции нет: текст вызывающему."""


# --- оглавление -------------------------------------------------------------------------------------------------

async def entries_of(path):
    """Кадры папки по номерам: `[storage.Entry]`; папки нет или кадров нет — отказ."""
    if not isinstance(path, str) or not path:
        raise TraceReadError('directory_path: give the recording folder path')
    if not await storage.run_act(storage.EXISTS_ACT, path):
        raise TraceReadError(f'no folder {path!r}')
    entries, total = [], 0
    for item in await storage.run_act(storage.LIST_ACT, path):
        if item.is_dir:
            continue
        parsed = storage.parse_frame_name(item.name)
        if parsed is not None:
            entries.append(parsed)
            total += int(getattr(item, 'size', 0) or 0)
    if not entries:
        raise TraceReadError(f'{path!r} is not a recording: no frame files')
    entries.sort(key=lambda entry: entry.number)
    return entries, total


async def _bytes_on_disk(path):
    """Размер тел записи (папка `bodies/`), байт."""
    folder = os.path.join(path, storage.BODIES)
    if not await storage.run_act(storage.EXISTS_ACT, folder):
        return 0, 0
    items = [item for item in await storage.run_act(storage.LIST_ACT, folder) if not item.is_dir]
    return len(items), sum(int(getattr(item, 'size', 0) or 0) for item in items)


async def trace_info(path):
    entries, frames_bytes = await entries_of(path)
    bodies, bodies_bytes = await _bytes_on_disk(path)
    return {'frames': len(entries), 'i_positions': [position for position, entry in enumerate(entries)
                                                   if entry.kind == 'I'],
            'first_time': entries[0].time, 'last_time': entries[-1].time,
            'bytes': frames_bytes + bodies_bytes, 'bodies': bodies}


async def _records(path, entry):
    """Записи кадра после заголовка (пустой кадр — нет записей)."""
    data = bytes(await storage.run_act(storage.READ_ACT, os.path.join(path, entry.name)))
    if data == EMPTY_MAGIC:
        return []
    values, _ = kernel_deserialize_non_atomic(data)
    return [value for value in values[1:] if isinstance(value, Record)]


# --- значения -------------------------------------------------------------------------------------------------

def _text(value):
    return None if value is None else str(getattr(value, 'value', value))


def _meta(meta_record, keys):
    """Мета записи (0x0030) → `{владелец.имя: значение}` только по ключам `keys` (имя или `владелец.имя`)."""
    out = {}
    if not isinstance(meta_record, Record) or not keys:
        return out
    for area, name, owner, value in meta_record.fields[1]:
        full = f'{owner}.{name}' if owner else name
        if name in keys or full in keys:
            out[full] = _plain(value)
    return out


def _plain(value):
    """Значение меты — как есть, если оно из простых; идентификаторы — текстом."""
    if hasattr(value, 'value') and not isinstance(value, (str, bytes, int, float, bool)):
        return _text(value)
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _plain(item) for key, item in value.items()}
    return value


def _visible(identifier, extension):
    text = _text(identifier)
    try:
        tail = custom_tail(Identifier.parse(text))
    except ValueError:
        tail = None
    return f'{tail if tail is not None else text}.{extension}'


class _Message:
    __slots__ = ('id', 'author', 'texts', 'attachments', 'meta')

    def __init__(self, record, keys):
        fields = record.fields
        self.id = _text(fields[1])
        self.author = _text(fields[3])
        self.meta = _meta(fields[6], keys)
        self.texts, self.attachments = [], []
        self.add(fields[7], keys)

    def add(self, chunks, keys):
        for chunk in chunks:
            if not isinstance(chunk, Record):
                continue
            if chunk.label == kinds.LABEL_TEXT_CHUNK:
                self.texts.append(str(chunk.fields[4]))
            else:
                self.attachments.append(_visible(chunk.fields[1], chunk.fields[3]))

    def value(self):
        return {'id': self.id, 'author': self.author, 'text': ''.join(self.texts),
                'attachments': list(self.attachments), 'meta': dict(self.meta)}


class _Activity:
    __slots__ = ('id', 'kind', 'emitter', 'room', 'tool', 'role', 'feed', 'alive')

    def __init__(self, record, keys):
        f = record.fields
        self.id, self.kind, self.emitter, self.room, self.tool = _text(f[1]), f[2], _text(f[3]), _text(f[4]), f[5]
        role = _meta(f[12], ('role',))
        self.role = next(iter(role.values()), None)
        self.feed = []
        if isinstance(f[13], Record):
            self.feed = [_Message(message, keys) for message in fr.feed_messages(f[13]) if isinstance(message, Record)]
        self.alive = True

    def value(self):
        return {'id': self.id, 'kind': self.kind, 'emitter': self.emitter, 'room': self.room, 'role': self.role,
                'tool': self.tool, 'alive': self.alive}


class _World:
    """Мир на кадре: активности (живые и умершие в пройденных P), глобальные."""

    def __init__(self, keys):
        self.keys = tuple(keys or ())
        self.activities = {}
        self.globals = {}

    def load_i(self, records):
        self.activities = {}
        for record in records:
            if record.label == fr.LABEL_ACTIVITY:
                activity = _Activity(record, self.keys)
                self.activities[activity.id] = activity
            elif record.label == fr.LABEL_GLOBAL_VAR:
                self.globals[str(record.fields[1])] = _plain(record.fields[2])

    def _message(self, activity_id, message_id):
        activity = self.activities.get(_text(activity_id))
        if activity is None:
            return None, None
        for index, message in enumerate(activity.feed):
            if message.id == _text(message_id):
                return activity, index
        return activity, None

    def apply(self, record):
        label, f = record.label, record.fields
        if label == fr.LABEL_ACTIVITY_CREATED:
            activity = _Activity(f[1], self.keys)
            self.activities[activity.id] = activity
        elif label == fr.LABEL_ACTIVITY_REMOVED:
            activity = self.activities.get(_text(f[1]))
            if activity is not None:
                activity.alive = False
        elif label in (fr.LABEL_MESSAGE_ADDED, fr.LABEL_MESSAGE_CHANGED, fr.LABEL_MESSAGE_INSERTED):
            activity = self.activities.get(_text(f[1]))
            if activity is None:
                return
            message = _Message(f[3] if label == fr.LABEL_MESSAGE_INSERTED else f[2], self.keys)
            if label == fr.LABEL_MESSAGE_ADDED:
                activity.feed.append(message)
            elif label == fr.LABEL_MESSAGE_INSERTED:
                activity.feed.insert(int(f[2]), message)
            else:
                _, index = self._message(f[1], message.id)
                if index is None:
                    activity.feed.append(message)
                else:
                    activity.feed[index] = message
        elif label == fr.LABEL_MESSAGE_REMOVED:
            activity, index = self._message(f[1], f[2])
            if index is not None:
                del activity.feed[index]
        elif label == fr.LABEL_MESSAGE_APPENDED:
            activity, index = self._message(f[1], f[2])
            if index is not None:
                activity.feed[index].add(f[3], self.keys)
        elif label == fr.LABEL_MESSAGE_TEXT_EXTENDED:
            activity, index = self._message(f[1], f[2])
            if index is not None:
                message = activity.feed[index]
                if message.texts:
                    message.texts[-1] += str(f[5])
                else:
                    message.texts.append(str(f[5]))
                message.add(f[7], self.keys)
        elif label in (fr.LABEL_META_SET, fr.LABEL_META_DELETED):
            self._meta(label, f)
        elif label == fr.LABEL_GLOBAL_SET:
            self.globals[str(f[1])] = _plain(f[2])
        elif label == fr.LABEL_GLOBAL_DELETED:
            self.globals.pop(str(f[1]), None)

    def _meta(self, label, f):
        carrier_kind, carrier_id, _area, name, owner = f[1:6]
        full = f'{owner}.{name}' if owner else name
        targets = []
        if carrier_kind == 'activity' and name == 'role':
            activity = self.activities.get(_text(carrier_id))
            if activity is not None:
                activity.role = _plain(f[6]) if label == fr.LABEL_META_SET else None
        if carrier_kind == 'message' and (name in self.keys or full in self.keys):
            for activity in self.activities.values():
                for message in activity.feed:
                    if message.id == _text(carrier_id):
                        targets.append(message)
        for message in targets:
            if label == fr.LABEL_META_SET:
                message.meta[full] = _plain(f[6])
            else:
                message.meta.pop(full, None)

    def value(self, feeds):
        out = {'activities': [activity.value() for activity in self.activities.values()],
               'globals': dict(self.globals)}
        if feeds:
            out['feeds'] = {activity.id: [message.value() for message in activity.feed]
                            for activity in self.activities.values()}
        return out


async def frame(path, frame_index, feeds=True, meta_keys=()):
    entries, _ = await entries_of(path)
    if not isinstance(frame_index, int) or not 0 <= frame_index < len(entries):
        raise TraceReadError(f'frame_index: from 0 to {len(entries) - 1}, got {frame_index!r}')
    start = next((position for position in range(frame_index, -1, -1) if entries[position].kind == 'I'), None)
    if start is None:
        raise TraceReadError(f'no full frame at or before {frame_index}')
    world = _World(meta_keys)
    world.load_i(await _records(path, entries[start]))
    for entry in entries[start + 1:frame_index + 1]:
        for record in await _records(path, entry):
            world.apply(record)
    value = world.value(bool(feeds))
    value.update({'frame_index': frame_index, 'base_index': start, 'time': entries[frame_index].time})
    return value


def _record_value(record):
    """Запись между кадрами → значение: вид и поля по таблице записей кадра."""
    label, f = record.label, record.fields
    kind = KIND_OF_LABEL[label]
    if label == fr.LABEL_NOTIFICATION:
        return {'kind': kind, 'time': _text(f[1]), 'severity': _text(f[2]), 'code': _text(f[3]),
                'source': _text(f[4]), 'payload': _plain(f[5]), 'context': [_text(item) for item in f[6] or ()]}
    if label == fr.LABEL_ACTIVITY_CREATED:
        return dict(_Activity(f[1], ()).value(), kind=kind, activity_kind=f[1].fields[2],
                    arguments=_plain(list(f[1].fields[7] or ())))
    if label == fr.LABEL_ACTIVITY_REMOVED:
        return {'kind': kind, 'id': _text(f[1]), 'activity_kind': f[2], 'room': _text(f[3])}
    if label in (fr.LABEL_MESSAGE_ADDED, fr.LABEL_MESSAGE_CHANGED):
        return dict(_Message(f[2], ()).value(), kind=kind, activity=_text(f[1]), meta=_all_meta(f[2].fields[6]))
    if label == fr.LABEL_MESSAGE_INSERTED:
        return dict(_Message(f[3], ()).value(), kind=kind, activity=_text(f[1]), position=int(f[2]),
                    meta=_all_meta(f[3].fields[6]))
    if label == fr.LABEL_MESSAGE_REMOVED:
        return {'kind': kind, 'activity': _text(f[1]), 'id': _text(f[2])}
    if label == fr.LABEL_MESSAGE_APPENDED:
        holder = _Message.__new__(_Message)
        holder.texts, holder.attachments = [], []
        holder.add(f[3], ())
        return {'kind': kind, 'activity': _text(f[1]), 'id': _text(f[2]), 'text': ''.join(holder.texts),
                'attachments': list(holder.attachments)}
    if label in (fr.LABEL_META_SET, fr.LABEL_META_DELETED):
        out = {'kind': kind, 'carrier': f[1], 'carrier_id': _text(f[2]), 'area': _text(f[3]),
               'name': _text(f[4]), 'owner': _text(f[5])}
        if label == fr.LABEL_META_SET:
            out['value'] = _plain(f[6])
        return out
    if label == fr.LABEL_GLOBAL_SET:
        return {'kind': kind, 'name': _text(f[1]), 'value': _plain(f[2])}
    return {'kind': kind, 'name': _text(f[1])}


def _all_meta(meta_record):
    if not isinstance(meta_record, Record):
        return {}
    return {(f'{owner}.{name}' if owner else name): _plain(value) for _area, name, owner, value in meta_record.fields[1]}


async def records(path, kinds_=(), start=0, count=200):
    entries, _ = await entries_of(path)
    wanted = tuple(kinds_ or RECORD_KINDS)
    unknown = [kind for kind in wanted if kind not in RECORD_KINDS]
    if unknown:
        raise TraceReadError(f'kinds: unknown {unknown}; kinds are {", ".join(RECORD_KINDS)}')
    if not isinstance(start, int) or start < 0 or not isinstance(count, int) or not 0 < count <= MAX_COUNT:
        raise TraceReadError(f'start >= 0 and 0 < count <= {MAX_COUNT}')
    labels = {RECORD_KINDS[kind] for kind in wanted}
    out, total = [], 0
    for position, entry in enumerate(entries):
        for record in await _records(path, entry):
            if record.label not in labels or (entry.kind == 'I' and record.label != fr.LABEL_NOTIFICATION):
                continue
            if start <= total < start + count:
                out.append(dict(_record_value(record), frame=position, frame_time=entry.time))
            total += 1
    return {'total': total, 'records': out}
