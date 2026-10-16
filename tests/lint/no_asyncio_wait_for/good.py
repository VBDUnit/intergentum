# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Срок — квантами с предикатом актуальности: задача ядра и `result_within_async`, по сроку задача не отменяется."""
from kernel import system_acts


async def resolve(kernel, handle):
    return await handle.result_within_async(19.92, system_acts.monotonic, alive=kernel.is_alive)
