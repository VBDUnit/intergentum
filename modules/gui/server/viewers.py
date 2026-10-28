# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Маршруты просмотрщиков (арх gui §4, §8, §10; ТЗ gui Э9; `protocol.md` §2, §8). Все — под токеном (проверяет `Routes`).

- `GET /api/viewer/<id>` — **строка документа** песочной страницы: `index.html` просмотрщика, в который вставлены его
  `*.css` (в `<head>`) и `*.js` (перед `</body>`) — по именам либо по явным спискам `styles` / `scripts` манифеста.
  Фронтенд кладёт строку в изолированный кадр без общего происхождения; страницей её не открывают никогда (текст,
  `nosniff`, песочница CSP). Сборка — лениво, при первом запросе; кеш — по размеру и времени изменения файлов.
- `GET /api/viewer/<id>/static/<файл>` — прочее из `assets/` просмотрщика (путь — дверью ядра с якорем).
- `POST /api/viewer/<id>/call` — труба фронт-части к **своей** бекенд-части: тело — запись `VIEWER_CALL`
  (`request_id`, `chunk_id`, `op`, `args`), сессия окна (`X-Session`) обязана быть жива. Бекенда нет — 404; чанка нет в
  кадрах этого интерфейса — 404; иначе вызов бекенда со сроком `[viewer].call_timeout_s` (вышел — 504). Ответ:
  байты — как есть с их типом; структура — записью `VIEWER_RESULT` типом `application/x-fmaos-record`. Поломка бекенда
  — 502 с текстом без стека и WARNING `gui.viewer_backend_failed` (просмотрщик, `op`; без содержимого запроса).
  Операции на `gui.` (`gui.info`, `gui.body`, `gui.asset`) отвечает сам gui любому просмотрщику, с бекенд-частью и без
  (решение архитектора 27.10): у кода песочницы нет ни сети, ни токена, а просмотрщику без бекенд-части нужны байты
  чанка и свои файлы.

Бекенд — `backend.py` в папке просмотрщика (`async def render(chunk_id, op, args, api)`; модуль — доверенный код,
gui импортирует файл сам, лениво) либо публичная функция модуля-поставщика (`options.backend`, асинхронная; обязательная
процедура; `api` — только если функция его принимает). `api` — чтение тела чанка окнами и его сведения: рендер для
показа, без мутаций, тулов и прав. Ответы кешируются (`[viewer].cache_bytes`): чанк неизменяем, ответ на тот же вопрос
тот же.

