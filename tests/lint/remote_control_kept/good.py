# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Пульт используют во время вызова; локальная переменная — можно."""
from kernel.modules import RemoteControl


async def drop(activity_id, item, action: RemoteControl):
    current = action
    await current.run_tool_async('assign_role', {'target_activity_id': activity_id, 'role': item})
    return None
