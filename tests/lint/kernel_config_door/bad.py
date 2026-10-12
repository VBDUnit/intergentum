# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ручки настроек ядра не на месте (не файл семейства) и не того класса (не _async)."""


class KernelDemo:
    async def kernel_config_async(self, **changes):  # НАРУШЕНИЕ
        return changes

    def kernel_config_set_language_atomic(self, value):  # НАРУШЕНИЕ
        return value

    def kernel_config_pending_atomic(self):  # НАРУШЕНИЕ
        return {}
