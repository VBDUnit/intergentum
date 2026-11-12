# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Управляющие лечения (П2 канона): оборвать генерацию, остановить агента, только записать в журнал."""
from kernel.activities import MessageNotFoundError
from kernel.modules.model import FUNCTION_ASYNC, FUNCTION_NON_ATOMIC
from kernel.notifications import SEVERITY_INFO, SEVERITY_WARNING
from modules.loop_guard.detectors.base import StreamTarget
from modules.loop_guard.treatments.base import INFERENCE, Treatment

ABORT_FUNCTION = 'inference_abort_generation'
REQUEST_FUNCTION = 'inference_request_generation'


class Abort(Treatment):
    """Оборвать идущую генерацию агента (`inference_abort_generation`, любая фаза): петля не должна дописываться,
    пока её лечат. Генерации нет — ничего (поток уже кончился, лечим ленту)."""
    name = 'abort'
    needs = (INFERENCE,)

    async def apply(self, cure, step):
        ctx = cure.ctx
        if not ctx.kernel_module_exists_atomic(INFERENCE):
            return                                       # инференса нет — и генерации нет
        functions = {info.name: info for info in ctx.kernel_get_module_public_functions_atomic(INFERENCE)}
        info = functions.get(ABORT_FUNCTION)
        if info is None or info.function_class != FUNCTION_ASYNC:
            return                                       # договор инференса другой: оборвать нечем, лечим ленту
        await ctx.kernel_call_module_function_async(INFERENCE, ABORT_FUNCTION, cure.agent_id)


class AbortRetry(Treatment):
    """Перезапуск шага (П2 канона, `ABORT_RETRY`): сорвавшийся ответ убирается целиком, генерация ставится заново
    (`inference_request_generation`) — с той выборкой, что уже сдвинута шагами такта. Отдельного нового seed нет: seed
    агентам не задаётся, и каждая генерация и так новая. Вердикт не про поток (ответ уже закончен) — убирать нечего,
    генерация всё равно ставится: если лента кончается ответом самого агента, инференс сам решит, что генерировать
    нечего, — для таких такт держит пломбу."""
    name = 'abort_retry'
    needs = (INFERENCE,)
    fallback = 'fill_text_s'
    badge = 'restart'

    async def apply(self, cure, step):
        ctx = cure.ctx
        if not ctx.kernel_module_exists_atomic(INFERENCE):
            return
        functions = {info.name: info for info in ctx.kernel_get_module_public_functions_atomic(INFERENCE)}
        info = functions.get(REQUEST_FUNCTION)
        if info is None or info.function_class != FUNCTION_NON_ATOMIC:
            return                                       # договор инференса другой: перезапускать нечем
        target = cure.verdict.target
        if isinstance(target, StreamTarget):
            try:
                ctx.kernel_remove_message_atomic(cure.agent_id, target.message_id)
            except MessageNotFoundError:
                pass                                     # ответа уже нет — убирать нечего
        ctx.kernel_call_module_function_non_atomic(INFERENCE, REQUEST_FUNCTION, cure.agent_id)


class Stop(Treatment):
    """Остановить агента: WARNING `loop_guard.stopped` и удаление активности; пересылка доставит его последнее
    сообщение (арх §14а). Лестница исчерпана — дальше лечить нечем."""
    name = 'stop'
    badge = 'ambulance'

    async def apply(self, cure, step):
        ctx = cure.ctx
        verdict = cure.verdict
        ctx.kernel_notify_atomic(SEVERITY_WARNING, 'loop_guard.stopped',
                                 f'агент {cure.agent_id.value} остановлен: зацикливание не прошло после такта '
                                 f'{cure.tact + 1} (детектор {verdict.detector}, повторов {verdict.repeats}, '
                                 f'инцидент {cure.number})')
        cure.stopped = True
        await ctx.kernel_delete_activity_async(cure.agent_id)


class LogOnly(Treatment):
    """Только журнал: агента не трогать (INFO)."""
    name = 'log_only'

    async def apply(self, cure, step):
        cure.ctx.kernel_notify_atomic(SEVERITY_INFO, 'loop_guard.loop_noted',
                                      f'агент {cure.agent_id.value}: зацикливание (детектор {cure.verdict.detector}), '
                                      f'политика велит только записать')
