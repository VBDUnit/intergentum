# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Окно контекста агента — одно место на весь модуль и для соседей (решение архитектора 29.10): окно модели агента от
инференса, а если его не узнать — условное окно `[limits].default_context_window`. По нему раскрываются цели политики
долей окна; автосжатие берёт его публичной функцией `compress_get_context_window` для порога и шапки ноды."""
from kernel.modules import FUNCTION_NON_ATOMIC
from modules.compress import state

INFERENCE = 'inference'
CONTEXT_WINDOW = 'inference_get_context_window'


def context_window(ctx, activity_id):
    """`(окно, известно_ли)`: окно модели агента — публичной функцией инференса по процедуре 060; нет агента
    (`None`, не агент), инференса, функции или ответа — `(условное окно, False)`."""
    if activity_id is not None and ctx.kernel_module_exists_atomic(INFERENCE) and any(
            info.name == CONTEXT_WINDOW and info.function_class == FUNCTION_NON_ATOMIC
            for info in ctx.kernel_get_module_public_functions_atomic(INFERENCE)):
        try:
            window = ctx.kernel_call_module_function_non_atomic(INFERENCE, CONTEXT_WINDOW, activity_id)
        except ValueError:
            window = None                   # не агент либо провайдер агенту не выбирается
        if isinstance(window, int) and not isinstance(window, bool) and window > 0:
            return window, True
    return state.SETTINGS.limits.default_context_window, False
