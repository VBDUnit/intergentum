# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Функции состояния прежней формы — без описания захвата вторым аргументом (ТЗ 1.15е-0 §2): нарушение протокола,
модуль не грузится — иначе первый же кадр упал бы у него с ошибкой арности."""


def init(ctx):
    return None


def unload(ctx):
    return None


def get_i_state(ctx, tool_activities):
    return None


def get_p_state(ctx, tool_activities, prev_i, prev_p_list):
    return None


def restore_state(ctx, i_state, p_state_list, load_params):
    return None


def get_tool_i_state(ctx, tool_activity):
    return None


def get_tool_p_state(ctx, tool_activity, prev_i, prev_p_list):
    return None


def restore_tool_state(ctx, tool_activity, i_state, p_states, load_params):
    return None
