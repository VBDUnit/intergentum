# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Маршруты просмотрщиков (арх gui §4, §8, §10; ТЗ gui Э9; `protocol.md` §2, §8). Все — под токеном (проверяет `Routes`).

- `GET /api/viewer/<id>` — **строка документа** песочной страницы: `index.html` просмотрщика, в который вставлены его
  `*.css` (в `<head>`) и `*.js` (перед `</body>`) — по именам либо по явным спискам `styles` / `scripts` манифеста.
  Фронтенд кладёт строку в изолированный кадр без общего происхождения; страницей её не открывают никогда (текст,
  `nosniff`, песочница CSP). Сборка — лениво, при первом запросе; кеш — по размеру и времени изменения файлов.
- `GET /api/viewer/<id>/static/<файл>` — прочее из `assets/` просмотрщика (путь — дверью ядра с якорем).
- `POST /api/viewer/<id>/call` — труба фронт-части к **своей** бекенд-части: тело — запись `VIEWER_CALL`
  (`request_id`, источник, `op`, `args`), сессия окна (`X-Session`) обязана быть жива. Источник — id чанка из кадров
  этого интерфейса или знак файла, открытого окном (`view_sources.py`; решение владельца 03.11: просмотрщик открывает и
  вложение, и файл). Бекенда нет — 404; источник неизвестен или чужой сессии — 404; файл поменялся, пока открыт
  (чтение чанка-ссылки — ошибка блока) — 409 `changed`; иначе вызов бекенда со сроком `[viewer].call_timeout_s` (вышел — 504). Ответ:
  байты — как есть с их типом; структура — записью `VIEWER_RESULT` типом `application/vbdunit-intergentum-record`. Поломка бекенда
  — 502 с текстом без стека и WARNING `gui.viewer_backend_failed` (просмотрщик, `op`; без содержимого запроса).
  Операции на `gui.` (`gui.info`, `gui.body`, `gui.asset`) отвечает сам gui любому просмотрщику, с бекенд-частью и без
  (решение архитектора 27.10): у кода песочницы нет ни сети, ни токена, а просмотрщику без бекенд-части нужны байты
  чанка и свои файлы.

Бекенд — публичная функция модуля-поставщика (`backend` манифеста, асинхронная; обязательная процедура) — и только она
(решение владельца 28.10: путь «`backend.py`, который gui импортирует и исполняет у себя» убран). Функция — код
поставщика: работает от имени своего модуля, со своим контекстом (файлы, эффекторы, оповещения, своя мета — как любой
его код). От gui ей — только своё: чанк из кадров этого интерфейса (`api`, если функция его принимает). Ответы
кешируются (`[viewer].cache_bytes`): чанк неизменяем, ответ на тот же вопрос тот же.

