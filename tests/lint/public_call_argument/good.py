# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Данные, идентификаторы, пульт; обработчик — в подписку на публичное событие."""
from kernel.modules import remote_control


@remote_control
class Action:
    async def run_tool_async(self, name):
        return name


def on_grants(activity_id):
    return activity_id


async def call(ctx, activity_id):
    ctx.kernel_call_module_function_atomic('other', 'take', 1, 'two', {'three': [3]}, activity_id)
    ctx.kernel_call_module_function_atomic('roles', 'subscribe_grants_changed_event_async', on_grants)
    return await ctx.kernel_call_module_function_async('other', 'take', Action())
