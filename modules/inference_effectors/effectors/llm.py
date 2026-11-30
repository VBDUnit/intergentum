# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Два эффектора модуля (арх §9): `converter_any_llm` — набор чанков любого типа + системный промпт → текстовый чанк
(ответ модели целиком); `analyzer_any_llm_judge` — то же → `{value: число}` с переспросами. Одно тело — служебная
комната `room.Call`; отличаются видом паспорта и разбором ответа. Асинхронные, только в процессе системы (тело
работает с лентами и публичными функциями инференса), не маршрутизируемые."""
from kernel.entities.chunks import TextChunk
from kernel.multimodal import (EXECUTION_IN_PROCESS_ONLY, UNIVERSAL_BINARY_AND_TEXT, Analyzer, AsyncSingleShotSession,
                               Converter, Field)
from kernel.notifications import SEVERITY_WARNING
from modules.inference_effectors import judge, room, state

CONVERTER = 'converter_any_llm'
ANALYZER = 'analyzer_any_llm_judge'
TEXT_PLAIN = 'text/plain'
#: Запас сверх сроков ответов: комната, регулировка, снос (арх §9).
SPARE_SEC = 60

PARAMETERS = (
    Field('system_prompt', 'str', description='системный промпт — стена текста для агента'),
    Field('model_selector', 'any', default=None,
          description='«same_as_target» или словарь регулировок инференса; нет — умолчание инференса'),
    Field('target_activity_id', 'str', default='', description='чью ленту обрабатывают — для same_as_target'),
)
VALUE_SCHEMA = (Field('value', 'float', description='число ответа модели'),)


class ConverterSession(AsyncSingleShotSession):
    """Ответ модели целиком → текстовый чанк; пустой — ошибка."""

    async def process(self, input, parameters):
        async with room.Call(state.CTX, CONVERTER) as call:
            text = await call.ask_async(input, parameters['system_prompt'], parameters['model_selector'],
                                        parameters['target_activity_id'],
                                        fit_context_window=parameters['fit_context_window'])
        if not text or not text.strip():
            raise room.failure('модель ответила пусто')
        return TextChunk(text, type_hint=TEXT_PLAIN)


class JudgeSession(AsyncSingleShotSession):
    """Выбивание числа (арх §9.4): одно число — ответ; иначе переспрос в той же ленте, до `[analyzer].max_reasks`."""

    async def process(self, input, parameters):
        ctx = state.CTX
        reasks = state.SETTINGS.analyzer.max_reasks
        async with room.Call(ctx, ANALYZER) as call:
            text = await call.ask_async(input, parameters['system_prompt'], parameters['model_selector'],
                                        parameters['target_activity_id'])
            asked = 0
            while True:
                found = judge.numbers(text)
                if len(found) == 1:
                    return {'value': found[0][1]}
                if asked >= reasks:
                    break
                asked += 1
                text = await call.reask_async(await judge.reask_text(ctx, found))
            room_id = call.room_id.value
        ctx.kernel_notify_atomic(SEVERITY_WARNING, 'inference_effectors.reasks_exhausted',
                                 f'{ANALYZER}: модель не дала одно число за {reasks} переспросов (комната {room_id})')
        raise room.failure(f'модель не дала одно число за {reasks} переспросов')


def effectors(settings):
    """Свежие паспорта на каждый `init` (паспорт регистрируется один раз); предел времени — из настроек (арх §9)."""
    answer = settings.limits.answer_timeout_sec
    common = dict(universality=UNIVERSAL_BINARY_AND_TEXT, routable=False,
                  execution=EXECUTION_IN_PROCESS_ONLY)
    return (
        Converter(name=CONVERTER, session=ConverterSession, output_types=(TEXT_PLAIN,), max_duration=answer + SPARE_SEC,
                  parameters=(*PARAMETERS, Field('fit_context_window', 'bool', default=False,
                                                 description='проверять запрос с бюджетом ответа на фактической модели')),
                  prose='отдаёт чанки модели с системным промптом и возвращает её ответ текстом', **common),
        Analyzer(name=ANALYZER, session=JudgeSession, output_schema=VALUE_SCHEMA, parameters=PARAMETERS,
                 max_duration=answer * (1 + settings.analyzer.max_reasks) + SPARE_SEC,
                 prose='отдаёт чанки модели с системным промптом и выбивает из её ответа одно число', **common),
    )
