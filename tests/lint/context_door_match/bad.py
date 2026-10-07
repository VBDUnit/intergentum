# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Двери контекста не по классу: нет двери, дверь не того класса, ожидание за атомарной, чужой класс за дверью."""
from kernel.modules.doors import async_door, atomic_door, non_atomic_door


class ModuleContext:
    def kernel_get_acts_atomic(self):  # НАРУШЕНИЕ
        return self._invoke(self._kernel.acts.kernel_get_acts_atomic)

    @non_atomic_door
    def kernel_act_exists_atomic(self, name):  # НАРУШЕНИЕ
        return self._invoke(self._kernel.acts.kernel_act_exists_atomic, name)

    @atomic_door
    async def kernel_find_acts_atomic(self, pattern):  # НАРУШЕНИЕ
        return await self._invoke_async(self._kernel.acts.kernel_find_acts_async, pattern)  # НАРУШЕНИЕ

    @atomic_door
    def kernel_delete_act_atomic(self, name):
        return self._invoke(self._kernel.acts.kernel_delete_act_async, name)  # НАРУШЕНИЕ

    @async_door
    async def kernel_render_text_async(self, template):
        return self._invoke(self._kernel.kernel_render_text_non_atomic, template)  # НАРУШЕНИЕ

    @atomic_door
    def kernel_register_act_atomic(self, name):
        async def inner():
            return await self._invoke_async(self._kernel.acts.kernel_register_act_async, name)
        return self.kernel_find_acts_non_atomic(name)  # НАРУШЕНИЕ

    def helper(self):
        return self.kernel_shutdown_async()
