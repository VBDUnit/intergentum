# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стадия «асинхронная подготовка к выгрузке» (арх 060; ТЗ 1.15ж, пакет 1.18): модуль дописывает очереди до unload."""
import asyncio


def init(ctx):
    from tests._dummies.modules_manager import journal
    journal.record(ctx.module_name)
    return None


async def prepare_unload_async(ctx):
    from kernel.notifications import SEVERITY_INFO
    from tests._dummies.modules_manager import journal
    journal.record('prepare:' + ctx.module_name)
    await asyncio.sleep(0.02)
    ctx.kernel_notify_atomic(SEVERITY_INFO, 'prep_ok.preparing', 'контекст жив на стадии подготовки')
    journal.record('prepared:' + ctx.module_name)


def unload(ctx):
    from tests._dummies.modules_manager import journal
    journal.record('unload:' + ctx.module_name)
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
