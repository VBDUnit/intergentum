# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стадия подготовки к выгрузке с лишним аргументом — не по протоколу, модуль не грузится."""


def init(ctx):
    return None


async def prepare_unload_async(ctx, extra):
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
