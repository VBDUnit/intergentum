# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ограниченное тело представления для прямого браузерного показа; скачивание исходника — прежним путём."""
from kernel.blocks.errors import BlockError
from modules.gui.server.live import WINDOW, body_content_type
from modules.gui.server.request import percent_decode

PREFIX = '/api/content/body/'


class ContentBody:
    def __init__(self, server):
        self.server = server

    async def get(self, request, user, body):
        source = percent_decode(request.path[len(PREFIX):])
        session = request.headers.get('x-session', '')
        chunk = await self.server.view_sources.chunk_async(source, session)
        view = self.server.preview_budget.view(request, source)
        if not self.server.broadcaster.sessions.contains(session) or chunk is None or view is None:
            return await self.server.routes.respond(request, 404)
        if not await self.server.preview_budget.consume(view, chunk.size):
            return await self.server.routes.respond(request, 413)
        request.started = True
        offset, status = 0, 200
        headers = {'content-type': body_content_type(chunk.type_hint), 'cache-control': 'no-store',
                   'x-content-type-options': 'nosniff', 'content-security-policy': 'sandbox'}
        try:
            while offset < chunk.size:
                data = bytes(await chunk.read_async(offset, min(WINDOW, chunk.size - offset)))
                if not data or not self.server.view_sources.current(source, session, chunk):
                    await self.server.transport_close(request.session)
                    return
                offset += len(data)
                await self.server.transport_send(request.session, status, headers if status else None,
                                                 data, offset < chunk.size)
                status = None
            if chunk.size == 0:
                await self.server.transport_send(request.session, 200, headers, b'', False)
        except BlockError:
            await self.server.transport_close(request.session)
