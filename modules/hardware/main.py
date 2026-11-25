# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Железный модуль. Регистрирует тул из architecture_module_hardware.md."""
import os

from kernel.events import FORM_SYNC
from kernel.modules import MODULE_SETTINGS_CHANGED
from kernel.notifications import SEVERITY_ERROR
from kernel.tools import ToolInUseError
from modules.hardware import state, texts
from modules.hardware.assertions.access import ASSERTIONS
from modules.hardware.handlers.settings import on_settings_changed
from modules.hardware.schema import HardwareSettings
from modules.hardware.session import CollectorError, CollectorSession
from modules.hardware.tools import get_hardware_info


def init(ctx):
    state.reset()
    state.CTX = ctx
    state.SETTINGS = ctx.kernel_get_module_settings_atomic(HardwareSettings)
    folder = ctx.kernel_get_module_info_atomic('hardware').path
    state.SKILL_ROOT = os.path.join(folder, '.skills')
    state.TEXTS = texts.load(ctx, folder)
    state.SESSION = CollectorSession(ctx, os.path.dirname(os.path.dirname(folder)))
    for descriptor in ASSERTIONS:
        ctx.kernel_register_assertion_atomic(**descriptor)
    ctx.kernel_register_tool_atomic(body=get_hardware_info.body, **get_hardware_info.DESCRIPTOR)
    state.SUBSCRIPTION = ctx.kernel_subscribe_atomic(MODULE_SETTINGS_CHANGED, on_settings_changed, FORM_SYNC, 0)


async def prepare_unload_async(ctx):
    if state.SESSION is not None:
        try:
            await state.SESSION.close_async()
        except (CollectorError, TimeoutError):
            ctx.kernel_notify_atomic(SEVERITY_ERROR, 'hardware.collector_cleanup_failed', texts.variant('cleanup'))


def unload(ctx):
    if state.SUBSCRIPTION is not None:
        ctx.kernel_unsubscribe_atomic(state.SUBSCRIPTION)
    try:
        ctx.kernel_delete_tool_atomic(get_hardware_info.DESCRIPTOR['name'])
    except ToolInUseError:
        pass
    for descriptor in reversed(ASSERTIONS):
        ctx.kernel_delete_assertion_atomic(descriptor['name'])
    state.reset()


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


def restore_tool_state(ctx, tool_activity, tool_i_state, tool_p_states, load_params):
    return get_hardware_info.aborted
