# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Образец местных часов сервера для видимых часов окна."""
import calendar

from kernel.acts.names import LOCAL_TIME_ACT_NAME

from modules.gui.server.commands import FUNCTION


class ClockIntents:
    def __init__(self, ctx):
        self._ctx = ctx

    def register(self, commands):
        commands.add('clock_sample', FUNCTION, self.sample)

    async def sample(self, args, command):
        local = self._ctx.kernel_get_act_atomic(LOCAL_TIME_ACT_NAME).run().value
        # Поля местного времени на условной шкале UTC. Смещение уже учтено самим актом.
        local_ms = calendar.timegm(local[:6]) * 1000 + local[6] // 1000
        return {'local_ms': local_ms}
