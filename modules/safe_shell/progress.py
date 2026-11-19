# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Рабочий прогресс одного прогона, перенесённый каналом команды."""
from contextvars import ContextVar

from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from modules.safe_shell import texts

CURRENT = ContextVar('safe_shell_run_progress', default=None)
INTERVAL = 10.0
_PHASES = {'decode_audio', 'encode_audio', 'frames', 'process'}


class RunProgress:
    def __init__(self, ctx, commands):
        self.ctx = ctx
        self.commands = commands
        self.activity = ctx.kernel_get_current_activity_atomic()
        self.clock = ctx.kernel_create_stopwatch_atomic(INTERVAL)
        self.latest = None
        self.closed = False

    def report(self, command, phase, done, total):
        if self.closed or command not in self.commands or not isinstance(phase, str) or phase not in _PHASES:
            return
        if type(done) is not int or not 0 <= done < 1 << 53:
            return
        if total is not None and (type(total) is not int or not done <= total < 1 << 53):
            return
        self.latest = command, phase, done, total

    async def watch(self):
        while not self.closed:
            await self.clock.wait_async(sanity=lambda: self.ctx.is_alive)
            await self.ctx.kernel_wait_world_resumed_async()
            if self.closed:
                return
            self.clock.restart()
            if self.latest is None:
                continue
            command, phase, done, total = self.latest
            if phase in ('decode_audio', 'encode_audio'):
                # У аудио счётчики в миллисекундах, у кадров — целые кадры.
                done = f'{done / 1000:g}'
                total = None if total is None else f'{total / 1000:g}'
            value = texts.text('progress_' + phase, done=done)
            if total is not None:
                value += texts.text('progress_total', total=total)
            self.activity.feed.add_message_atomic(Message((TextChunk(f'{command} · {value}'),),
                                                         author=self.activity.id))