Id просмотрщика — `<модуль>.<папка>` (`public/viewers.py`)."""
import asyncio
import collections
import importlib.util
import os

from kernel.notifications import SEVERITY_WARNING
from kernel.serialization import SerializationError, kernel_deserialize_non_atomic, kernel_serialize_non_atomic
from kernel.serialization.record import Record

from modules.gui import state
from modules.gui.public import viewers as registry
from modules.gui.server import channel
from modules.gui.server.live import body_content_type
from modules.gui.server.static import mime_of

PREFIX = '/api/viewer/'
INFO_ACT = 'fs.file.info_async'
LIST_ACT = 'fs.dir.list_async'
READ_ACT = 'fs.file.read_async'
#: Ручки файлов `api` бекенд-части (письмо сессии контента 28.10): окно файла, сведения, папка — обычные акты `fs.*`.
WINDOW_ACT = 'fs.binary.read_async'
LIST_ACT = 'fs.dir.list_async'
INDEX = 'index.html'
ASSETS = 'assets'
BACKEND_FILE = 'backend.py'
RENDER = 'render'
STRUCT_TYPE = 'application/x-fmaos-record'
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
    """Что бекенд-часть просмотрщика получает от gui (арх gui §4): сведения о чанке и чтение тела окнами; чтение файлов
    машины окнами (письмо сессии контента 28.10, решение владельца). Файлы — только чтение и только у бекенд-части:
    фронт-часть в кадре файлов не видит (путь выбирает доверенный код модуля, а не скрипт песочницы).

    Файлы — обычными актами `fs.*` (модуль файлов их затеняет: виртуальные диски, алиасы, лентовые точки работают
    сами). Акты идут от имени того, кто действует сейчас, — по тому же правилу, что мета: публичная функция
    поставщика — его модуль, `backend.py` — модуль gui. Нет файла, нет прав — `OSError` (ответ мира) летит
    вызывающему как есть."""

    def __init__(self, chunk, ctx=None):
        self._chunk = chunk
        self._ctx = ctx if ctx is not None else state.CTX

    @property
    def size(self):
        return self._chunk.size

    @property
    def type_hint(self):
        return self._chunk.type_hint

    async def read_async(self, offset, size):
        return bytes(await self._chunk.read_async(offset, size))

    def meta(self):
        """Мета чанка снимком: полное имя ключа (`ключ` / `*модуль/ключ` / `модуль/ключ`) → значение (решение архитектора
        27.10). Видимость — по правилам меты: глобальные и полулокальные — все, локальные — только свои; «свои» — того,
        от чьего имени идёт вызов (публичная функция поставщика — его модуль; `backend.py` — модуль gui)."""
        return {key.full: value for key, value in self._chunk.meta.pairs()}

    async def read_all_async(self, limit=None):
        data = await (self._chunk.read_all_async(limit) if limit is not None else self._chunk.read_all_async())
        return bytes(data)

    # --- файлы машины: только чтение ---

    async def _act(self, name, *args):
        return (await self._ctx.kernel_get_act_atomic(name).run_async(*args)).value

    async def file_info_async(self, path):
        """Сведения о файле или папке: `{size, modified, is_dir, is_file}`; нет такого — `None`."""
        try:
            info = await self._act(INFO_ACT, path)
        except FileNotFoundError:
            return None
        return {'size': info[0], 'modified': info[1], 'is_dir': info[3], 'is_file': info[4]}

    async def read_file_async(self, path, offset=0, size=None):
        """Окно файла байтами: с `offset`, `size` байт (нет — до конца). Больше `STANDARD_BODY_MAX` за раз — `ValueError`:
        большое читается окнами, целиком в память не поднимается."""
        if type(offset) is not int or offset < 0 or (size is not None and (type(size) is not int or size < 0)):
            raise ValueError('read_file_async: offset и size — целые не меньше нуля')
        if size is None:
            info = await self._act(INFO_ACT, path)
            if info[3]:
                raise IsADirectoryError(path)
            size = max(0, info[0] - offset)
        if size > STANDARD_BODY_MAX:
            raise ValueError(f'read_file_async: больше {STANDARD_BODY_MAX} байт за раз — читать окнами')
        if not size:
            return b''
        return bytes(await self._act(WINDOW_ACT, path, offset, size))

    async def list_dir_async(self, path):
        """Содержимое папки: `[{name, is_dir, is_file, size}]` по порядку, как отдал акт."""
        return [{'name': entry[0], 'is_dir': entry[1], 'is_file': entry[2], 'size': entry[3]}
                for entry in await self._act(LIST_ACT, path)]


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
        #: Id просмотрщика → загруженный `backend.py`.
        self._backends = {}
        self._cache = AnswerCache(settings.viewer.cache_bytes)

    def register(self, routes):
        routes.api_prefixes.append(('GET', PREFIX, self.get))
        routes.api_prefixes.append(('POST', PREFIX, self.post))

    async def _answer(self, request, status, data, headers):
        request.started = True
        await self._transport.send(request.session, status, headers, data, False, self._timeout)

    async def _text(self, request, status, text):
        await self._answer(request, status, text.encode('utf-8'), {'content-type': TEXT,
                                                                    'x-content-type-options': 'nosniff'})

    def _route(self, request):
        """Путь → (просмотрщик или `None`, остаток пути)."""
        rest = request.path[len(PREFIX):]
        viewer_id, _, tail = rest.partition('/')
        return registry.viewer_by_id(viewer_id), tail

    # --- страница и файлы ---

    async def get(self, request, user, body):
        viewer, tail = self._route(request)
        if viewer is None:
            return await self._text(request, 404, 'no such viewer')
        if not tail:
            try:
                document = await self._document(viewer)
            except (OSError, UnicodeDecodeError) as error:
                return await self._text(request, 404, f'viewer files: {type(error).__name__}')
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
        signature = []
        for name in names:
            info = await self._run(INFO_ACT, os.path.join(viewer.folder, name))
            signature.append((name, info[0], str(info[1])))
        signature = tuple(signature)
        cached = self._documents.get(viewer.id)
        if cached is not None and cached[0] == signature:
            return cached[1]
        texts = {name: (await self._run(READ_ACT, os.path.join(viewer.folder, name))).decode('utf-8') for name in names}
        document = assemble(texts[INDEX], [texts[name] for name in styles], [texts[name] for name in scripts])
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
        if op.startswith(STANDARD_PREFIX):
            return await self._standard(request, viewer, request_id, chunk_id, op, args)
        if not viewer.has_backend:
            return await self._text(request, 404, 'viewer has no backend')
        chunk = self._server.broadcaster.chunk_by_id(chunk_id)
        if chunk is None:
            return await self._text(request, 404, 'chunk not available')
        key = (viewer.id, chunk_id, op, _frozen(args))
        cached = self._cache.get(key)
        if cached is None:
            try:
                async with asyncio.timeout(state.SETTINGS.viewer.call_timeout_s):
                    result = await self._render(viewer, chunk, chunk_id, op, args)
                content_type, data = self._shape(request_id, result)
            except TimeoutError:
                self._failed(viewer, op, 'timeout')
                return await self._text(request, 504, 'viewer backend timed out')
            except Exception as error:
                # Поломка бекенд-части чужого модуля — «просмотрщик не смог», не поломка gui: 502 и оповещение.
                self._failed(viewer, op, type(error).__name__)
                return await self._text(request, 502, f'{type(error).__name__}: {error}')
            self._cache.put(key, content_type, data)
        else:
            content_type, data = cached
        await self._answer(request, 200, data, dict(ANSWER_HEADERS, **{'content-type': content_type}))

    # --- общие операции gui (решение архитектора 27.10) ---

    async def _standard(self, request, viewer, request_id, chunk_id, op, args):
        """Операции, которые gui отвечает сам любому просмотрщику, с бекенд-частью и без: просмотрщику без своей
        бекенд-части нужны байты чанка и свои файлы, а сети и токена у кода песочницы нет.
        - `gui.info` — сведения о чанке: `{size, type}`;
        - `gui.body` (`offset`, `size` — по желанию) — тело чанка (окно), типом из подсказки чанка; больше
          `STANDARD_BODY_MAX` за раз — 413, читать окнами;
        - `gui.asset` (`name`) — файл из `assets/` просмотрщика (путь — с якорем, выйти за папку нельзя)."""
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
                data = await self._run(READ_ACT, path)
            except OSError:                                 # нет файла, нет прав — ответ мира
                return await self._text(request, 404, 'no such asset')
            return await self._answer(request, 200, bytes(data),
                                      dict(ANSWER_HEADERS, **{'content-type': mime_of(path)}))
        chunk = self._server.broadcaster.chunk_by_id(chunk_id)
        if chunk is None:
            return await self._text(request, 404, 'chunk not available')
        if op == STANDARD_INFO:
            content_type, data = self._shape(request_id, ('struct', {'size': chunk.size, 'type': chunk.type_hint}))
            return await self._answer(request, 200, data, dict(ANSWER_HEADERS, **{'content-type': content_type}))
        if op == STANDARD_BODY:
            offset, size = args.get('offset', 0), args.get('size')
            if type(offset) is not int or offset < 0 or (size is not None and (type(size) is not int or size < 0)):
                return await self._text(request, 400, 'gui.body: offset и size — целые не меньше нуля')
            length = max(0, chunk.size - offset) if size is None else min(size, max(0, chunk.size - offset))
            if length > STANDARD_BODY_MAX:
                return await self._text(request, 413, f'gui.body: больше {STANDARD_BODY_MAX} байт за раз — окнами')
            data = bytes(await chunk.read_async(offset, length)) if length else b''
            return await self._answer(request, 200, data,
                                      dict(ANSWER_HEADERS, **{'content-type': body_content_type(chunk.type_hint)}))
        return await self._text(request, 404, f'unknown standard op {op}')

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

    async def _render(self, viewer, chunk, chunk_id, op, args):
        api = ViewerApi(chunk, self._ctx)
        if viewer.backend_file:
            module = self._backends.get(viewer.id)
            if module is None:
                module = load_backend(viewer)
                self._backends[viewer.id] = module
            return await getattr(module, RENDER)(chunk_id, op, args, api)
        ctx = self._ctx
        info = next((item for item in ctx.kernel_get_module_public_functions_atomic(viewer.module)
                     if item.name == viewer.backend), None) if ctx.kernel_module_exists_atomic(viewer.module) else None
        if info is None:
            raise LookupError(f'у модуля «{viewer.module}» нет функции «{viewer.backend}»')
        kwargs = {'api': api} if 'api' in info.signature else {}
        return await ctx.kernel_call_module_function_async(viewer.module, viewer.backend, chunk_id, op, args, **kwargs)


def load_backend(viewer):
    """`backend.py` просмотрщика — модулем под своим именем (модуль-поставщик — доверенный код целиком, арх gui §4;
    как файлы команд у safe_shell). Нет `render` — ошибка поставщика."""
    path = os.path.join(viewer.folder, BACKEND_FILE)
    spec = importlib.util.spec_from_file_location(f'gui_viewer_backend_{viewer.module}_{viewer.name}', path)
    if spec is None or spec.loader is None:
        raise FileNotFoundError(path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if not callable(getattr(module, RENDER, None)):
        raise AttributeError(f'в {BACKEND_FILE} просмотрщика «{viewer.id}» нет render')
    return module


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
