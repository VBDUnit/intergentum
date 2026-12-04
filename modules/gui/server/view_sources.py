# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Источники просмотрщиков: чанк из кадров окна или файл из окна файлов (решение владельца 03.11: просмотрщик модуля
открывает и вложение в ленте, и файл слева вверху; ТЗ себе — `ТЗ_СЕБЕ_просмотрщики_чанки_и_файлы`).

Просмотрщик во фронтенде просит у gui «дай содержимое источника X» или «отрисуй его» (`viewers.py`, запись
`VIEWER_CALL`, третье поле — источник); из кадров трансляции он ничего не берёт. Источник — строка:
- **id чанка** — бинарный чанк из кадров этого окна (`broadcaster.chunk_by_id`);
- **знак файла** `file_<hex>` — файл, который окно открыло намерением `view_file_open`.

- **`view_file_open { id }`** (Т) — номер записи дерева → путь (`files_tree.entry_path`, функция модуля файлов) → тул
  модуля файлов `read_binary_file` лентой GUI-активности, по правам окна (большой файл модуль файлов отдаёт чанком-
  ссылкой на файл, без копии) → знак → `{source, viewer, type, size}` (`viewer` — запись реестра просмотрщиков по
  подсказке типа чанка; нет просмотрщика — `None`).
- **`view_file_close { source }`** (Ф) — окно закрыло просмотр: знак и чанк отпускаются.

