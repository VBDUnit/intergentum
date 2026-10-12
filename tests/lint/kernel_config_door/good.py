# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Семейство kernel_config_* в своём файле: ручка изменения — _async, чтение ожидающего — исключение по имени."""


class KernelConfig:
    async def kernel_config_async(self, **changes):
        return changes

    def kernel_config_pending_atomic(self):
        return {}

    async def kernel_config_reload_async(self):
        return None
