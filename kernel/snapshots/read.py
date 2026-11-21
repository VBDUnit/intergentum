# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Выборочное чтение записанных лент. Индекс хранит записи, а не сущности живого мира."""
import contextvars
from dataclasses import dataclass

from kernel.action_context import FRAME_MODULE_FUNCTION, ActionFrame, current_module, frame_scope
from kernel.atomic import GATE_ASYNC, assert_allowed_here
from kernel.blocks import BlockError, BlockSourceError, policy
from kernel.entities.activity import ROOM
from kernel.entities.chunks import BinaryChunk, TextChunk
from kernel.entities.identifiers import ChunkId, RoomId
from kernel.entities.meta import CARRIER_CHUNK
from kernel.serialization.record import Record
from kernel.serialization.structural.context import DetachedUnpackContext, KernelUnpackContext
from kernel.serialization.structural.registry import DanglingBodyError, StructureError
from kernel.snapshots import records as fr
from kernel.snapshots.materialize import TAIL_MESSAGE_LABELS, _frame_bytes, _parse_frame
from kernel.snapshots.model import FRAME_I, FRAME_P, SnapshotChainError, SnapshotError, SnapshotReferenceError
from kernel.tasks import awaited_task_handle, schedule_kernel_task
from sync.base import running_loop_or_none
from sync.threads import run_blocking

_CHUNK_LABELS = frozenset((fr.LABEL_TEXT_CHUNK, fr.LABEL_BINARY_CHUNK_INLINE, fr.LABEL_BINARY_CHUNK_BODY_REF,
                           fr.LABEL_BINARY_CHUNK_FILE))


@dataclass(frozen=True, slots=True)
class SnapshotChunkResult:
    """Исход по одному ID: found, absent, unavailable либо ambiguous. Мир — путь из ID комнат, корень — ()."""

    status: str
    chunk: TextChunk | BinaryChunk | None = None
    reason: str | None = None
    worlds: tuple = ()


@dataclass(slots=True, eq=False)
class _Chunk:
    record: Record
    bodies: DetachedUnpackContext
    additions: list | None = None

    def final_record(self):
        if self.additions is None:
            return self.record
        version, identifier, hint, extension, text, meta = self.record.fields
        return Record(fr.LABEL_TEXT_CHUNK, (version, identifier, hint, extension,
                                            ''.join((text, *self.additions)), meta))

    def body_token(self):
        return self.bodies.body_token(self.record.fields[5]) if self.record.label == fr.LABEL_BINARY_CHUNK_BODY_REF else None

    def signature(self):
        record = self.final_record()
        if record.label != fr.LABEL_BINARY_CHUNK_BODY_REF:
            return record
        *head, number, meta = record.fields
        token = self.body_token()
        if token is None:
            try:
                body = self.bodies.body(number, record.fields[1])
            except DanglingBodyError:
                body = None
            return record.label, head, body, meta
        return record.label, head, token, meta


def _source(header):
    return header.world, header.pid, header.epoch, header.context_id


