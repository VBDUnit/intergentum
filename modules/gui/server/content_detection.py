# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Подтверждённый тип источника окна: обычная дверь 043, без знания форматов и изменения чанка."""
from kernel.blocks.errors import BlockError
from sync.atomic import Atomic
from modules.gui.server.commands import FUNCTION, Refused
from modules.gui.server.content_work import ContentWork, WorkBusy, WorkGone


class ContentDetection:
    def __init__(self, ctx, server, limits):
        self.ctx, self.server = ctx, server
        self._revision = Atomic(0)
        self.work = ContentWork(server, limits, 'content-detection')

    def register(self, commands):
        commands.add('content_detect', FUNCTION, self.detect)
        commands.add('content_cancel', FUNCTION, self.cancel)

    def invalidate(self):
        self._revision.increment()
        self.server.broadcaster.queue_notice('content_revision', self.revision)

    @property
    def revision(self):
        return self._revision.get()

    async def resolve(self, chunk, session, ticket):
        """Общая очередь для распознавания из ленты и из операций просмотрщиков."""
        async def recognize():
            return await self.ctx.kernel_detect_content_type_or_ambiguity_async(chunk, chunk.extension)
        return await self.work.run((id(chunk), chunk.extension, self.revision), recognize, session, ticket)

    async def detect(self, args, command):
        source, ticket = args.get('source'), args.get('ticket')
        if not isinstance(ticket, str) or not 0 < len(ticket) <= 128:
            raise Refused('bad_command', 'ticket')
        chunk = await self.server.view_sources.chunk_async(source, command.session.id)
        if chunk is None:
            raise Refused('not_found')
        revision = self.revision

        try:
            result = await self.resolve(chunk, command.session.id, ticket)
        except WorkBusy:
            raise Refused('busy') from None
        except WorkGone:
            raise Refused('cancelled') from None
        except TimeoutError:
            raise Refused('timeout') from None
        except BlockError:
            raise Refused('changed') from None
        if revision != self.revision or not self.server.view_sources.current(source, command.session.id, chunk):
            raise Refused('changed')
        return {'type': result.content_type, 'ambiguous': result.ambiguous, 'revision': revision,
                'source': source, 'hint': chunk.type_hint, 'size': chunk.size, 'extension': chunk.extension}

    async def cancel(self, args, command):
        ticket = args.get('ticket')
        if not isinstance(ticket, str):
            raise Refused('bad_command', 'ticket')
        await self.work.cancel(command.session.id, ticket)
        return {}