Знак — только для сессии, которой выдан; сессия ушла — знаки её подметаются тактом трансляции. Держимых на сессию не
больше `[viewer].open_files_max`: сверх — отпускается самый давний. Файл поменялся, пока открыт, — чтение чанка-ссылки
откажет ошибкой блока (`BlockError`): труба отвечает 409 `changed`, окно открывает файл заново (новый знак — и кеш
ответов не отдаст старых страниц)."""
from functools import partial

from kernel.modules import FUNCTION_ASYNC
from sync.atomic import Atomic
from sync.async_floor import AsyncLock
from sync.collections_concurrent import ConcurrentDict

from kernel.entities.chunks import BinaryChunk
from kernel.entities.identifiers import ChunkId
from kernel.serialization.errors import SerializationError
from kernel.snapshots.model import SnapshotError

from modules.gui import state
from modules.gui.public import viewers as registry
from modules.gui.server import auth, files_tree
from modules.gui.server.calls import DONE, REFUSED
from modules.gui.server.commands import FUNCTION, TOOL, Refused

PREFIX = 'file_'
ARCHIVE_PREFIX = 'archive:'
#: Число выданных чанков позиции, на которые GUI держит собственную ссылку.
ARCHIVE_CHUNKS = 128
READ_BINARY_TOOL = 'read_binary_file'
FILE_KINDS = ('f', 'l')
COMPANION_PLAN = 'companion_file_plan'


class Opened:
    __slots__ = ('session_id', 'chunk', 'entry_id', 'path', 'seq')

    def __init__(self, session_id, chunk, entry_id, path, seq):
        self.session_id = session_id
        self.chunk = chunk
        self.entry_id = entry_id
        self.path = path
        self.seq = seq


class ArchivePosition:
    def __init__(self):
        self.lock = AsyncLock(name='gui-archive-attachment-position')
        self.reader = None
        self.chunks = {}


class ViewSources:
    def __init__(self, ctx, server, tool_intents):
        self._ctx = ctx
        self._server = server
        self._tools = tool_intents
        #: знак → `Opened`.
        self._files = ConcurrentDict(name='gui-view-files')
        self._seq = Atomic(0)
        self._archive = ConcurrentDict(name='gui-archive-attachment-positions')

    def register(self, commands):
        commands.add('view_file_open', TOOL, self.open_file)
        commands.add('view_file_close', FUNCTION, self.close_file)

    # --- источник для трубы ---

    def chunk(self, source, session_id):
        """Источник → бинарный чанк или `None` (неизвестен, чужой сессии, отпущен, чанк умер)."""
        if not isinstance(source, str) or not source:
            return None
        if source.startswith(PREFIX):
            found, opened = self._files.try_get(source)
            return opened.chunk if found and opened.session_id == session_id else None
        if self._server.windows.has_view(session_id):
            return None
        return self._server.broadcaster.chunk_by_id(source)

    def companion_files(self, source, session_id):
        """Способ запросить файлы рядом с этим живым источником. У вложений и записей его нет."""
        found, opened = self._files.try_get(source)
        if not found or opened.session_id != session_id:
            return None
        return partial(self._companion_files, source, opened)

    def _still_open(self, source, opened):
        if self._files.try_get(source)[1] is not opened:
            return False
        entry = files_tree.entry_path(self._ctx, opened.entry_id)
        return entry is not None and entry['path'] == opened.path

    async def _companion_files(self, source, opened, suffix, names, max_size):
        ctx, module = self._ctx, files_tree.FILES
        if not self._still_open(source, opened) or not any(
            item.name == COMPANION_PLAN and item.function_class == FUNCTION_ASYNC
            for item in ctx.kernel_get_module_public_functions_atomic(module)
        ):
            return {}
        plan = await ctx.kernel_call_module_function_async(module, COMPANION_PLAN, opened.path, suffix, names, max_size)
        return {name: (size, partial(self._read_companion, source, opened, path, size))
                for name, (path, size) in plan.items()}

    async def _read_companion(self, source, opened, path, size):
        if not self._still_open(source, opened):
            return None
        outcome = await self._server.calls.run(READ_BINARY_TOOL, (('path', path),))
        if outcome.status != DONE or not self._still_open(source, opened):
            return None
        return next((chunk for chunk in outcome.chunks if isinstance(chunk, BinaryChunk) and chunk.size == size), None)

    def _archive_view(self, key):
        session, revision, intent, _ = key
        return self._server.windows.attachment_view(session, revision, intent)

    async def chunk_async(self, source, session):
        if not isinstance(source, str) or not source.startswith(ARCHIVE_PREFIX):
            return self.chunk(source, session)
        try:
            revision, intent, value = source[len(ARCHIVE_PREFIX):].split(':', 2)
            identifier = ChunkId(value)
            revision, intent = int(revision), int(intent)
        except ValueError:
            return None
        windows = self._server.windows
        view = windows.attachment_view(session, revision, intent)
        if view is None:
            return None
        key = session, revision, intent, id(view.archive_frames)
        position = self._archive.get_or_add(key, ArchivePosition)
        async with position.lock.held(self._server.is_alive):
            if not self._current_archive(key):
                return None
            if identifier in position.chunks:
                chunk = position.chunks.pop(identifier)
                position.chunks[identifier] = chunk
                return chunk

            async def read_body(world, token, offset, size):
                # Показанное зеркало пока разворачивает только линию корневого мира.
                if world:
                    return None
                return await windows.attachment_window(session, view, token, offset, size)

            try:
                if position.reader is None:
                    first, *tail = view.archive_frames
                    position.reader = await self._ctx.kernel_open_snapshot_read_async(first, tail, read_body=read_body)
                result = (await position.reader.get_chunks_async((identifier,), world=()))[identifier]
            except (SnapshotError, SerializationError):
                return None
            if not self._current_archive(key):
                return None
            chunk = result.chunk
            if not isinstance(chunk, BinaryChunk):
                return None
            position.chunks[identifier] = chunk
            if len(position.chunks) > ARCHIVE_CHUNKS:
                del position.chunks[next(iter(position.chunks))]
            return chunk

    def _current_archive(self, key):
        view = self._archive_view(key)
        return view is not None and id(view.archive_frames) == key[3]

    def current(self, source, session, chunk):
        if source.startswith(ARCHIVE_PREFIX):
            revision, intent, value = source[len(ARCHIVE_PREFIX):].split(':', 2)
            revision, intent = int(revision), int(intent)
            view = self._server.windows.attachment_view(session, revision, intent)
            if view is None:
                return False
            key = session, revision, intent, id(view.archive_frames)
            position = self._archive.try_get(key)[1]
            cached = position.chunks.get(ChunkId(value)) if position is not None else None
            return cached is chunk
        return self.chunk(source, session) is chunk

    async def _close_archive(self, position):
        async with position.lock.held(self._server.is_alive):
            if position.reader is not None:
                await position.reader.close_async()
                position.reader = None
            position.chunks.clear()

    # --- двери файла ---

    async def open_file(self, args, command):
        entry_id = args.get('id')
        if not isinstance(entry_id, int) or isinstance(entry_id, bool):
            raise Refused('bad_command', 'id — номер записи дерева')
        found = files_tree.entry_path(self._ctx, entry_id)
        if found is None:
            raise Refused('not_found')
        if found.get('kind') not in FILE_KINDS:
            raise Refused('not_file')
        path, session = found['path'], command.session

        async def run():
            outcome = await self._server.calls.run(READ_BINARY_TOOL, (('path', path),))
            if outcome.status != DONE:
                return outcome.status, outcome.reason, outcome.text, None
            chunk = next((item for item in outcome.chunks if isinstance(item, BinaryChunk)), None)
            if chunk is None:
                return REFUSED, 'refused', outcome.text, None
            token = PREFIX + auth.random_hex(self._ctx, 16)
            self._files.set(token, Opened(session.id, chunk, entry_id, path, self._seq.increment()))
            self._limit(session.id)
            hint = chunk.type_hint
            viewer = registry.registry_value().get(self._ctx.kernel_normalize_type_hint_atomic(hint)) if hint else None
            return DONE, None, None, {'source': token, 'viewer': viewer, 'type': hint, 'size': chunk.size}

        return self._tools._accept(command, run)

    async def close_file(self, args, command):
        source = args.get('source')
        found, opened = self._files.try_get(source) if isinstance(source, str) else (False, None)
        if found and opened.session_id == command.session.id:
            self._files.try_remove(source)
        return {}

    # --- уборка ---

    def _limit(self, session_id):
        """Сверх `[viewer].open_files_max` на сессию — отпустить самые давние."""
        mine = sorted(((opened.seq, token) for token, opened in self._files.snapshot()
                       if opened.session_id == session_id))
        for _seq, token in mine[:max(0, len(mine) - state.SETTINGS.viewer.open_files_max)]:
            self._files.try_remove(token)

    def sweep(self):
        """Такт трансляции: знаки ушедших сессий — отпустить."""
        for key in self._archive.keys_snapshot():
            if not self._current_archive(key):
                found, position = self._archive.try_remove(key)
                if found:
                    self._server.spawn(self._close_archive(position), 'gui-close-archive-reader')
        if self._files.size() == 0:
            return
        sessions = self._server.broadcaster.sessions
        for token, opened in self._files.snapshot():
            if not sessions.contains(opened.session_id):
                self._files.try_remove(token)
