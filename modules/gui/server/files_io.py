# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Файлы в окне: просмотр, правка, полное содержимое папки (арх gui «Команды», «Редактор текстовых файлов»; письмо
модулю файлов 30.10; `protocol.md`).

Файлов модуль gui не трогает: каждое действие — вызов тула модуля файлов лентой своей GUI-активности от имени
человека (права GUI-активности на эти тулы кладёт модуль файлов: `.gui/rights/files.yaml`), ответ — данными
(`format = yaml`, конвенция `044` §7в). Окно знает файлы по номерам записей дерева из кадров; путь, который примут тулы,
даёт модуль файлов (`files_tree.entry_path` — его публичная функция). Все четыре — команды-тулы: приём сразу, итог —
уведомлением `command_result`.

- **`fs_read_text { id, limit }`** → `read_file(path, mode=text, max_len, format=yaml)` → `{text, encoding, newline, bom, mtime,
  size, expect, truncated}`; не текст — отказ `not_text` (окно покажет файл двоичным).
- **`fs_write_text { id, text | upload, expect }`** → `write_file(path, text | content, expect, format=yaml)` →
  `{mtime, size, expect}`; штамп не совпал — `changed` со свежими `{mtime, size, expect}` в значении. Большой текст —
  чанком из мешка загрузок (аргумент `content`).
- **`fs_list { id }`** → `list_dir(path, max_entries)` (`format=yaml`, один уровень) → `{entries, total}`; запись —
  кортеж той же формы, что запись дерева в кадре: `[id, родитель, вид, имя, размер, создан (мкс), изменён (мкс),
  флаги]`. Строка без номера записи дерева (модель её ещё не держит) отдаётся с `id = None`: окно её показывает, но не
  открывает.
- **`fs_read { id, offset, limit }`** → `read_binary_file(path)` → чанк файла в ответе тула; окну — кусок `{size, hint,
  bytes}`. Первый кусок (`offset = 0`) — всегда свежим вызовом тула; следующие — из того же чанка (держится, пока
  окно дочитывает: несколько последних файлов), без нового вызова на каждый кусок. Просмотрщику модуля файл даёт не
  это намерение, а `view_file_open` (`view_sources.py`).

