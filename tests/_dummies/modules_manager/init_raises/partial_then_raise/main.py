# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Регистрирует тул и подписку, потом падает в init."""


def init(ctx):
    from tests._dummies.modules_manager import journal
    from modules.partial_then_raise.tools.noop import DESCRIPTION, body
    ctx.kernel_register_tool_atomic("partial_noop", body, DESCRIPTION, (), default_timeout=0)
    journal.record("partial_then_raise:registered")
    raise RuntimeError("init упал после регистрации")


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
