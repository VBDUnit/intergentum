# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Каждая дверь по своему постфиксу и зовёт только свой класс; вложенная функция — не тело двери."""
from kernel.modules.doors import async_door, atomic_door, long_atomic_door, non_atomic_door


class ModuleContext:
    @atomic_door
    def kernel_get_acts_atomic(self):
        return self._invoke(self._kernel.acts.kernel_get_acts_atomic)

    @non_atomic_door
    def kernel_parse_text_template_non_atomic(self, template, options=None):
        return self._invoke(self._kernel.kernel_parse_text_template_non_atomic, template, options)

    @long_atomic_door
    def kernel_delete_room_contents_long_atomic(self, room):
        return self._invoke(self._kernel.activities.kernel_delete_room_contents_long_atomic, room)

    @async_door
    async def kernel_render_text_async(self, template, data=None):
        return await self._invoke_async(self._kernel.kernel_render_text_async, template, data)

    @atomic_door
    def kernel_emit_lazy_atomic(self, name, factory):
        def make():
            return factory()
        return self._invoke(self._kernel.events.kernel_emit_lazy_atomic, name, make)

    def _check_alive(self):
        return self._alive

