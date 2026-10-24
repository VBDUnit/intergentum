# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Фикстура стенда бутстрапа: затенение отправки наружу (`override_stdio_integration(send=…)`) — так, как его затенил
бы модуль MCP-сервера. Наружу не уходит запись вызова корневого тула (первое сообщение ленты корневой главной
комнаты); остальное отправляет затенённый (`base`). Затеняющая — своя публичная функция `quiet_send`; публичная
функция bootstrap зовётся по обязательной процедуре: модуль есть? функция есть? класс и сигнатура те?"""
BOOTSTRAP = 'bootstrap'
OVERRIDE = 'override_stdio_integration'
QUIET_SEND = 'quiet_send'


def quiet_send(message, base):
    """Запись вызова корневого тула — не наружу; остальное — затенённой отправкой."""
    from modules.boot_quiet import state
    ctx = state.CTX
    main_room = ctx.kernel_get_main_room_atomic()
    if main_room is not None:
        root = ctx.kernel_get_activity_atomic(main_room).root_id
        if ctx.kernel_get_feed_length_atomic(root) and ctx.kernel_get_message_at_atomic(root, 0).id == message.id:
            return None
    state.BASE_CALLS += 1
    return base.send_atomic(message)


def _override(_payload):
    """Все модули загружены: затенение по обязательной процедуре — модуль есть? функция есть? класс тот?"""
    from kernel.modules import FUNCTION_ATOMIC
    from modules.boot_quiet import state
    ctx = state.CTX
    if not ctx.kernel_module_exists_atomic(BOOTSTRAP):
        raise RuntimeError('фикстура затенения: модуля bootstrap нет')
    info = {item.name: item for item in ctx.kernel_get_module_public_functions_atomic(BOOTSTRAP)}.get(OVERRIDE)
    if info is None or info.function_class != FUNCTION_ATOMIC or 'send' not in info.signature:
        raise RuntimeError(f'фикстура затенения: у bootstrap нет {OVERRIDE}(send, deliver) класса atomic: {info}')
    ctx.kernel_call_module_function_atomic(BOOTSTRAP, OVERRIDE, send=(ctx.module_name, QUIET_SEND))
    return None


def init(ctx):
    from kernel.events import FORM_SYNC
    from kernel.modules import ALL_MODULES_LOADED, FUNCTION_ATOMIC
    from modules.boot_quiet import state
    state.CTX = ctx
    ctx.kernel_register_public_function_atomic(QUIET_SEND, quiet_send, 'Отправка наружу без записи вызова корня.',
                                               FUNCTION_ATOMIC)
    # В init система ещё не работает: с bootstrap говорим, когда загружены все модули (навык modules §5 шаг 13, арх 060).
    # Синхронно — раньше, чем bootstrap поднимет корневую задачей.
    ctx.kernel_subscribe_atomic(ALL_MODULES_LOADED, _override, FORM_SYNC)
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
