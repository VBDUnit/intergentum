# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Проверка и выбор файлов мгновенного снимка в пределах текущего формата 078/090."""
import os

from kernel.entities.activity import ISOLATION_CONTAINER, ISOLATION_PROCESS
from kernel.serialization import kernel_deserialize_non_atomic
from kernel.serialization.format import EMPTY_MAGIC
from kernel.serialization.record import Record
from kernel.serialization.structural.kinds import (BODY_PAYLOAD_BYTES, BODY_PAYLOAD_DEFERRED, LABEL_BINARY_CHUNK_FILE,
                                                   LABEL_BODY, DeferredPayload)
from kernel.snapshots import FRAME_I, FRAME_P, records as fr
from sync.threads import run_blocking_acquire

from modules.recorder import recording, state, storage

REMOTE = (ISOLATION_PROCESS, ISOLATION_CONTAINER)


class InstantSourceError(ValueError):
    """Снимок зависит от данных, которых в выгрузке быть не может."""


def _is_remote(activity):
    return activity.fields[15] in REMOTE


def _parse(data):
    if data == EMPTY_MAGIC:
        return None, ()
    values, end = kernel_deserialize_non_atomic(data)
    if not values or end != len(data):
        raise InstantSourceError('неполный блок кадра или данные за его концом')
    return fr.parse_header(values[0]), values[1:]


def _body_records(records, room):
    pending = list(records)
    while pending:
        item = pending.pop()
        if isinstance(item, Record):
            if item.label == LABEL_BODY:
                _, _, token, form, payload = item.fields
                if form == BODY_PAYLOAD_DEFERRED:
                    body = DeferredPayload(*payload)
                    if not storage.valid_token(token) or body.token != token:
                        raise InstantSourceError(f'неверный знак тела {token!r}')
                    if room is not None:
                        raise InstantSourceError(f'комната {room}: тело {token} не вложено в её кадр')
                    yield body
                elif form != BODY_PAYLOAD_BYTES:
                    raise InstantSourceError(f'тело {token} зависит от исходного файла')
            elif item.label == LABEL_BINARY_CHUNK_FILE:
                raise InstantSourceError(f'чанк {item.fields[1]} зависит от исходного файла')
            elif item.label != fr.LABEL_CHILD_FRAME:
                pending.extend(item.fields)
        elif isinstance(item, dict):
            pending.extend(item.values())
        elif isinstance(item, (tuple, list, set, frozenset)):
            pending.extend(item)


class Timeline:
    def __init__(self, room=None):
        self.room = room
        self.remote = set()
        self.lines = {}
        self.bodies = {}

    def add(self, records):
        for body in _body_records(records, self.room):
            if self.bodies.setdefault(body.token, body).size != body.size:
                raise InstantSourceError(f'у тела {body.token} неодинаковый размер в разных кадрах')
        for record in records:
            label = getattr(record, 'label', None)
            if label in (fr.LABEL_ACTIVITY, fr.LABEL_ACTIVITY_CREATED):
                activity = fr.activity_of(record) if label == fr.LABEL_ACTIVITY_CREATED else record
                if _is_remote(activity):
                    self.remote.add(str(activity.fields[1]))
            elif label == fr.LABEL_ACTIVITY_REMOVED:
                room = str(record.fields[1])
                self.remote.discard(room)
                self.lines.pop(room, None)
            elif label == fr.LABEL_CHILD_FRAME:
                room = fr.child_frame_room(record)
                if record.fields[2] == FRAME_I:
                    self.lines[room] = [record]
                elif room in self.lines:
                    self.lines[room].append(record)

    def check_children(self):
        for room in sorted(self.remote):
            line = self.lines.get(room)
            if not line:
                raise InstantSourceError(f'комната {room}: нет полной линии кадров в выбранном диапазоне')
            child = Timeline(room)
            previous = None
            for record in line:
                kind, number, base = record.fields[2:5]
                if previous is not None and (kind != FRAME_P or base != previous or number != previous + 1):
                    raise InstantSourceError(f'комната {room}: разрыв линии на кадре {number}')
                header, records = _parse(fr.child_frame_bytes(record))
                if header is not None and (header.kind, header.number, header.base) != (kind, number, base):
                    raise InstantSourceError(f'комната {room}: заголовок кадра {number} расходится с вложенной записью')
                if header is None and kind != FRAME_P:
                    raise InstantSourceError(f'комната {room}: полный кадр пуст')
                child.add(records)
                previous = number
            child.check_children()