class _RecordedWorld:
    """Одна линия I/P. Вхождения одного ID могут разойтись, например при дописывании текста в одной ленте."""

    def __init__(self, header):
        if header.kind != FRAME_I or header.base is not None or type(header.number) is not int:
            raise SnapshotChainError('линия снимка начинается с I-кадра без базы')
        self.header = header
        self.number = header.number
        self.feeds = {}
        self.chunks = {}
        self.shells = set()
        self.children = {}
        self.orphans = set()
        self.removed_rooms = set()
        self.embedded = {}

    def apply_initial(self, records):
        self._apply(records, FRAME_I)

    def apply_next(self, header, records):
        if header is not None:
            if (header.kind != FRAME_P or _source(header) != _source(self.header)
                    or header.selection != self.header.selection
                    or header.base != self.number or header.number != self.number + 1):
                raise SnapshotChainError(f'кадр {header.kind} №{header.number} не продолжает линию после №{self.number}')
        self.number += 1
        self._apply(records, FRAME_P)

    def _apply(self, records, kind):
        bodies = DetachedUnpackContext()
        for record in records:
            if not isinstance(record, Record):
                continue
            label, fields = record.label, record.fields
            if label == fr.LABEL_BODY:
                bodies.feed_body_non_atomic(record)
                number = fields[1]
                token = bodies.body_token(number)
                form, payload = bodies.body(number, 'снимок')
                if token is not None and form == fr.BODY_PAYLOAD_BYTES:
                    prior = self.embedded.setdefault(token, payload)
                    if prior != payload:
                        raise SnapshotReferenceError(f'знак {token!r} соответствует разным телам в одном мире')
            elif label == fr.LABEL_CHILD_FRAME:
                self._apply_child(record)
            elif kind == FRAME_I and label == fr.LABEL_ACTIVITY:
                self._add_feed(record, bodies)
            elif kind == FRAME_P:
                self._apply_change(record, bodies)

    def _apply_child(self, record):
        _, room, kind, _, _, _ = record.fields
        if room in self.removed_rooms:
            return
        if kind == FRAME_I:
            self.children[room] = [record]
            self.orphans.discard(room)
        elif kind != FRAME_P:
            raise SnapshotChainError(f'комната {room}: неизвестный вид вложенного кадра {kind!r}')
        elif room in self.children:
            self.children[room].append(record)
        else:
            self.orphans.add(room)

    @staticmethod
    def _read_child_frame(record):
        _, room, kind, number, base, data = record.fields
        header, records = _parse_frame(data, f'кадр комнаты {room}')
        if header is None:
            if kind != FRAME_P or type(base) is not int or number != base + 1:
                raise SnapshotChainError(f'комната {room}: неверный заголовок пустого P')
        elif (kind, number, base) != (header.kind, header.number, header.base):
            raise SnapshotChainError(f'комната {room}: заголовки вложенного кадра расходятся')
        return header, records

    def _attach(self, record, bodies):
        if not isinstance(record, Record) or record.label not in _CHUNK_LABELS:
            raise SnapshotReferenceError('в ленте ожидалась структурная запись чанка')
        identifier = record.fields[1]
        entry = _Chunk(record, bodies)
        if identifier is not None:
            self.chunks.setdefault(identifier, {})[entry] = None
        return entry

    def _detach(self, entries):
        for entry in entries:
            identifier = entry.record.fields[1]
            if identifier is not None:
                occurrences = self.chunks[identifier]
                del occurrences[entry]
                if not occurrences:
                    del self.chunks[identifier]

    def _put_message(self, messages, message, bodies):
        identifier = message.fields[1]
        entries = [self._attach(record, bodies) for record in fr.message_chunks(message)]
        if identifier is not None:
            self._detach(messages.get(identifier, ()))
        else:
            # У сообщения со скрытым ID всё равно могут быть адресуемые чанки.
            identifier = object()
        messages[identifier] = entries

    def _add_feed(self, activity, bodies):
        identifier = activity.fields[1]
        self.removed_rooms.discard(identifier)
        if fr.activity_shell_state(activity) is not None:
            self.shells.add(identifier)
        feed = fr.activity_feed(activity)
        if feed is None:
            return
        messages = self.feeds.setdefault(identifier, {})
        for message in fr.feed_messages(feed):
            self._put_message(messages, message, bodies)

    def _apply_change(self, record, bodies):
        label, fields = record.label, record.fields
        if label == fr.LABEL_ACTIVITY_CREATED:
            self._add_feed(fr.activity_of(record), bodies)
        elif label == fr.LABEL_ACTIVITY_REMOVED:
            identifier = fields[1]
            for entries in self.feeds.pop(identifier, {}).values():
                self._detach(entries)
            self.shells.discard(identifier)
            self.children.pop(identifier, None)
            self.orphans.discard(identifier)
            if fields[2] == ROOM:
                self.removed_rooms.add(identifier)
        elif label in TAIL_MESSAGE_LABELS:
            self._apply_message(record, bodies)
        elif label in (fr.LABEL_META_SET, fr.LABEL_META_DELETED) and fields[1] == CARRIER_CHUNK:
            for entry in self.chunks.get(fields[2], ()):
                self._update_meta(entry, fields[3:6], fields[6:])

    @staticmethod
    def _update_meta(entry, key, value):
        record = entry.record
        pairs = {pair[:3]: pair for pair in fr.meta_pairs(record.fields[-1])}
        if value:
            pairs[key] = (*key, value[0])
        else:
            pairs.pop(key, None)
        entry.record = Record(record.label, (*record.fields[:-1], fr.meta_record(pairs.values())))

    def _apply_message(self, record, bodies):
        label, fields = record.label, record.fields
        messages = self.feeds.get(fields[1])
        if messages is None:
            return                          # запись не относится к доступной ленте
        if label in (fr.LABEL_MESSAGE_ADDED, fr.LABEL_MESSAGE_INSERTED, fr.LABEL_MESSAGE_CHANGED):
            self._put_message(messages, fr.message_of(record), bodies)
        elif label == fr.LABEL_MESSAGE_REMOVED:
            self._detach(messages.pop(fields[2], ()))
        elif label == fr.LABEL_MESSAGE_APPENDED:
            entries = messages.get(fields[2])
            if entries is not None:
                entries.extend(self._attach(chunk, bodies) for chunk in fr.appended_chunks(record))
        else:
            entries = messages.get(fields[2])
            if entries is None:
                return
            position, identifier, addition = fields[3:6]
            if not 0 <= position < len(entries) or entries[position].record.label != fr.LABEL_TEXT_CHUNK:
                raise SnapshotReferenceError(f'сообщение {fields[2]}: дописывание вне текстового чанка')
            previous = entries[position]
            version, _, hint, extension, content, meta = previous.record.fields
            edited = Record(fr.LABEL_TEXT_CHUNK, (version, identifier, hint, extension, content, meta))
            entry = entries[position] = self._attach(edited, previous.bodies)
            entry.additions = [] if previous.additions is None else previous.additions
            entry.additions.append(addition)
            self._detach((previous,))
            entries.extend(self._attach(chunk, bodies) for chunk in fr.extended_chunks(record))

    def collect(self, path, index, missing):
        for identifier, entries in self.chunks.items():
            first, *others = entries
            if others:
                signature = first.signature()
                if any(entry.signature() != signature for entry in others):
                    first = None
            index.setdefault(identifier, {})[path] = (first, self.embedded)
        for room in (self.shells | self.orphans) - self.children.keys():
            missing.add((*path, room))
        for room, (initial, *tail) in self.children.items():
            header, records = self._read_child_frame(initial)
            child = _RecordedWorld(header)
            child.apply_initial(records)
            for frame in tail:
                header, records = self._read_child_frame(frame)
                _, _, _, number, base, _ = frame.fields
                if base != child.number:
                    raise SnapshotChainError(f'комната {room}: кадр №{number} продолжает №{base} вместо №{child.number}')
                child.apply_next(header, records)
            child.collect((*path, room), index, missing)


