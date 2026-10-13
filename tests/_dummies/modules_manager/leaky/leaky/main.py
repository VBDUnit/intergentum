# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Регистрирует всё и ничего не снимает: автоснятие ядром по журналу контекста."""


def init(ctx):
    from tests._dummies.modules_manager import journal
    from modules.leaky import state
    from modules.leaky.acts.probe import body as act_body
    from modules.leaky.assertions.checks import is_ok, prose
    from modules.leaky.effectors.size import SizeSession
    from modules.leaky.handlers.on_loaded import on_all_loaded
    from modules.leaky.public.api import ping
    from modules.leaky.tools.noop import DESCRIPTION, body
    from kernel.acts import SYNC
    from kernel.events import FORM_SYNC, SCOPE_UNDER_LOCK
    from kernel.modules import FUNCTION_ATOMIC
    from kernel.multimodal import Analyzer
    state.CTX = ctx
    ctx.kernel_register_event_kind_atomic("leaky_thing_happened_atomic", "тестовый тип", SCOPE_UNDER_LOCK)
    ctx.kernel_register_act_atomic("leaky.probe.read", act_body, ("local",), (), SYNC, "проба")
    ctx.kernel_register_assertion_atomic("leaky.is_ok", is_ok, (), True, "ок?", prose=prose())
    ctx.kernel_register_effector_atomic(Analyzer(name="analyzer_leaky_size", session=SizeSession, input_types=("test/raw",),
                                                 max_duration=9.05))
    ctx.kernel_register_public_function_atomic("ping", ping, "эхо", FUNCTION_ATOMIC)
    ctx.kernel_register_tool_atomic("leaky_noop", body, DESCRIPTION, (), default_timeout=0)
    state.SUBSCRIPTION = ctx.kernel_subscribe_atomic("all_modules_loaded_atomic", on_all_loaded, FORM_SYNC)
    journal.record("leaky:init")
    return None


def unload(ctx):
    from tests._dummies.modules_manager import journal
    from modules.leaky import state
    journal.record("leaky:unload")
    state.UNLOAD_CTX = ctx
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
