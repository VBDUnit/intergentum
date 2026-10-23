# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Окно контекста модели агента для подбора детализации роли (арх модуля, справочный блок установки, v26.53-cf;
решение архитектора 23.10, В1): живому агенту — `inference_get_context_window`, будущему ребёнку `create_agent` —
`inference_get_child_context_window(родитель, прицел)` до рождения. Процедура 060 на месте вызова: модуль есть?
функция есть? класс «долгая синхронная»? Инференса, функции или провайдера нет — `None`: роль ставится полной
детализацией, честная деградация."""
from kernel.modules import FUNCTION_NON_ATOMIC

INFERENCE = 'inference'
OF_AGENT = 'inference_get_context_window'
OF_CHILD = 'inference_get_child_context_window'


def _callable(ctx, name):
    if not ctx.kernel_module_exists_atomic(INFERENCE):
        return False
    functions = {item.name: item for item in ctx.kernel_get_module_public_functions_atomic(INFERENCE)}
    function = functions.get(name)
    return function is not None and function.function_class == FUNCTION_NON_ATOMIC


def of_agent(ctx, agent_id):
    """Окно модели живого агента или `None`."""
    if not _callable(ctx, OF_AGENT):
        return None
    try:
        return ctx.kernel_call_module_function_non_atomic(INFERENCE, OF_AGENT, agent_id)
    except ValueError:
        return None                     # провайдер не выбирается: окна нет — полная детализация


def of_child(ctx, parent_id, adjustments):
    """Окно модели будущего ребёнка `parent_id` с прицелом `adjustments` или `None`."""
    if not _callable(ctx, OF_CHILD):
        return None
    try:
        return ctx.kernel_call_module_function_non_atomic(INFERENCE, OF_CHILD, parent_id, dict(adjustments))
    except ValueError:
        return None
