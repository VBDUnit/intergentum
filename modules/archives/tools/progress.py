# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Отдельные сообщения хода работы в собственной ленте инструментальной активности."""
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from modules.archives import state, texts


class Progress:
    def __init__(self):
        ctx = state.CTX
        self.activity = ctx.kernel_get_current_activity_atomic()
        self.clock = ctx.kernel_create_stopwatch_atomic(state.SETTINGS.progress.min_seconds)

    def message(self, key, *, stage=False, **values):
        if not stage and not self.clock.expired:
            return None
        self.clock.restart()
        return Message((TextChunk(texts.text(key, **values)),), author=self.activity.id)

    def show(self, key, *, stage=False, **values):
        message = self.message(key, stage=stage, **values)
        if message is not None:
            self.activity.feed.add_message_atomic(message)
