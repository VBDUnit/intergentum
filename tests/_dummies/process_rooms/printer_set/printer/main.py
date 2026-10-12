# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Фикстура точки входа (ТЗ 1.14 §4 п.11): посторонний вывод в init уходит в stderr, канал stdout стерилен; по «все
модули загружены» — штатная остановка с кодом 0."""

CTX = None


async def _stop(payload):
    await CTX.kernel_shutdown_async(0)


def init(ctx):
    global CTX
    from kernel.events import FORM_ASYNC_TASK
    from kernel.modules import ALL_MODULES_LOADED
    CTX = ctx
    print('посторонний вывод модуля')                     # noqa: T201 — именно это и проверяет тест
    ctx.kernel_subscribe_atomic(ALL_MODULES_LOADED, _stop, FORM_ASYNC_TASK)
    return None


def unload(ctx):
    return None


def get_i_state(ctx, capture, tool_activities):
    return None


def get_p_state(ctx, capture, tool_activities, prev_i, prev_p_list):
    return None


def restore_state(ctx, i_state, p_state_list, load_params):
    return None


def get_tool_i_state(ctx, capture, tool_activity):
    return None


def get_tool_p_state(ctx, capture, tool_activity, prev_i, prev_p_list):
    return None


def restore_tool_state(ctx, tool_activity, i_state, p_states, load_params):
    return None
