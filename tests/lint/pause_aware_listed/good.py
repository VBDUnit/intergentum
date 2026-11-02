# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Соблюдатель `pause_aware_listed`: флаг выключен явно — в вызове регистрации и в словаре-дескрипторе."""
NAME = 'demo_tool'


def init(ctx):
    ctx.kernel_register_tool_atomic(NAME, body, {}, default_timeout=0, pause_aware=False)
    ctx.kernel_register_tool_atomic(body=body, **descriptor())


def descriptor():
    return dict(name=NAME, description={}, pause_aware=False)


async def body():
    return None
