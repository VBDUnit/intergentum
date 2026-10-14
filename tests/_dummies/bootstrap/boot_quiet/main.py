# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Фикстура стенда бутстрапа: затенение решения проекции (`override_stdio_integration`) — так, как его затенил бы
модуль MCP-сервера. Наружу не уходит запись вызова корневого тула (первое сообщение ленты корневой главной комнаты);
остальное решает затенённый (`base`). Публичная функция зовётся по обязательной процедуре: модуль есть? функция
есть? класс и сигнатура те?"""
BOOTSTRAP = 'bootstrap'
OVERRIDE = 'override_stdio_integration'


def decide(message, base):
    """Запись вызова корневого тула — не наружу; остальное — как решил затенённый."""
    from modules.boot_quiet import state
    ctx = state.CTX
    main_room = ctx.kernel_get_main_room_atomic()
    if main_room is not None:
        root = ctx.kernel_get_activity_atomic(main_room).root_id
        if ctx.kernel_get_feed_length_atomic(root) and ctx.kernel_get_message_at_atomic(root, 0).id == message.id:
            return False
    state.BASE_CALLS += 1
    return base(message)


def init(ctx):
    from kernel.modules import FUNCTION_ATOMIC
    from modules.boot_quiet import state
    state.CTX = ctx
    if not ctx.kernel_module_exists_atomic(BOOTSTRAP):
        raise RuntimeError('фикстура затенения: модуля bootstrap нет')
    functions = {info.name: info for info in ctx.kernel_get_module_public_functions_atomic(BOOTSTRAP)}
    info = functions.get(OVERRIDE)
    if info is None or info.function_class != FUNCTION_ATOMIC or 'decide' not in info.signature:
        raise RuntimeError(f'фикстура затенения: у bootstrap нет {OVERRIDE}(decide) класса atomic: {info}')
    ctx.kernel_call_module_function_atomic(BOOTSTRAP, OVERRIDE, decide)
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
