# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Конечный бюджет представления окна: все связанные ответы, независимо от размера исходного чанка."""
import dataclasses
import math
from kernel.blocks.errors import BlockError
from sync.async_floor import AsyncLock
from sync.collections_concurrent import ConcurrentDict
from modules.gui.public import viewers
from modules.gui.server import auth
from modules.gui.server.commands import FUNCTION, Refused
from modules.gui.server.content_work import WorkBusy, WorkGone

HEADER = 'x-preview'
PART_HEADER = 'x-preview-part'


@dataclasses.dataclass
class Preview:
    session: str
    source: str
    limit: int
    used: int = 0
    representation: object = None
    parts: object = dataclasses.field(default_factory=lambda: ConcurrentDict(name='gui-preview-parts'))
    credit: float = 0
    clock: float = 0
    closed: bool = False
    viewer: str | None = None


@dataclasses.dataclass
class Part:
    limit: int
    used: int = 0


class PreviewBudget:
    def __init__(self, ctx, server, settings):
        self.ctx, self.server, self.settings = ctx, server, settings
        self.views = ConcurrentDict(name='gui-preview-budgets')
        self.lock = AsyncLock(name='gui-preview-budget')
        self.legacy = ConcurrentDict(name='gui-preview-legacy')

    def register(self, commands):
        commands.add('content_preview_begin', FUNCTION, self.begin)
        commands.add('content_preview_end', FUNCTION, self.end)
        commands.add('content_preview_part_begin', FUNCTION, self.begin_part)
        commands.add('content_preview_part_end', FUNCTION, self.end_part)

    def _now(self):
        # Ограничение сети браузера — настоящее время, независимо от паузы мира.
        return self.ctx.kernel_get_act_atomic(auth.CLOCK_ACT).run().value

    async def configure(self, view, representation, viewer):
        async with self.lock.held(self.server.is_alive):
            if view.closed or view.viewer not in (None, viewer):
                raise Refused('not_found')
            if view.representation is not None and view.representation != representation:
                raise ValueError('a preview lease cannot change representation')
            if view.representation is None:
                view.representation = representation
                view.viewer = viewer
                if representation['mode'] == 'stream':
                    view.credit = representation['part_bytes']
                    view.clock = self._now()

    async def begin_part(self, args, command):
        token = args.get('token')
        found, view = self.views.try_get(token) if isinstance(token, str) else (False, None)
        size = args.get('bytes')
        if not found or view.session != command.session.id:
            raise Refused('not_found')
        async with self.lock.held(self.server.is_alive):
            if view.closed:
                raise Refused('not_found')
            desc = view.representation
            if not desc or desc['mode'] != 'stream' or type(size) is not int or not 0 < size <= desc['part_bytes']:
                raise Refused('bad_command', 'bytes')
            held = sum(part.limit for part in view.parts.values_snapshot())
            if held + size > desc['buffer_bytes'] or view.parts.size() >= self.settings.window_queue:
                raise Refused('busy')
            now = self._now()
            view.credit = min(desc['part_bytes'], view.credit + max(0, now - view.clock) * desc['bytes_per_s'])
            view.clock = now
            if size > view.credit:
                return {'wait_ms': max(1, math.ceil((size - view.credit) * 1000 / desc['bytes_per_s']))}
            view.credit -= size
            part = auth.random_hex(self.ctx, 16)
            view.parts.set(part, Part(size))
            return {'part': part, 'limit': size}

    async def end_part(self, args, command):
        found, view = self.views.try_get(args.get('token')) if isinstance(args.get('token'), str) else (False, None)
        if found and view.session == command.session.id and isinstance(args.get('part'), str):
            async with self.lock.held(self.server.is_alive):
                view.parts.try_remove(args['part'])
        return {}

    def remaining(self, view, part=None):
        if part is None:
            return view.limit - view.used
        found, item = view.parts.try_get(part)
        return item.limit - item.used if found else 0

    async def begin(self, args, command):
        source, session = args.get('source'), command.session.id
        chunk = await self.server.view_sources.chunk_async(source, session)
        if chunk is None:
            raise Refused('not_found')
        manual = args.get('manual') is True
        viewer_id = args.get('viewer')
        if viewer_id is None:
            return await self.open(source, session, manual)
        viewer = viewers.viewer_by_id(viewer_id)
        if viewer is None or viewer.preview_limits is None:
            raise Refused('bad_command', 'viewer')
        try:
            detected = await self.server.content_detection.resolve(chunk, session, f'preview-begin:{command.request_id}')
        except WorkBusy:
            raise Refused('busy') from None
        except WorkGone:
            raise Refused('cancelled') from None
        except TimeoutError:
            raise Refused('timeout') from None
        except BlockError:
            raise Refused('changed') from None
        actual = viewers.viewer_for_type(detected.content_type) if detected.content_type else None
        if actual is not viewer or not self.server.view_sources.current(source, session, chunk):
            raise Refused('changed')
        limits = viewers.preview_limits_of(self.ctx, viewer.module, viewer.preview_limits)
        if limits is None:
            raise Refused('changed')
        limit = limits[1] if manual else min(limits[0], self.settings.window_bytes)
        return await self.open(source, session, manual, limit=limit, viewer=viewer.id)

    async def open(self, source, session, manual=False, *, limit=None, viewer=None):
        async with self.lock.held(self.server.is_alive):
            return self._open_locked(source, session, manual, limit=limit, viewer=viewer)

    def _open_locked(self, source, session, manual=False, *, limit=None, viewer=None):
        """Под self.lock: выдача и общий резерв выполняются одной операцией."""
        if limit is None:
            limit = self.settings.manual_bytes if manual else self.settings.auto_bytes
        # Подтверждённое крупное представление вправе занять окно целиком.
        window = max(self.settings.window_bytes, limit) if manual and viewer else self.settings.window_bytes
        held = sum(view.limit for view in self.views.values_snapshot() if view.session == session)
        if held + limit > window:
            raise Refused('busy')
        token = auth.random_hex(self.ctx, 16)
        self.views.set(token, Preview(session, source, limit, viewer=viewer))
        return {'token': token, 'limit': limit, 'decoded_bytes': self.settings.decoded_bytes}

    async def ensure(self, request, source):
        if request.headers.get(HEADER):
            return self.view(request, source)
        session = request.headers.get('x-session', '')
        async with self.lock.held(self.server.is_alive):
            found, token = self.legacy.try_get((session, source))
            if not found or not self.views.contains(token):
                opened = self._open_locked(source, session)
                token = opened['token']
                self.legacy.set((session, source), token)
            request.headers[HEADER] = token
            return self.view(request, source)

    async def end(self, args, command):
        token = args.get('token')
        found, view = self.views.try_get(token) if isinstance(token, str) else (False, None)
        if found and view.session == command.session.id:
            async with self.lock.held(self.server.is_alive):
                view.closed = True
                view.parts.clear()
                self.views.try_remove(token)
                self.server.broadcaster.queue_notice('content_capacity', None)
        return {}

    def view(self, request, source=None):
        found, view = self.views.try_get(request.headers.get(HEADER, ''))
        if not found or view.session != request.headers.get('x-session', '') or (source is not None and view.source != source):
            return None
        return view

    async def consume(self, view, amount, part=None):
        async with self.lock.held(self.server.is_alive):
            target = view if part is None else view.parts.try_get(part)[1]
            if view.closed or target is None or amount < 0 or target.used + amount > target.limit:
                return False
            target.used += amount
            return True

    def sweep(self):
        for token, view in self.views.snapshot():
            if not self.server.broadcaster.sessions.contains(view.session):
                view.closed = True
                view.parts.clear()
                self.views.try_remove(token)
        for key, _token in self.legacy.snapshot():
            if not self.server.broadcaster.sessions.contains(key[0]):
                self.legacy.try_remove(key)
