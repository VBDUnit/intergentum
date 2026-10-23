# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Маршруты и проверки уровня приложения (ТЗ gui §7). Пределы протокола (414, 431, 400 …) режет `net` сам; здесь —
метод (405), токен на `/api/*` (401; пауза после отказов — 429), потолок тела `POST` (413, не дочитывая), неизвестный
маршрут (404). Страница и файлы фронтенда — без токена (решение архитектора 23.10).

Маршруты `/api/*` прибавляются этапами: поток кадров, снимок и тела — Э2 (`live.py`), команды — Э3."""
from modules.gui.server import auth
from modules.gui.server.request import BodyTooLarge

METHODS = ('GET', 'POST')
STATIC_PREFIX = '/static/'
API_PREFIX = '/api/'
TEXT = {'content-type': 'text/plain; charset=utf-8', 'x-content-type-options': 'nosniff'}
#: Тексты ответов без подробностей (кто стучится без токена, не узнаёт ничего о системе).
REASONS = {401: 'unauthorized', 404: 'not found', 405: 'method not allowed', 413: 'payload too large',
           429: 'too many attempts', 500: 'internal error'}


class Routes:
    def __init__(self, transport, static, gate, settings, write_timeout):
        self._transport = transport
        self._static = static
        self._gate = gate
        self._settings = settings
        self._timeout = write_timeout
        #: Маршруты API: (метод, путь) → `async def handler(request, user, body)`; заполняют этапы.
        self.api = {}
        #: Маршруты API по началу пути: (метод, начало, обработчик) — остаток пути обработчик берёт сам.
        self.api_prefixes = []

    async def respond(self, request, status, body=None, headers=None):
        text = REASONS.get(status, '') if body is None else body
        data = text.encode('utf-8') if isinstance(text, str) else text
        request.started = True
        await self._transport.send(request.session, status, dict(TEXT, **(headers or {})), data, False, self._timeout)

    async def dispatch(self, request):
        if request.method not in METHODS:
            return await self.respond(request, 405, headers={'allow': ', '.join(METHODS)})
        path = request.path
        if path == '/' or path.startswith(STATIC_PREFIX):
            if request.method != 'GET':
                return await self.respond(request, 405, headers={'allow': 'GET'})
            relative = '' if path == '/' else path[len(STATIC_PREFIX):]
            if not await self._static.serve(request, relative):
                await self.respond(request, 404)
            return None
        if path.startswith(API_PREFIX):
            return await self._api(request)
        return await self.respond(request, 404)

    async def _api(self, request):
        verdict, user = self._gate.check(request.token(), request.address)
        if verdict == auth.VERDICT_PAUSED:
            return await self.respond(request, 429)
        if verdict != auth.VERDICT_OK:
            return await self.respond(request, 401)
        body = b''
        if request.method == 'POST':
            try:
                body = await request.read_body(self._settings.limits.command_body_max)
            except BodyTooLarge:
                return await self.respond(request, 413)
        handler = self.api.get((request.method, request.path))
        if handler is None:
            for method, prefix, candidate in self.api_prefixes:
                if method == request.method and request.path.startswith(prefix):
                    handler = candidate
                    break
        if handler is None:
            return await self.respond(request, 404)
        return await handler(request, user, body)