class _ChunkUnpack(KernelUnpackContext):
    """Та же распаковка сущности и её меты, что при загрузке, с источником тела из записи."""

    def __init__(self, kernel, entry, embedded, sources, world, read_body):
        super().__init__(kernel)
        self._table = entry.bodies
        self._token = entry.body_token()
        self._embedded = embedded
        self._sources = sources
        self._world = world
        self._read_body = read_body

    def body(self, number, chunk_name):
        return self._table.body(number, chunk_name)

    async def _binary_async(self, token, size, hint, extension, identifier, *, path, stamp, hashes, window, head=None):
        if token is None:
            token = identifier.value
        source = self._embedded.get(token)
        if source is None:
            source = self._sources.get((self._world, token))
        if source is None and self._read_body is not None:
            read_body, world = self._read_body, self._world

            async def read_exact(offset, length):
                data = await read_body(world, token, offset, length)
                if not isinstance(data, bytes) or len(data) != length:
                    raise BlockSourceError(f'неполное окно тела {token!r} на {offset}+{length}')
                if head and offset < len(head) and not data.startswith(head[offset:offset + length]):
                    raise BlockSourceError(f'шапка тела {token!r} не совпала с кадром')
                return data

            if hashes is not None and (not isinstance(hashes, tuple) or type(window) is not int
                                       or not 0 < window <= self.kernel.settings.block_max_read_bytes or
                                       len(hashes) != (size + window - 1) // window):
                raise BlockSourceError(f'некорректная таблица хешей тела {token!r}')

            async def fetch(offset, length):
                if hashes is None or not length:
                    return await read_exact(offset, length)
                end = offset + length
                result = bytearray()
                for index in range(offset // window, (end - 1) // window + 1):
                    start = index * window
                    data = await read_exact(start, min(window, size - start))
                    if policy.crc_of(data) != hashes[index]:
                        raise BlockSourceError(f'хеш окна {index} тела {token!r} не совпал с кадром')
                    result.extend(data[max(0, offset - start):end - start])
                return bytes(result)

            if not size:
                await read_exact(0, 0)
            return await self.kernel.activities.kernel_create_binary_chunk_from_remote_async(
                size, None, fetch, name=token, type_hint=hint, extension=extension, identifier=identifier)
        if source is None:
            raise BlockSourceError(f'тело {token!r} отсутствует в кадрах и в переданных источниках')
        if isinstance(source, bytes):
            if len(source) != size or (head is not None and not source.startswith(head)):
                raise BlockSourceError(f'тело {token!r} не совпадает с описанием в кадре')
            if hashes is not None and (type(window) is not int or window <= 0 or policy.crc_table(source, window) != hashes):
                raise BlockSourceError(f'тело {token!r} не совпадает с таблицей хешей в кадре')
            return self.make_binary_from_bytes(source, hint, extension, identifier)
        return await self.kernel.activities.create_binary_chunk_from_file_version_async(
            source, size, type_hint=hint, extension=extension, identifier=identifier, recorded_path=path,
            recorded_stamp=stamp, hashes=hashes, hash_chunk_size=window, head=head)

    async def make_binary_deferred_async(self, deferred, hint, extension, identifier, name):
        if self._token is not None and self._token != deferred.token:
            raise StructureError(f'чанк {name}: знаки отложенного тела расходятся')
        return await self._binary_async(deferred.token, deferred.size, hint, extension, identifier,
                                        path=deferred.path, stamp=deferred.fingerprint, hashes=deferred.hashes,
                                        window=deferred.hash_chunk_size, head=deferred.head)

    async def make_binary_from_file_async(self, reference, hint, extension, identifier, name):
        return await self._binary_async(self._token, reference.size, hint, extension, identifier,
                                        path=reference.path, stamp=(reference.size, reference.mtime_ns),
                                        hashes=reference.hashes, window=reference.hash_chunk_size)


def _world_path(world):
    if not isinstance(world, tuple):
        raise TypeError('путь записанного мира — кортеж ID комнат')
    return tuple(str(room if isinstance(room, RoomId) else RoomId(room)) for room in world)


def _body_sources(bodies):
    sources = {}
    for key, value in ({} if bodies is None else bodies).items():
        world, token = ((), key) if isinstance(key, str) else key
        if not isinstance(token, str) or not isinstance(value, (str, bytes, bytearray, memoryview)):
            raise TypeError('источник тела — знак или (путь мира, знак), значение — байты либо путь файла')
        sources[_world_path(world), token] = value if isinstance(value, str) else bytes(value)
    return sources


class SnapshotRead:
    """Разобранный снимок для запросов из цикла, в котором открыт. Закрывается через async with или close_async."""

    def __init__(self, kernel, index, sources, missing, selection, owner, read_body):
        self._kernel = kernel
        self._loop = running_loop_or_none()
        self._owner = owner
        self._index = index
        self._sources = sources
        self._read_body = read_body
        self._pending = {}
        self._incomplete_worlds = frozenset(missing)
        self._selection = selection

    @property
    def incomplete_worlds(self):
        """Пути известных дочерних миров без базового кадра."""
        return self._incomplete_worlds

    @property
    def selection(self):
        """Ограничение комнат из заголовка корневого кадра либо None."""
        return self._selection

    def _check_loop(self):
        assert_allowed_here(GATE_ASYNC)
        if running_loop_or_none() is not self._loop:
            raise SnapshotError('снимок читается и закрывается в цикле, в котором он был открыт')

    def _check_owner(self):
        self._check_loop()
        if self._owner is not None:
            self._owner._check_alive()
            caller = current_module()
            if caller is not None and caller != self._owner.module_name:
                raise PermissionError('снимок открыт другим модулем')

    async def __aenter__(self):
        self._check_owner()
        if self._index is None:
            raise SnapshotError('чтение снимка уже закрыто')
        return self

    async def __aexit__(self, *_exc):
        await self.close_async()

    async def get_chunks_async(self, chunk_ids, *, world=None):
        """Результаты обо всех запрошенных ID. Строки и ChunkId допустимы и сохраняются ключами ответа."""
        self._check_owner()
        if self._index is None:
            raise SnapshotError('чтение снимка уже закрыто')
        world = None if world is None else _world_path(world)
        ids = {key: str(key if isinstance(key, ChunkId) else ChunkId(key)) for key in chunk_ids}
        task = awaited_task_handle('snapshots.get_chunks')
        self._pending[task] = False
        try:
            if self._owner is None:
                context = contextvars.copy_context()
            else:
                with frame_scope(ActionFrame(kind=FRAME_MODULE_FUNCTION, module=self._owner.module_name)):
                    context = contextvars.copy_context()
            schedule_kernel_task(task, self._get_chunks_async, (ids, world), self._loop, context)
            return await task.result_async(self._kernel.is_alive)
        finally:
            try:
                if task.task is not None and not task.is_done():
                    self._cancel(task)
                    await task.join_async(self._kernel.is_alive)
            finally:
                if task.task is None or task.is_done():
                    self._pending.pop(task, None)

    def _cancel(self, task):
        if not self._pending[task]:
            self._pending[task] = True
            task.cancel()

    async def close_async(self):
        self._check_loop()
        self._index = self._sources = self._read_body = None
        pending = tuple(self._pending)
        for task in pending:
            self._cancel(task)
        for task in pending:
            await task.join_async(self._kernel.is_alive)
            self._pending.pop(task, None)

    async def _get_chunks_async(self, ids, world):
        index, sources, read_body = self._index, self._sources, self._read_body
        results = {}
        for key, identifier in ids.items():
            matches = index.get(identifier, {})
            worlds = tuple(matches) if world is None else ((world,) if world in matches else ())
            if not worlds:
                results[key] = SnapshotChunkResult('absent')
            elif len(worlds) > 1:
                results[key] = SnapshotChunkResult('ambiguous', worlds=worlds)
            else:
                path = worlds[0]
                entry, embedded = matches[path]
                if entry is None:
                    results[key] = SnapshotChunkResult('ambiguous', reason='разные записи чанка в одном мире', worlds=worlds)
                    continue
                context = _ChunkUnpack(self._kernel, entry, embedded, sources, path, read_body)
                try:
                    chunk = await context.unpack_async(entry.final_record())
                except (BlockError, OSError, StructureError) as error:
                    results[key] = SnapshotChunkResult('unavailable', reason=str(error), worlds=worlds)
                else:
                    results[key] = SnapshotChunkResult('found', chunk=chunk, worlds=worlds)
        return results


def _build_index(i_data, p_data):
    header, records = _parse_frame(i_data, 'I-кадр')
    if header is None:
        raise SnapshotChainError('цепочка кадров начинается с I-кадра, получен вырожденный P')
    root = _RecordedWorld(header)
    root.apply_initial(records)
    for number, data in enumerate(p_data, 1):
        root.apply_next(*_parse_frame(data, f'кадр хвоста №{number}'))
    index, missing = {}, set()
    root.collect((), index, missing)
    return index, missing, header.selection


async def open_snapshot_read_async(kernel, i_frame, p_frames, bodies, owner, *, read_body=None):
    assert_allowed_here(GATE_ASYNC)
    i_data = _frame_bytes(i_frame, 'I-кадр')
    p_data = tuple(_frame_bytes(frame, f'кадр хвоста №{number}') for number, frame in enumerate(p_frames, 1))
    sources = _body_sources(bodies)
    if read_body is not None and not callable(read_body):
        raise TypeError('источник окон тела — асинхронная функция')
    reader = read_body
    if reader is not None and owner is not None:
        async def read_body(world, token, offset, size):
            owner._check_alive()
            with frame_scope(ActionFrame(kind=FRAME_MODULE_FUNCTION, module=owner.module_name)):
                return await reader(world, token, offset, size)
    index, missing, selection = await run_blocking(_build_index, i_data, p_data, sanity=kernel.is_alive)
    return SnapshotRead(kernel, index, sources, missing, selection, owner, read_body)
