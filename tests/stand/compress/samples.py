# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тестовые эффекторы стенда сжатия: «LLM» без модели и сломанный обработчик. Регистрирует их тест от имени модуля
`tester` (паспорт — здесь, сеансы — классы уровня модуля).

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
from kernel.entities.chunks import TextChunk
from kernel.multimodal import Analyzer, AsyncSingleShotSession, Converter, Field, Processor, Schema, SingleShotSession
from kernel.multimodal.effectors import UNIVERSAL_BINARY_AND_TEXT

#: Сколько раз звали «LLM» и с каким числом чанков — по порядку (пачки видны тесту).
CALLS = []
#: Параметры каждого вызова «LLM» (системный промпт после рендера политики — виден тесту).
PARAMETERS = []
#: Тексты входа каждого вызова «LLM» — по порядку (что увидел компактор).
INPUTS = []


def _texts(input):
    chunks = input if isinstance(input, (list, tuple)) else (input,)
    return [chunk for chunk in chunks if isinstance(chunk, TextChunk)]


class FakeLlm(SingleShotSession):
    """«Выжимка»: короткий текст с числом входных чанков; `system_prompt` не читается."""

    def process(self, input, parameters):
        chunks = _texts(input)
        CALLS.append((len(chunks), parameters.get('model_selector')))
        INPUTS.append([chunk.text for chunk in chunks])
        return TextChunk(f'summary of {len(chunks)} chunk(s)')


class Broken(SingleShotSession):
    def process(self, input, parameters):
        raise ValueError('тестовая поломка обработчика')


class GroupKey(SingleShotSession):
    """Ключ группы для второй ступени отбора: первое слово текста."""

    def process(self, input, parameters):
        return {'value': input.text.split(' ', 1)[0]}


class Grow(SingleShotSession):
    """Обработчик, который ничего не уменьшает (текст как был) — для бесполезных итераций."""

    def process(self, input, parameters):
        return TextChunk(''.join(chunk.text for chunk in _texts(input)))


#: Параметры тестовой «LLM» — как у настоящего `converter_any_llm` (арх inference_effectors §9).
LLM_PARAMETERS = (Field('system_prompt', 'str', default=''), Field('model_selector', default=None),
                  Field('target_activity_id', 'str', default=''), Field('fit_context_window', 'bool', default=False))


def llm():
    return Converter(name='converter_any_llm', session=FakeLlm, universality=UNIVERSAL_BINARY_AND_TEXT,
                     output_types=('text/plain',), parameters=LLM_PARAMETERS,
                     max_duration=30.0)


def broken():
    return Processor(name='processor_test_broken', session=Broken, types=('text/plain',), max_duration=30.0)


def group_key():
    return Analyzer(name='analyzer_test_group_key', session=GroupKey, input_types=('text/plain',),
                    output_schema=Schema((Field('value', 'str'),)), max_duration=30.0)


def grow():
    return Processor(name='processor_test_grow', session=Grow, types=('text/plain',), max_duration=30.0)


#: Ворота «медленной LLM»: тест держит сжатие посреди фазы, пока меняет живую ленту (события слоя `sync`).
GATE = {}


class GatedLlm(AsyncSingleShotSession):
    """«LLM», которая ждёт ворот теста: открыты — отвечает выжимкой."""

    async def process(self, input, parameters):
        chunks = _texts(input)
        CALLS.append((len(chunks), None))
        PARAMETERS.append(dict(parameters))
        INPUTS.append([chunk.text for chunk in chunks])
        entered = GATE.get('entered')
        if entered is not None:
            entered.set()
        await GATE['open'].wait(lambda: True)
        return TextChunk(f'summary of {len(chunks)} chunk(s)')


def gated_llm():
    return Converter(name='converter_any_llm', session=GatedLlm, universality=UNIVERSAL_BINARY_AND_TEXT,
                     output_types=('text/plain',), parameters=LLM_PARAMETERS,
                     max_duration=60.0)
