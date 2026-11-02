# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Нарушитель `pause_aware_listed`: флаг у тула не из перечня и флаг в нестатической форме."""
NAME = 'demo_server'
FLAG = True


def init(ctx):
    ctx.kernel_register_tool_atomic(NAME, body, {}, default_timeout=0, pause_aware=True)  # НАРУШЕНИЕ
    ctx.kernel_register_tool_atomic(NAME, body, {}, default_timeout=0, pause_aware=FLAG)  # НАРУШЕНИЕ
    ctx.kernel_register_tool_atomic(f'{NAME}_2', body, {}, default_timeout=0, pause_aware=True)  # НАРУШЕНИЕ
    descriptor = dict(name=NAME, description={})
    descriptor['pause_aware'] = True  # НАРУШЕНИЕ
    ctx.kernel_register_tool_atomic(body=body, **descriptor)
    setup(pause_aware=True)  # НАРУШЕНИЕ
    return {'name': other_name(), 'pause_aware': True}  # НАРУШЕНИЕ


async def body():
    return None


def setup(**kwargs):
    return kwargs


def other_name():
    return 'demo'
