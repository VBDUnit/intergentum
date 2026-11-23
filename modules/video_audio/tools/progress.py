# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Этапы и счётчики в ленте текущего вызова."""
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from modules.video_audio import state, texts

# Быстрые вызовы завершаются без сообщений. Рабочий секундомер стоит на паузе.
INTERVAL = 10.0


class Progress:
    def __init__(self):
        self.ctx = state.CTX
        self.activity = (self.ctx.kernel_get_current_activity_atomic()
                         if self.ctx.kernel_find_current_tool_atomic() else None)
        self.clock = self.ctx.kernel_create_stopwatch_atomic(INTERVAL) if self.activity is not None else None

    def show(self, key, *, immediate=False, **values):
        if (self.clock is not None and (immediate or self.clock.expired)
                and not self.ctx.kernel_is_world_paused_atomic()):
            text = TextChunk(texts.text(key, **values))
            self.activity.feed.add_message_atomic(Message((text,), author=self.activity.id))
            self.clock.restart()

    async def _watch(self, key):
        while self.ctx.is_alive:
            await self.clock.wait_async(sanity=lambda: self.ctx.is_alive)
            if self.clock is None:
                return
            self.show(key)
            # У грубых рабочих часов пауза может попасть на саму границу.
            await self.ctx.kernel_wait_world_resumed_async()

    async def run(self, operation, key):
        if self.activity is None:
            return await operation
        task = self.ctx.kernel_spawn_task_non_atomic(self._watch, key, name='video_audio progress')
        try:
            return await operation
        finally:
            self.clock = None
            task.cancel()