async def historical(index, entries):
    timeline = Timeline()
    members = []
    for entry in entries:
        header, records = _parse(await storage.frame_bytes(index, entry))
        if (header is None or (header.kind, header.number) != (entry.kind, entry.number)
                or (header.kind == FRAME_P and header.base != entry.number - 1)):
            raise InstantSourceError(f'{entry.name}: заголовок кадра не соответствует линии записи')
        timeline.add(records)
        members.append((os.path.join(index.path, entry.name), entry.name))
    timeline.check_children()
    return members + await _body_members(timeline, index.bodies)


async def _body_members(timeline, folder):
    members = []
    for token, body in timeline.bodies.items():
        name = token + storage.BODY_SUFFIX
        path = os.path.join(folder, name)
        try:
            info = await storage.run_act('fs.file.info_async', path)
        except FileNotFoundError as error:
            suffix = f' (исходный файл {body.path})' if body.path else ''
            raise InstantSourceError(f'отсутствует тело {token}{suffix}') from error
        if not info.is_file or info.size != body.size:
            raise InstantSourceError(f'тело {token}: ожидался файл размером {body.size} байт')
        members.append((path, f'{storage.BODIES}/{name}'))
    return members


async def live(folder):
    frame = await _live_frame()
    try:
        timeline = Timeline()
        timeline.add(frame.records[1:])
        timeline.check_children()
        name = storage.frame_name(storage.time_text(frame.time), frame.number, frame.kind)
        path = os.path.join(folder, name)
        bodies = os.path.join(folder, storage.BODIES)
        await storage.run_act(storage.CREATE_ACT, folder, True)
        await state.CTX.kernel_write_snapshot_async(frame, path, bodies)
        return [(path, name)] + await _body_members(timeline, bodies)
    finally:
        frame.release()


async def _live_frame():
    ctx = state.CTX
    context = ctx.kernel_create_capture_context_atomic(recording.capture_settings())
    frame = None
    try:
        _, frame = await context.capture_i_frame_async()
        if any(_is_remote(r) for r in frame.records if r.label == fr.LABEL_ACTIVITY):
            frame.release()
            frame = await _frozen_i(ctx, context)
        return frame
    except BaseException:
        if frame is not None:
            frame.release()
        raise
    finally:
        ctx.kernel_release_capture_context_atomic(context)


def _release_frames(frames):
    for frame in frames:
        if frame is not None:
            frame.release()


async def _frozen_i(ctx, context):
    token = await ctx.kernel_world_lock_acquire_async(5.0)
    main = None
    try:
        # Исполнительная фаза мирового лока синхронно ждёт ответы каналов. В потоке лупа её вести нельзя.
        tail, main = await run_blocking_acquire(context.capture_i_frame, token, release=_release_frames,
                                                sanity=state.alive, release_sanity=lambda: ctx.is_alive)
        if tail is not None:
            tail.release()
        _, complete, missing = fr.parse_header(main.records[0]).coherence
        if not complete:
            raise InstantSourceError(f'не получены кадры миров: {", ".join(missing)}')
        return main
    except BaseException:
        if main is not None:
            main.release()
        raise
    finally:
        try:
            await ctx.kernel_world_lock_release_async(token)
        except BaseException:
            if main is not None:
                main.release()
            raise
