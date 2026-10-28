# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Файлы фронтенда (ТЗ gui §7 «Статика»; решение архитектора 23.10: без токена — открытый код без данных). Папка —
`frontend/` модуля; путь — дверью ядра `kernel_sanitize_path_atomic` с якорем (выйти за папку нельзя); чтение — актами
`fs.*` (затенение модуля файлов прозрачно), окнами, порциями ответа; `ETag` по размеру и времени изменения → 304.

На каждом ответе — заголовки изоляции страницы (`Cross-Origin-Opener-Policy` / `-Embedder-Policy`): фронтенд держит
кадры в отдельном потоке на общей памяти, браузер даёт её только изолированной странице."""
import os

FRONTEND_DIR = 'frontend'
INDEX = 'index.html'
#: Окно чтения файла и порция ответа — 64 КиБ (как окно чтения тел у транспорта инференса).
WINDOW = 64 * 1024
INFO_ACT = 'fs.file.info_async'
READ_ACT = 'fs.binary.read_async'

#: Типы файлов фронтенда; прочее — `application/octet-stream`.
MIME = {
    '.html': 'text/html; charset=utf-8',
    '.js': 'text/javascript; charset=utf-8',
    '.mjs': 'text/javascript; charset=utf-8',
    '.css': 'text/css; charset=utf-8',
    '.svg': 'image/svg+xml',
    '.png': 'image/png',
    '.webp': 'image/webp',
    '.woff2': 'font/woff2',
    '.ico': 'image/x-icon',
    '.json': 'application/json',
    '.map': 'application/json',
    '.wasm': 'application/wasm',
}
OCTET = 'application/octet-stream'
ISOLATION = {'cross-origin-opener-policy': 'same-origin', 'cross-origin-embedder-policy': 'require-corp',
             'x-content-type-options': 'nosniff'}
#: Публичные файлы фронтенда — песочнице вида модуля (происхождение «null»): модульные скрипты грузятся с CORS.
PUBLIC = {'access-control-allow-origin': '*', 'cross-origin-resource-policy': 'cross-origin'}


def frontend_root(ctx):
    return os.path.join(ctx.kernel_get_module_info_atomic('gui').path, FRONTEND_DIR)


def mime_of(path):
    return MIME.get(os.path.splitext(path)[1].lower(), OCTET)


class StaticFiles:
    def __init__(self, ctx, transport, write_timeout):
        self._ctx = ctx
        self._transport = transport
        self._timeout = write_timeout
        self._root = frontend_root(ctx)

    def resolve(self, relative, root):
        """Путь внутри папки `root` или `None` (выход за якорь, пустой путь)."""
        try:
            return self._ctx.kernel_sanitize_path_atomic(relative, root)
        except ValueError:                                 # PathSanitizeError — наследник ValueError
            return None

    async def serve(self, request, relative):
        """Ответ файлом фронтенда; нет файла — `False` (вызывающий отвечает 404). Файлы фронтенда — без токена и не
        тайна (решение архитектора 23.10): вид модуля в песочнице (чужое происхождение) берёт отсюда наши контролы,
        поэтому разрешено чтение с любого происхождения."""
        return await self.serve_from(request, self._root, relative or INDEX, PUBLIC)

    async def serve_from(self, request, root, relative, extra=None):
        """Ответ файлом из папки `root` (фронтенд, файлы просмотрщиков); `extra` — заголовки сверх обычных."""
        path = self.resolve(relative, root) if relative else None
        if path is None:
            return False
        try:
            info = (await self._ctx.kernel_get_act_atomic(INFO_ACT).run_async(path)).value
        except OSError:                                     # нет файла, нет прав — ответ мира
            return False
        size, modified, is_dir = info[0], info[1], info[3]
        if is_dir:
            return False
        tag = f'"{size:x}-{modified.isoformat() if hasattr(modified, "isoformat") else modified}"'
        headers = dict(ISOLATION, etag=tag, **{'cache-control': 'no-cache'}, **(extra or {}))
        request.started = True
        if request.headers.get('if-none-match') == tag:
            await self._transport.send(request.session, 304, headers, b'', False, self._timeout)
            return True
        headers['content-type'] = mime_of(path)
        read = self._ctx.kernel_get_act_atomic(READ_ACT)
        offset = 0
        status = 200
        while True:
            length = min(WINDOW, size - offset)
            data = (await read.run_async(path, offset, length)).value if length > 0 else b''
            offset += len(data)
            last = offset >= size or not data
            await self._transport.send(request.session, status, headers if status else None, data, not last,
                                       self._timeout)
            if last:
                return True
            status = None