Id просмотрщика — `<модуль>.<папка>` (`public/viewers.py`)."""
import collections
import dataclasses
import os

from kernel.blocks.errors import BlockError
from kernel.notifications import SEVERITY_WARNING
from kernel.serialization import SerializationError, kernel_deserialize_non_atomic, kernel_serialize_non_atomic
from kernel.serialization.record import Record

from modules.gui import state
from modules.gui.public import viewers as registry
from modules.gui.server import channel
from modules.gui.server.live import body_content_type
from modules.gui.server.static import mime_of
from modules.gui.server.content_work import ContentWork, WorkBusy, WorkGone
from modules.gui.server.commands import Refused
from modules.gui.server.preview_budget import PART_HEADER
from modules.gui.server.view_sources import ARCHIVE_PREFIX
from modules.gui.server.representation import description

PREFIX = '/api/viewer/'
INFO_ACT = 'fs.file.info_async'
LIST_ACT = 'fs.dir.list_async'
READ_ACT = 'fs.file.read_async'
INDEX = 'index.html'
ASSETS = 'assets'
STRUCT_TYPE = 'application/vbdunit-intergentum-record'
TEXT = 'text/plain; charset=utf-8'
DOCUMENT_HEADERS = {'content-type': TEXT, 'cache-control': 'no-cache', 'x-content-type-options': 'nosniff',
                    'content-security-policy': 'sandbox'}
ANSWER_HEADERS = {'cache-control': 'no-store', 'x-content-type-options': 'nosniff', 'content-security-policy': 'sandbox'}
HEADER_SESSION = 'x-session'
#: Общие операции, которые gui отвечает сам любому просмотрщику; имена на `gui.` бекенд-частям не достаются.
STANDARD_PREFIX = 'gui.'
STANDARD_INFO = 'gui.info'
STANDARD_BODY = 'gui.body'
STANDARD_ASSET = 'gui.asset'
#: Потолок одного ответа общей операции: больше — окнами.
STANDARD_BODY_MAX = 64 * 1024 * 1024


class ViewerApi:
    """Что бекенд-часть просмотрщика получает от gui: чанк из кадров этого интерфейса — сам чанк, сведения, чтение тела
    окнами. У живого файла companion_files даёт ограниченный доступ к файлам в соседней папке через модуль файлов.
    Остальное (файлы, эффекторы, оповещения) бекенд-часть делает сама, своим контекстом: она — публичная функция своего
    модуля (решение владельца 28.10)."""

    def __init__(self, chunk, preview_limit=None, preview_memory=None, type_hint=None, companion_files=None):
        self._chunk = chunk
        self.preview_limit = preview_limit
        self.preview_memory = preview_memory
        self._type_hint = type_hint
        self.companion_files = companion_files

    @property
    def chunk(self):
        """Сам чанк — живой объект (письмо сессии архивов 28.10, решение владельца): позвать свой эффектор без копии
        тела в память. Тело неизменяемо, мета видна по правилам меты от имени модуля-поставщика; фронт-части чанк не
        достаётся (её запросы — только записями `VIEWER_CALL`)."""
        return self._chunk

    @property
    def size(self):
        return self._chunk.size

    @property
    def type_hint(self):
        return self._type_hint or self._chunk.type_hint

    async def read_async(self, offset, size):
        return bytes(await self._chunk.read_async(offset, size))

    def meta(self):
        """Мета чанка снимком: полное имя ключа (`ключ` / `*модуль/ключ` / `модуль/ключ`) → значение (решение архитектора
        27.10). Видимость — по правилам меты: глобальные и полулокальные — все, локальные — только свои; «свои» — модуля
        поставщика: функция идёт от его имени."""
        return {key.full: value for key, value in self._chunk.meta.pairs()}

    async def read_all_async(self, limit=None):
        data = await (self._chunk.read_all_async(limit) if limit is not None else self._chunk.read_all_async())
        return bytes(data)


class BadCall(ValueError):
    """Тело вызова — не одна запись `VIEWER_CALL`."""


def read_call(data):
    try:
        values, end = kernel_deserialize_non_atomic(data)
    except SerializationError as error:
        raise BadCall(f'тело — не блок 078: {error}') from None
    if end != len(data) or len(values) != 1 or not isinstance(values[0], Record) \
            or values[0].label != channel.VIEWER_CALL:
        raise BadCall('тело — ровно одна запись VIEWER_CALL')
    fields = values[0].fields
    if len(fields) != 5 or fields[0] != channel.VERSION:
        raise BadCall('VIEWER_CALL: версия и четыре поля')
    _, request_id, chunk_id, op, args = fields
    if type(request_id) is not int or not isinstance(chunk_id, str) or not isinstance(op, str) \
            or not isinstance(args, dict):
        raise BadCall('VIEWER_CALL: request_id — целое, chunk_id и op — строки, args — словарь')
    return request_id, chunk_id, op, args


def _frozen(value):
    """Ключ кеша из аргументов: словари и списки — в кортежи по порядку ключей."""
    if isinstance(value, dict):
        return tuple(sorted((key, _frozen(item)) for key, item in value.items()))
    if isinstance(value, (list, tuple)):
        return tuple(_frozen(item) for item in value)
    return value


class AnswerCache:
    """Кеш ответов бекенд-частей: ключ — (просмотрщик, чанк, op, args), вытеснение — давно не нужные. Живёт в цикле
    сервера: между проверкой и записью управление не уступается."""

    def __init__(self, capacity):
        self._capacity = capacity
        self._items = collections.OrderedDict()
        self._size = 0

    def get(self, key):
        found = self._items.get(key)
        if found is not None:
            self._items.move_to_end(key)
        return found

    def put(self, key, content_type, data):
        if len(data) > self._capacity or key in self._items:
            return
        self._items[key] = (content_type, data)
        self._size += len(data)
        while self._size > self._capacity:
            _, (_, old) = self._items.popitem(last=False)
            self._size -= len(old)


class ViewerRoutes:
    def __init__(self, ctx, server, transport, static, settings, write_timeout):
        self._ctx = ctx
        self._server = server
        self._transport = transport
        self._static = static
        self._timeout = write_timeout
        #: Id просмотрщика → (подпись файлов, строка документа).
        self._documents = {}
        self._cache = AnswerCache(settings.viewer.cache_bytes)
        self._preparations = ContentWork(server, dataclasses.replace(settings.content,
            timeout_s=settings.viewer.call_timeout_s, window_active=settings.content.transfers), 'preview')

    def sweep(self):
        self._preparations.request_sweep()

    def register(self, routes):
        routes.api_prefixes.append(('GET', PREFIX, self.get))
        routes.api_prefixes.append(('POST', PREFIX, self.post))

    async def _answer(self, request, status, data, headers):
        if status == 200 and request.headers.get('x-preview'):
            view = self._server.preview_budget.view(request)
            if view is None or not await self._server.preview_budget.consume(view, len(data), request.headers.get(PART_HEADER)):
                status, data, headers = 413, b'preview budget exceeded', {'content-type': TEXT}
        request.started = True
        await self._transport.send(request.session, status, headers, data, False, self._timeout)

    async def _text(self, request, status, text, *, viewer_error=None):
        headers = {'content-type': TEXT, 'x-content-type-options': 'nosniff'}
        if viewer_error:
            headers['x-viewer-error'] = viewer_error
        await self._answer(request, status, text.encode('utf-8'), headers)

    def _route(self, request):
        """Путь → (просмотрщик или `None`, остаток пути)."""
        rest = request.path[len(PREFIX):]
        viewer_id, _, tail = rest.partition('/')
        return registry.viewer_by_id(viewer_id), tail

    # --- страница и файлы ---

    async def get(self, request, user, body):
        viewer, tail = self._route(request)
        if viewer is None:
            return await self._text(request, 404, 'no such viewer', viewer_error='unregistered')
        if tail == 'embedded' and not viewer.embedded:
            return await self._text(request, 404, 'viewer does not support embedding', viewer_error='not_embedded')
        if not tail or tail == 'embedded':
            try:
                document = await self._document(viewer)
            except (OSError, UnicodeDecodeError) as error:
                reason = ('encoding' if isinstance(error, UnicodeDecodeError) else
                          'missing_files' if isinstance(error, FileNotFoundError) else 'unreadable_files')
                return await self._text(request, 404, f'viewer files: {type(error).__name__}', viewer_error=reason)
            return await self._answer(request, 200, document.encode('utf-8'), dict(DOCUMENT_HEADERS))
        section, _, relative = tail.partition('/')
        if section != 'static' or not relative:
            return await self._text(request, 404, 'not found')
        extra = {'content-security-policy': 'sandbox'}
        if not await self._static.serve_from(request, os.path.join(viewer.folder, ASSETS), relative, extra):
            await self._text(request, 404, 'not found')

    async def _run(self, act, *args):
        return (await self._ctx.kernel_get_act_atomic(act).run_async(*args)).value

    async def _files(self, viewer, extension, explicit):
        if explicit:
            return list(explicit)
        entries = await self._run(LIST_ACT, viewer.folder)
        return sorted(entry[0] for entry in entries if entry[2] and entry[0].endswith(extension))

    async def _document(self, viewer):
        styles = await self._files(viewer, '.css', viewer.styles)
        scripts = await self._files(viewer, '.js', viewer.scripts)
        names = [INDEX] + styles + scripts
        signature = [viewer.revision]
        for name in names:
            info = await self._run(INFO_ACT, os.path.join(viewer.folder, name))
            signature.append((name, info[0], str(info[1])))
        signature = tuple(signature)
        cached = self._documents.get(viewer.id)
        if cached is not None and cached[0] == signature:
            return cached[1]
        texts = {name: (await self._run(READ_ACT, os.path.join(viewer.folder, name))).decode('utf-8') for name in names}
        document = assemble(texts[INDEX], [texts[name] for name in styles], [texts[name] for name in scripts])
        if registry.viewer_by_id(viewer.id) is viewer:
            self._documents[viewer.id] = (signature, document)
        return document

    # --- труба к бекенду ---

    async def post(self, request, user, body):
        viewer, tail = self._route(request)
        if viewer is None or tail != 'call':
            return await self._text(request, 404, 'no such viewer')
        if not self._server.broadcaster.sessions.contains(request.headers.get(HEADER_SESSION, '')):
            return await self._text(request, 403, 'no session')
        try:
            request_id, chunk_id, op, args = read_call(bytes(body))
        except BadCall as error:
            return await self._text(request, 400, str(error))
        try:
            preview = await self._server.preview_budget.ensure(request, chunk_id)
        except Refused:
            return await self._text(request, 429, 'preview window budget exhausted')
        if preview is None:
            return await self._text(request, 404, 'preview not available')
        if preview.viewer not in (None, viewer.id):
            return await self._text(request, 409, 'preview belongs to another viewer')
        part = request.headers.get(PART_HEADER)
        if part and (not preview.representation or preview.representation['mode'] != 'stream' or
                     op != preview.representation['operation'] or not preview.parts.contains(part)):
            return await self._text(request, 409, 'stream part not available')
        if op.startswith(STANDARD_PREFIX):
            return await self._standard(request, viewer, request_id, chunk_id, op, args)
        if not viewer.has_backend:
            return await self._text(request, 404, 'viewer has no backend')
        chunk = await self._chunk(request, chunk_id)
        if chunk is None:
            return await self._text(request, 404, 'chunk not available')
        allowance = preview.parts.try_get(part)[1].limit if part else preview.limit
        key = (viewer.id, viewer.revision, id(chunk), chunk_id, op, _frozen(args), allowance,
               self._server.preview_budget.settings.decoded_bytes)
        cached = self._cache.get(key)
        if cached is None:
            try:
                async def prepare():
                    result = await self._render(viewer, chunk, chunk_id, op, args,
                        allowance,
                        request.headers.get(HEADER_SESSION, ''), f'viewer:{request_id}')
                    return self._shape(request_id, result)
                self._preparations.limits.timeout_s = state.SETTINGS.viewer.call_timeout_s
                content_type, data = await self._preparations.run(key, prepare,
                    request.headers.get(HEADER_SESSION, ''), str(request_id))
            except (WorkBusy, WorkGone):
                return await self._text(request, 429, 'preview busy')
            except TimeoutError:
                self._failed(viewer, op, 'timeout')
                return await self._text(request, 504, 'viewer backend timed out')
            except Exception as error:
                if _changed(error):                     # файл под чанком-ссылкой поменялся: окно откроет заново
                    return await self._text(request, 409, 'changed')
                # Поломка бекенд-части чужого модуля — «просмотрщик не смог», не поломка gui: 502 и оповещение.
                self._failed(viewer, op, type(error).__name__)
                return await self._text(request, 502, f'{type(error).__name__}: {error}')
            self._cache.put(key, content_type, data)
        else:
            content_type, data = cached
        if chunk_id.startswith(ARCHIVE_PREFIX) and not self._current_chunk(request, chunk_id, chunk):
            return await self._text(request, 404, 'archive position changed')
        await self._answer(request, 200, data, dict(ANSWER_HEADERS, **{'content-type': content_type}))

    # --- общие операции gui (решение архитектора 27.10) ---

    async def _standard(self, request, viewer, request_id, chunk_id, op, args):
        """Операции, которые gui отвечает сам любому просмотрщику, с бекенд-частью и без: просмотрщику без своей
        бекенд-части нужны байты чанка и свои файлы, а сети и токена у кода песочницы нет.
        - `gui.info` — сведения о чанке: `{size, type}`;
        - `gui.body` (`offset`, `size` — по желанию) — тело чанка (окно), типом из подсказки чанка; больше
          `STANDARD_BODY_MAX` за раз — 413, читать окнами;
        - `gui.asset` (`name`) — файл из `assets/` просмотрщика (путь — с якорем, выйти за папку нельзя)."""
        if op == 'gui.preview':
            return await self._description(request, viewer, request_id, chunk_id, args)
        if op == STANDARD_ASSET:
            name = args.get('name')
            path = self._static.resolve(name, os.path.join(viewer.folder, ASSETS)) if isinstance(name, str) and name \
                else None
            if path is None:
                return await self._text(request, 404, 'no such asset')
            try:
                info = await self._run(INFO_ACT, path)
                if info[3] or info[0] > STANDARD_BODY_MAX:
                    return await self._text(request, 404 if info[3] else 413, 'asset is not a file or too large')
                view = self._server.preview_budget.view(request)
                if view is None or info[0] > self._server.preview_budget.remaining(view, request.headers.get(PART_HEADER)):
                    return await self._text(request, 413, 'preview budget exceeded')
                data = await self._run(READ_ACT, path)
            except OSError:                                 # нет файла, нет прав — ответ мира
                return await self._text(request, 404, 'no such asset')
            return await self._answer(request, 200, bytes(data),
                                      dict(ANSWER_HEADERS, **{'content-type': mime_of(path)}))
        chunk = await self._chunk(request, chunk_id)
        if chunk is None:
            return await self._text(request, 404, 'chunk not available')
        if op == STANDARD_INFO:
            try:
                detected = await self._server.content_detection.resolve(chunk,
                    request.headers.get(HEADER_SESSION, ''), f'info:{request_id}')
            except (WorkBusy, WorkGone):
                return await self._text(request, 429, 'recognition busy')
            except TimeoutError:
                return await self._text(request, 504, 'recognition timed out')
            if chunk_id.startswith(ARCHIVE_PREFIX) and not self._current_chunk(request, chunk_id, chunk):
                return await self._text(request, 404, 'archive position changed')
            content_type, data = self._shape(request_id, ('struct', {'size': chunk.size,
                'type': detected.content_type or chunk.type_hint}))
            return await self._answer(request, 200, data, dict(ANSWER_HEADERS, **{'content-type': content_type}))
        if op == STANDARD_BODY:
            offset, size = args.get('offset', 0), args.get('size')
            if type(offset) is not int or offset < 0 or (size is not None and (type(size) is not int or size < 0)):
                return await self._text(request, 400, 'gui.body: offset и size — целые не меньше нуля')
            length = max(0, chunk.size - offset) if size is None else min(size, max(0, chunk.size - offset))
            view = self._server.preview_budget.view(request)
            if view is None or length > self._server.preview_budget.remaining(view, request.headers.get(PART_HEADER)):
                return await self._text(request, 413, 'preview budget exceeded')
            if length > STANDARD_BODY_MAX:
                return await self._text(request, 413, f'gui.body: больше {STANDARD_BODY_MAX} байт за раз — окнами')
            try:
                data = bytes(await chunk.read_async(offset, length)) if length else b''
            except BlockError:                           # файл под чанком-ссылкой поменялся или пропал
                return await self._text(request, 409, 'changed')
            if chunk_id.startswith(ARCHIVE_PREFIX) and not self._current_chunk(request, chunk_id, chunk):
                return await self._text(request, 404, 'archive position changed')
            return await self._answer(request, 200, data,
                                      dict(ANSWER_HEADERS, **{'content-type': body_content_type(chunk.type_hint)}))
        return await self._text(request, 404, f'unknown standard op {op}')

    async def _chunk(self, request, source):
        """Источник запроса → чанк (`view_sources.py`): чанк из кадров окна или файл, открытый этой сессией."""
        return await self._server.view_sources.chunk_async(source, request.headers.get(HEADER_SESSION, ''))

    def _current_chunk(self, request, source, chunk):
        return self._server.view_sources.current(source, request.headers.get(HEADER_SESSION, ''), chunk)

    @staticmethod
    def _shape(request_id, result):
        if not isinstance(result, tuple) or len(result) != 2 or not isinstance(result[0], str):
            raise TypeError('бекенд просмотрщика вернул не (content_type, payload)')
        content_type, payload = result
        if isinstance(payload, (bytes, bytearray, memoryview)):
            return body_content_type(content_type), bytes(payload)
        if isinstance(payload, dict):
            return STRUCT_TYPE, kernel_serialize_non_atomic((Record(channel.VIEWER_RESULT,
                                                                    (channel.VERSION, request_id, payload)),))
        raise TypeError('payload бекенда просмотрщика — байты или словарь')

    def _failed(self, viewer, op, reason):
        self._ctx.kernel_notify_atomic(SEVERITY_WARNING, 'gui.viewer_backend_failed',
                                       {'viewer': viewer.id, 'op': op, 'reason': reason})

    async def _description(self, request, viewer, request_id, source, args):
        chunk = await self._chunk(request, source)
        view = self._server.preview_budget.view(request, source)
        if chunk is None or view is None:
            return await self._text(request, 404, 'preview not available')
        try:
            if view.representation is None:
                async def describe():
                    value = None
                    if viewer.describe:
                        _mime, value = await self._render(viewer, chunk, source, 'preview_info', args, view.limit,
                            view.session, f'describe:{request_id}', function=viewer.describe)
                    return description(value, self._server.preview_budget.settings, view.limit)
                made = await self._preparations.run(('describe', viewer.id, viewer.revision, id(chunk), view.limit, _frozen(args)),
                    describe, view.session, f'describe:{request_id}')
                await self._server.preview_budget.configure(view, made, viewer.id)
            content_type, data = self._shape(request_id, ('struct', view.representation))
        except (WorkBusy, WorkGone):
            return await self._text(request, 429, 'description busy')
        except Refused:
            return await self._text(request, 404, 'preview no longer available')
        except TimeoutError:
            return await self._text(request, 504, 'description timed out')
        except Exception as error:
            if _changed(error):
                return await self._text(request, 409, 'changed')
            self._failed(viewer, 'gui.preview', type(error).__name__)
            return await self._text(request, 502, 'invalid representation description')
        if source.startswith(ARCHIVE_PREFIX) and not self._current_chunk(request, source, chunk):
            return await self._text(request, 404, 'archive position changed')
        return await self._answer(request, 200, data, dict(ANSWER_HEADERS, **{'content-type': content_type}))

    async def _render(self, viewer, chunk, chunk_id, op, args, preview_limit=None, session='', ticket='viewer', function=None):
        ctx = self._ctx
        function = function or viewer.backend
        info = next((item for item in ctx.kernel_get_module_public_functions_atomic(viewer.module)
                     if item.name == function), None) if ctx.kernel_module_exists_atomic(viewer.module) else None
        if info is None:
            raise LookupError(f'у модуля «{viewer.module}» нет функции «{viewer.backend}»')
        detected = await self._server.content_detection.resolve(chunk, session, ticket)
        kwargs = {}
        if 'api' in info.signature:
            companions = self._server.view_sources.companion_files(chunk_id, session)
            kwargs['api'] = ViewerApi(chunk, preview_limit, self._server.preview_budget.settings.decoded_bytes,
                                      detected.content_type, companions)
        identifier = chunk.id.value if chunk_id.startswith(ARCHIVE_PREFIX) else chunk_id
        return await ctx.kernel_call_module_function_async(viewer.module, function, identifier, op, args, **kwargs)


def _changed(error):
    """Падение бекенд-части из-за файла под чанком-ссылкой (ошибка блока где-то в цепочке причин)."""
    seen = 0
    while error is not None and seen < 16:
        if isinstance(error, BlockError):
            return True
        error, seen = error.__cause__ or error.__context__, seen + 1
    return False


def assemble(index, styles, scripts):
    """Строка документа: стили — в `<head>`, скрипты — перед `</body>`; нет тегов — в начало и в конец."""
    # Замены — вне выражений f-строк: обратная косая там допустима только с Python 3.12.
    styles = [text.replace('</style', '<\\/style') for text in styles]
    scripts = [text.replace('</script', '<\\/script') for text in scripts]
    style_block = ''.join(f'<style>\n{text}\n</style>\n' for text in styles)
    script_block = ''.join(f'<script>\n{text}\n</script>\n' for text in scripts)
    lower = index.lower()
    head = lower.find('</head>')
    document = index[:head] + style_block + index[head:] if head >= 0 else style_block + index
    lower = document.lower()
    end = lower.rfind('</body>')
    return document[:end] + script_block + document[end:] if end >= 0 else document + script_block
