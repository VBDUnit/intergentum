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
from sync.atomic import Atomic
from sync.collections_concurrent import ConcurrentDict

from kernel.entities.chunks import BinaryChunk

from modules.gui import state
from modules.gui.public import viewers as registry
from modules.gui.server import auth, files_tree
from modules.gui.server.calls import DONE, REFUSED
from modules.gui.server.commands import FUNCTION, TOOL, Refused

PREFIX = 'file_'
READ_BINARY_TOOL = 'read_binary_file'
FILE_KINDS = ('f', 'l')


class Opened:
    __slots__ = ('session_id', 'chunk', 'entry_id', 'seq')

    def __init__(self, session_id, chunk, entry_id, seq):
        self.session_id = session_id
        self.chunk = chunk
        self.entry_id = entry_id
        self.seq = seq


class ViewSources:
    def __init__(self, ctx, server, tool_intents):
        self._ctx = ctx
        self._server = server
        self._tools = tool_intents
        #: знак → `Opened`.
        self._files = ConcurrentDict(name='gui-view-files')
        self._seq = Atomic(0)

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
        return self._server.broadcaster.chunk_by_id(source)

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
            self._files.set(token, Opened(session.id, chunk, entry_id, self._seq.increment()))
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
        if self._files.size() == 0:
            return
        sessions = self._server.broadcaster.sessions
        for token, opened in self._files.snapshot():
            if not sessions.contains(opened.session_id):
                self._files.try_remove(token)
