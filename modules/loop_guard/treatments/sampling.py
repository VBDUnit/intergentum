# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сэмплинг-сдвиг, острый (П2 канона, v26.41/v26.57): надбавка к параметру выборки агента регулировкой инференса
(`inference_adjust`, `sampling.<параметр>_delta`). Надбавка затухает сама с каждым ответом — откатывать нечего."""
from kernel.modules.model import FUNCTION_ATOMIC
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
