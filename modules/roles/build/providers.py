# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Провайдеры для ключей описаний тулов `{{inference.provider_count}}` / `{{inference.provider_list}}` (арх ролей,
каркас описания `create_agent`; решение архитектора 23.10 «всегда владелец тула»).

Сборка набора спрашивает инференс перед описаниями — по процедуре 060 (модуль есть? функция есть? класс
«атомарно-быстрая»?) — и кладёт ответ в `state.PROVIDERS`; резолвер берёт готовое и сам за данными не ходит (060).
Инференса или функции нет — `None`: резолвер отдаёт умолчание «провайдер один»."""
import dataclasses

from kernel.modules import FUNCTION_ATOMIC

INFERENCE = 'inference'
COUNT = 'inference_get_provider_count'
LIST = 'inference_get_provider_list'


@dataclasses.dataclass(frozen=True)
class Providers:
    count: int
    items: tuple


def collect(ctx):
    """`Providers` от инференса или `None` — спросить не у кого."""
    if not ctx.kernel_module_exists_atomic(INFERENCE):
        return None
    functions = {item.name: item for item in ctx.kernel_get_module_public_functions_atomic(INFERENCE)}
    if any(name not in functions or functions[name].function_class != FUNCTION_ATOMIC for name in (COUNT, LIST)):
        return None
    count = ctx.kernel_call_module_function_atomic(INFERENCE, COUNT)
    items = ctx.kernel_call_module_function_atomic(INFERENCE, LIST)
    return Providers(count, tuple(items))
