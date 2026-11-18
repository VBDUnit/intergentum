# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Вызов через ленту и наблюдение штатного слота."""

import asyncio
from dataclasses import dataclass

from kernel.activities import FEED_INSERTED, ActivityNotFoundError, MessageNotFoundError
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from sync import AsyncManualResetEvent, ConcurrentDict

from modules.mcp_server import state

ANSWER = 'answer'
REFUSED = 'recognizer.refused'


class CallError(ValueError):
    """Вызов отвергнут, отменён либо завершился ошибкой."""


@dataclass
class Call:
    event: AsyncManualResetEvent
    request: object
    slot: object = None
    error: str = ''


class Feed:
    def __init__(self, owner):
        self.ctx = state.CTX
        self.owner = owner
        self.loop = asyncio.get_running_loop()
        self.inserting = ConcurrentDict('публикуемые вызовы MCP')
        self.slots = ConcurrentDict('слоты MCP')
        self.children = ConcurrentDict('исполнения MCP')

    def changed(self, change):
        if change.kind == FEED_INSERTED and change.message.meta.find_visible(ANSWER)[1] is True:
            found, call = self.inserting.try_get(change.anchor_id)
            if found:
                call.slot = change.message_id
        found, call = self.slots.try_get(change.message_id)
        if found:
            call.event.set_from_thread(self.loop)

    def finished(self, child, error):
        found, call = self.children.try_get(child)
        if found and error:
            call.error = error

    def wake(self, child):
        found, call = self.children.try_get(child)
        if found:
            call.event.set_from_thread(self.loop)

    def wake_pending(self):
        for _, call in self.children.snapshot():
            call.event.set_from_thread(self.loop)

    def insertion_interrupted(self):
        return any(call.request.interrupted() for _, call in self.inserting.snapshot())

    async def invoke(self, request, tool, arguments, chunks):
        ctx = self.ctx
        if not request.active:
            raise CallError(request.reason)
        if ctx.kernel_is_world_paused_atomic():
            raise CallError('World paused')
        if reason := request.interrupted():
            raise CallError(reason)
        text = ctx.kernel_generate_tool_call_text_atomic(tool, arguments)
        message = Message((TextChunk(text), *chunks), author=self.owner)
        call = Call(AsyncManualResetEvent('ответ MCP'), request)
        identifier = message.id
        self.inserting.set(identifier, call)
        try:
            ctx.kernel_add_message_atomic(self.owner, message)
        finally:
            self.inserting.try_remove(identifier)
        slot_id = call.slot
        if slot_id is None:
            raise CallError('The tool call was not recognized')
        answer = ctx.kernel_get_message_atomic(self.owner, slot_id)
        if answer.meta.find_visible(REFUSED)[1] is True:
            raise CallError(''.join(chunk.text for chunk in answer.chunks_non_atomic() if isinstance(chunk, TextChunk)))
        child = answer.author
        request.child = child
        self.slots.set(slot_id, call)
        self.children.set(child, call)
        try:
            while request.active:
                call.event.clear()
                if reason := request.interrupted():
                    if request.snapshot_generation == state.SNAPSHOT_GENERATION.get():
                        await self.cancel(request, reason)
                    raise CallError(reason)
                if call.error:
                    raise CallError(call.error)
                chunks = ctx.kernel_get_message_atomic(self.owner, slot_id).chunks_non_atomic()
                if chunks:
                    return chunks
                if not ctx.kernel_activity_exists_atomic(child):
                    raise CallError('The tool finished without a forwarded result')
                await call.event.wait(lambda: ctx.is_alive)
            raise CallError(request.reason)
        except (ActivityNotFoundError, MessageNotFoundError):
            raise CallError('The tool answer is no longer available') from None
        finally:
            self.slots.try_remove(slot_id)
            self.children.try_remove(child)
            request.child = None

    async def cancel(self, request, reason):
        if not request.active:
            return
        request.reason = reason
        request.active = False
        child = request.child
        if child is None or request.snapshot_generation != state.SNAPSHOT_GENERATION.get():
            return
        self.wake(child)
        try:
            await self.ctx.kernel_delete_activity_async(child)
        except ActivityNotFoundError:
            return
