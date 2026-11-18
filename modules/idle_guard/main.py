# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Протокол модуля обнаружения аномально неактивных активностей."""
import os

from kernel.activities import ACTIVITY_DELETED_EVENT, MESSAGE_ADDED_EVENTS, MESSAGE_CHANGED_EVENTS
from kernel.activities.manager import CAS_ADD, CREATE_AGENT, CREATE_AGENT_ROOM, CREATE_LAUNCHED_ROOM, CREATE_TOOL, CREATE_TOOL_ROOM
from kernel.events import FORM_SYNC
from kernel.modules.model import FUNCTION_ASYNC, FUNCTION_ATOMIC
from modules.idle_guard import policy, schema, state
from modules.idle_guard.handlers import feed, lifecycle

FOLDER = os.path.dirname(__file__)


def _on_modules_ready(payload):
    from modules.idle_guard import scanner
    ctx = state.CTX
    subscribe = 'subscribe_after_receive_completed_event_sync'
    if ctx.kernel_module_exists_atomic('inference') and any(
        fn.name == subscribe and fn.function_class == FUNCTION_ATOMIC
        for fn in ctx.kernel_get_module_public_functions_atomic('inference')
    ):
        state.EMPTY_SUBSCRIPTION = ctx.kernel_call_module_function_atomic(
            'inference', subscribe, lifecycle.on_generation_completed)
    state.TASK = ctx.kernel_spawn_task_non_atomic(scanner.run, name='idle_guard.scan')


def init(ctx):
    from modules.idle_guard.public.gui import FUNCTIONS
    state.reset()
    state.CTX = ctx
    state.SETTINGS = schema.validate(ctx.kernel_get_module_settings_atomic(schema.Settings))
    state.BANKS, state.POLICIES = policy.load(ctx, FOLDER, state.SETTINGS)
    for name, function, description in FUNCTIONS:
        ctx.kernel_register_public_function_atomic(name, function, description, FUNCTION_ASYNC)
    subscriptions = [(event, feed.on_added) for event in MESSAGE_ADDED_EVENTS]
    subscriptions += [(event, feed.on_changed) for event in MESSAGE_CHANGED_EVENTS]
    subscriptions += [(operation[1], lifecycle.on_created) for operation in
                      (CREATE_AGENT, CREATE_TOOL, CREATE_AGENT_ROOM, CREATE_TOOL_ROOM, CREATE_LAUNCHED_ROOM)]
    subscriptions += [
        (ACTIVITY_DELETED_EVENT, lifecycle.on_deleted),
        ('snapshot_loading_atomic', lifecycle.on_loading),
        ('snapshot_loaded_atomic', lifecycle.on_loaded),
        (CAS_ADD[0], feed.before_publication),
        ('all_modules_loaded_atomic', _on_modules_ready),
    ]
    state.SUBSCRIPTIONS = tuple(ctx.kernel_subscribe_atomic(event, handler, FORM_SYNC)
                                for event, handler in subscriptions)


def unload(ctx):
    from modules.idle_guard.public.gui import FUNCTIONS
    if state.TASK is not None:
        state.TASK.cancel()
    for subscription in reversed(state.SUBSCRIPTIONS):
        ctx.kernel_unsubscribe_atomic(subscription)
    unsubscribe = 'unsubscribe_after_receive_completed_event_sync'
    if state.EMPTY_SUBSCRIPTION is not None and ctx.kernel_module_exists_atomic('inference') and any(
        fn.name == unsubscribe and fn.function_class == FUNCTION_ATOMIC
        for fn in ctx.kernel_get_module_public_functions_atomic('inference')
    ):
        ctx.kernel_call_module_function_atomic('inference', unsubscribe, state.EMPTY_SUBSCRIPTION)
    for name, _, _ in reversed(FUNCTIONS):
        ctx.kernel_unregister_public_function_atomic(name)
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


def restore_tool_state(ctx, tool_activity, i_state, p_states, load_params):
    return None