Отказ тула данными (`{refused: текст}`) — `refused` с его текстом; отказ распознавателя — `denied`; записи дерева
нет — `not_found`; не тот вид записи — `not_file` / `not_dir`."""
import datetime

from kernel.entities.chunks import BinaryChunk
from sync.atomic import Atomic
from sync.collections_concurrent import ConcurrentDict

from modules.gui.server import files_tree
from modules.gui.server.calls import DONE, REFUSED
from modules.gui.server.channel import notice
from modules.gui.server.commands import TOOL, Refused

READ_TEXT_TOOL = 'read_file'
WRITE_TEXT_TOOL = 'write_file'
LIST_TOOL = 'list_dir'
#: Окну — полное содержимое папки: потолок записей — верх диапазона `[tools].tree_max_entries` модуля файлов.
LIST_ALL = '1000000'
READ_BINARY_TOOL = 'read_binary_file'
YAML = 'yaml'
DIR_KINDS = ('d', 'w', 'v')
#: Кусок `fs_read` — не больше 1 МиБ (окно просит по 256 КиБ).
READ_MAX = 1 << 20
#: Сколько последних чанков `fs_read` держать для дочитывания.
READ_KEEP = 8
#: Флаги записи дерева (как в кадре; `files/files-state.js`).
FLAG_HIDDEN, FLAG_READONLY, FLAG_SEALED = 1, 2, 8


def micros(moment):
    """Время ответа данными (ISO до секунд; `?` — неизвестно) → микросекунды эпохи, как в записи дерева, или `None`."""
    if not isinstance(moment, str) or moment in ('', '?'):
        return None
    try:
        return int(datetime.datetime.fromisoformat(moment).timestamp() * 1_000_000)
    except ValueError:
        return None


def row_tuple(row, parent_id):
    """Строка ответа листинга данными → кортеж записи дерева. Номера записи нет (модель дерева модуля файлов о файле
    ещё не знает) — первым полем `None`: окно показывает строку, но не открывает её (письмо сессии модуля файлов 04.11)."""
    entry_id = row.get('id')
    if not isinstance(entry_id, int) or isinstance(entry_id, bool):
        entry_id = None
    flags = (FLAG_HIDDEN if row.get('hidden') else 0) | (FLAG_READONLY if row.get('readonly') else 0) \
        | (FLAG_SEALED if row.get('sealed') else 0)
    size = row.get('size') if isinstance(row.get('size'), int) else 0
    return [entry_id, parent_id, str(row.get('kind') or 'f'), str(row.get('name') or ''), size,
            micros(row.get('created')), micros(row.get('modified')), flags]


def text_reply(data):
    """Ответ `read_file` данными → значение `fs_read_text`."""
    return {'text': data.get('text') or '', 'encoding': data.get('encoding'), 'newline': data.get('newline'),
            'bom': bool(data.get('bom')), 'mtime': micros(data.get('modified')), 'size': data.get('size'),
            'expect': data.get('stamp'), 'truncated': bool(data.get('truncated'))}


def stamp_reply(data):
    """Ответ `write_file` данными (и отказ `changed`) → `{mtime, size, expect}`."""
    return {'mtime': micros(data.get('modified')), 'size': data.get('size'), 'expect': data.get('stamp')}


class FilesIoIntents:
    def __init__(self, ctx, server):
        self._ctx = ctx
        self._server = server
        #: id записи → (порядковый номер, чанк файла) — дочитывание кусками без нового вызова тула.
        self._reads = ConcurrentDict(name='gui-fs-reads')
        self._seq = Atomic(0)

    def register(self, commands):
        for name, handler in (('fs_read_text', self.read_text), ('fs_write_text', self.write_text),
                              ('fs_list', self.listing), ('fs_read', self.read)):
            commands.add(name, TOOL, handler)

    # --- общее ---

    def _path(self, args, kinds):
        """Номер записи → путь у модуля файлов; записи нет — `not_found`; не тот вид — `not_file` / `not_dir`."""
        entry_id = args.get('id')
        if not isinstance(entry_id, int) or isinstance(entry_id, bool):
            raise Refused('bad_command', 'id — номер записи дерева')
        found = files_tree.entry_path(self._ctx, entry_id)
        if found is None:
            raise Refused('not_found')
        if kinds is not None and found.get('kind') not in kinds:
            raise Refused('not_dir' if kinds == DIR_KINDS else 'not_file')
        return entry_id, found['path']

    def _accept(self, command, job):
        """Итог — личным уведомлением `command_result` в сессию-источник (как у прочих команд-тулов)."""
        async def run():
            try:
                status, reason, text, value = await job()
            except Refused as refusal:
                status, reason, text, value = REFUSED, refusal.reason, refusal.text, None
            payload = {'request': command.request_id, 'status': status, 'reason': reason, 'text': text, 'value': value}
            self._server.broadcaster.send_result(command.session, command.request_id,
                                                 notice(None, 'command_result', payload))
        self._server.spawn(run(), f'gui-command:{command.request_id}')
        return None

    async def _data(self, tool, arguments, chunks=()):
        """Вызов тула с ответом данными → `(данные, None)` или `(None, итог-отказ)`. Отказ тула данными —
        `(данные с refused, None)`: решает вызывающий."""
        outcome = await self._server.calls.run(tool, tuple(arguments) + (('format', YAML),), chunks)
        if outcome.status != DONE:
            return None, (outcome.status, outcome.reason, outcome.text, None)
        try:
            data = self._ctx.kernel_load_yaml_non_atomic(outcome.text)
        except ValueError:
            data = None
        if not isinstance(data, dict):
            return None, (REFUSED, 'refused', outcome.text, None)
        return data, None

    @staticmethod
    def _refused(data):
        return REFUSED, 'refused', str(data.get('refused')), None

    # --- текст ---

    async def read_text(self, args, command):
        _, path = self._path(args, ('f', 'l'))
        limit = args.get('limit')

        async def job():
            arguments = (('path', path), ('mode', 'text'))
            if isinstance(limit, int) and not isinstance(limit, bool) and limit > 0:
                arguments += (('max_len', str(limit)),)
            data, failed = await self._data(READ_TEXT_TOOL, arguments)
            if failed:
                return failed
            if 'refused' in data:
                if data.get('not_text'):
                    return REFUSED, 'not_text', str(data.get('refused')), None
                return self._refused(data)
            return DONE, None, None, text_reply(data)
        return self._accept(command, job)

    async def write_text(self, args, command):
        _, path = self._path(args, ('f', 'l'))
        text, upload, expect = args.get('text'), args.get('upload'), args.get('expect')
        if (text is None) == (upload is None) or (text is not None and not isinstance(text, str)):
            raise Refused('bad_command', 'ровно одно из text и upload')
        if expect is not None and not isinstance(expect, str):
            raise Refused('bad_command', 'expect — штамп из чтения')
        if upload is not None:
            self._server.uploads.check(upload, command.session)

        async def job():
            arguments = (('path', path),)
            chunks = ()
            if upload is not None:
                chunk = await self._server.uploads.take(upload, command.session)
                arguments += (('content', chunk.visible_name),)
                chunks = (chunk,)
            else:
                arguments += (('text', text),)
            if expect:
                arguments += (('expect', expect),)
            data, failed = await self._data(WRITE_TEXT_TOOL, arguments, chunks)
            if failed:
                return failed
            if 'refused' in data:
                if data.get('changed'):
                    return REFUSED, 'changed', str(data.get('refused')), stamp_reply(data)
                return self._refused(data)
            return DONE, None, None, stamp_reply(data)
        return self._accept(command, job)

    # --- папка ---

    async def listing(self, args, command):
        entry_id, path = self._path(args, DIR_KINDS)

        async def job():
            data, failed = await self._data(LIST_TOOL, (('path', path), ('max_entries', LIST_ALL),
                                                       ('max_files_per_folder', LIST_ALL),
                                                       ('max_folders_per_folder', LIST_ALL)))
            if failed:
                return failed
            if 'refused' in data:
                return self._refused(data)
            rows = [row for row in data.get('entries') or () if isinstance(row, dict)]
            entries = [row_tuple(row, entry_id) for row in rows]
            return DONE, None, None, {'entries': entries, 'total': len(rows)}
        return self._accept(command, job)

    # --- байты ---

    async def read(self, args, command):
        entry_id, path = self._path(args, ('f', 'l'))
        offset, limit = args.get('offset', 0), args.get('limit', READ_MAX)
        if not isinstance(offset, int) or isinstance(offset, bool) or offset < 0:
            raise Refused('bad_command', 'offset — неотрицательное число')
        if not isinstance(limit, int) or isinstance(limit, bool) or limit <= 0:
            raise Refused('bad_command', 'limit — положительное число')
        limit = min(limit, READ_MAX)

        async def job():
            chunk = self._kept(entry_id) if offset > 0 else None
            if chunk is None:
                outcome = await self._server.calls.run(READ_BINARY_TOOL, (('path', path),))
                if outcome.status != DONE:
                    return outcome.status, outcome.reason, outcome.text, None
                chunk = next((item for item in outcome.chunks if isinstance(item, BinaryChunk)), None)
                if chunk is None:
                    return REFUSED, 'refused', outcome.text, None
                self._keep(entry_id, chunk)
            size = chunk.size
            start = min(offset, size)
            data = bytes(await chunk.read_async(start, min(limit, size - start))) if start < size else b''
            return DONE, None, None, {'size': size, 'hint': chunk.type_hint, 'bytes': data}
        return self._accept(command, job)

    def _kept(self, entry_id):
        found, kept = self._reads.try_get(entry_id)
        return kept[1] if found else None

    def _keep(self, entry_id, chunk):
        self._reads.set(entry_id, (self._seq.increment(), chunk))
        if self._reads.size() > READ_KEEP:
            oldest = min(self._reads.snapshot(), key=lambda item: item[1][0])
            self._reads.try_remove(oldest[0])
