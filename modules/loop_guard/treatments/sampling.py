# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сэмплинг-сдвиг, острый (П2 канона, v26.41/v26.57): надбавка к параметру выборки агента регулировкой инференса
(`inference_adjust`, `sampling.<параметр>_delta`). Надбавка затухает сама с каждым ответом — откатывать нечего."""
from kernel.modules.model import FUNCTION_ATOMIC, FUNCTION_NON_ATOMIC
from modules.loop_guard.treatments.base import INFERENCE, Treatment

ADJUST_FUNCTION = 'inference_adjust'


class SamplingShiftDelta(Treatment):
    name = 'sampling_shift_delta'
    needs = (INFERENCE,)
    badge = 'thermometer'

    async def apply(self, cure, step):
        ctx = cure.ctx
        if not ctx.kernel_module_exists_atomic(INFERENCE):
            return
        functions = {info.name: info for info in ctx.kernel_get_module_public_functions_atomic(INFERENCE)}
        info = functions.get(ADJUST_FUNCTION)
        if info is None or info.function_class != FUNCTION_ATOMIC:
            return                                       # договор инференса другой: сдвигать нечем
        parameter = step.get('param', 'temperature')
        value = step.get('value', 0.2)
        ctx.kernel_call_module_function_atomic(INFERENCE, ADJUST_FUNCTION, cure.agent_id,
                                               {f'sampling.{parameter}_delta': value})


GET_EFFECTIVE_FUNCTION = 'inference_get_effective'


class SamplingShiftBase(Treatment):
    """Сэмплинг-сдвиг, хронический (П2 канона): двигает БАЗУ агента обычной регулировкой — навсегда. Сильная операция по
    оси сохранности (меняет агента), поэтому не такт, а правило политики `chronic` по счётчику инцидентов агента
    («хронически лупится на своей базе — его температуры мало»), с потолком `max`."""
    name = 'sampling_shift_base'
    needs = (INFERENCE,)
    badge = 'thermometer'

    async def apply(self, cure, step):
        ctx = cure.ctx
        if not ctx.kernel_module_exists_atomic(INFERENCE):
            return
        functions = {info.name: info for info in ctx.kernel_get_module_public_functions_atomic(INFERENCE)}
        adjust, effective = functions.get(ADJUST_FUNCTION), functions.get(GET_EFFECTIVE_FUNCTION)
        if adjust is None or adjust.function_class != FUNCTION_ATOMIC or effective is None \
                or effective.function_class != FUNCTION_NON_ATOMIC:
            return
        parameter = step.get('param', 'temperature')
        name = f'sampling.{parameter}'
        current = ctx.kernel_call_module_function_non_atomic(INFERENCE, GET_EFFECTIVE_FUNCTION, cure.agent_id)
        value = current.get(name, (None, None))[0] if isinstance(current, dict) else None
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            value = step.get('default', 0.7)             # базы нет нигде — от обычного умолчания провайдеров
        shifted = min(float(value) + float(step.get('value', 0.1)), float(step.get('max', 1.2)))
        if shifted > value:
            ctx.kernel_call_module_function_atomic(INFERENCE, ADJUST_FUNCTION, cure.agent_id, {name: shifted})
