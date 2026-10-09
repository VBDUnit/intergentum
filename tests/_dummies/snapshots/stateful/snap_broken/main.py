# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Падающий модуль: обе функции состояния бросают — записи модуля в кадре нет, кадр отдаётся."""


def init(ctx):
    return None


def unload(ctx):
    return None


def get_i_state(ctx, tool_activities):
    raise RuntimeError('snap_broken: состояние недоступно')


def get_p_state(ctx, tool_activities, prev_i, prev_p_list):
    raise RuntimeError('snap_broken: диф недоступен')


def restore_state(ctx, i_state, p_state_list, load_params):
    return None


def get_tool_i_state(ctx, tool_activity):
    return None


def get_tool_p_state(ctx, tool_activity, prev_i, prev_p_list):
    return None


def restore_tool_state(ctx, tool_activity, i_state, p_states, load_params):
    return None
