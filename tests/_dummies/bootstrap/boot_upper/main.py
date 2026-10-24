# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Фикстура стенда бутстрапа: затенение обеих сторон интеграции (`override_stdio_integration(send=…, deliver=…)`).
Вход — асинхронная доставка с изменённым сообщением: текст собеседника в верхнем регистре (тот же идентификатор);
выход — отправка, которая зовёт затенённую дважды для ответов эха (`base` 0..n раз)."""
BOOTSTRAP = 'bootstrap'
OVERRIDE = 'override_stdio_integration'
UPPER_DELIVER = 'upper_deliver'
TWICE_SEND = 'twice_send'
#: Начало ответа корня-эха (`boot_echo`): такие сообщения уходят наружу дважды.
ECHO_PREFIX = 'эхо: '


async def upper_deliver(message, base):
    """Сообщение собеседника — внутрь в верхнем регистре, затенённой доставкой."""
    from kernel.entities.chunks import TextChunk
    from kernel.entities.message import Message
    text = ''.join(chunk.text for chunk in message.chunks_non_atomic() if isinstance(chunk, TextChunk))
    return await base.deliver_async(Message((TextChunk(text.upper()),), identifier=message.id))


def twice_send(message, base):
    """Ответ эха — наружу дважды, остальное — один раз."""
    from kernel.entities.chunks import TextChunk
    chunks = message.chunks_non_atomic()
    times = 2 if chunks and isinstance(chunks[0], TextChunk) and chunks[0].text.startswith(ECHO_PREFIX) else 1
    for _ in range(times):
        base.send_atomic(message)
    return None


def _override(_payload):
    """Все модули загружены: затенение по обязательной процедуре — модуль есть? функция есть? класс тот?"""
    from kernel.modules import FUNCTION_ATOMIC
    from modules.boot_upper import state
    ctx = state.CTX
    if not ctx.kernel_module_exists_atomic(BOOTSTRAP):
        raise RuntimeError('фикстура затенения: модуля bootstrap нет')
    info = {item.name: item for item in ctx.kernel_get_module_public_functions_atomic(BOOTSTRAP)}.get(OVERRIDE)
    if info is None or info.function_class != FUNCTION_ATOMIC or 'send' not in info.signature:
        raise RuntimeError(f'фикстура затенения: у bootstrap нет {OVERRIDE}(send, deliver) класса atomic: {info}')
    ctx.kernel_call_module_function_atomic(BOOTSTRAP, OVERRIDE, send=(ctx.module_name, TWICE_SEND),
                                           deliver=(ctx.module_name, UPPER_DELIVER))
    return None


def init(ctx):
    from kernel.events import FORM_SYNC
    from kernel.modules import ALL_MODULES_LOADED, FUNCTION_ASYNC, FUNCTION_ATOMIC
    from modules.boot_upper import state
    state.CTX = ctx
    ctx.kernel_register_public_function_atomic(UPPER_DELIVER, upper_deliver, 'Вход в верхнем регистре.', FUNCTION_ASYNC)
    ctx.kernel_register_public_function_atomic(TWICE_SEND, twice_send, 'Ответ эха наружу дважды.', FUNCTION_ATOMIC)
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
