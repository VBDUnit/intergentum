# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тестовые эффекторы стенда сжатия: «LLM» без модели и сломанный обработчик. Регистрирует их тест от имени модуля
`tester` (паспорт — здесь, сеансы — классы уровня модуля).

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
from kernel.entities.chunks import TextChunk
from kernel.multimodal import Field, Processor, SingleShotSession
from kernel.multimodal.effectors import UNIVERSAL_BINARY_AND_TEXT

#: Сколько раз звали «LLM» и с каким числом чанков — по порядку (пачки видны тесту).
CALLS = []


def _texts(input):
    chunks = input if isinstance(input, (list, tuple)) else (input,)
    return [chunk for chunk in chunks if isinstance(chunk, TextChunk)]


class FakeLlm(SingleShotSession):
    """«Выжимка»: короткий текст с числом входных чанков; `system_prompt` не читается."""

    def process(self, input, parameters):
        chunks = _texts(input)
        CALLS.append((len(chunks), parameters.get('model_selector')))
        return TextChunk(f'summary of {len(chunks)} chunk(s)')


class Broken(SingleShotSession):
    def process(self, input, parameters):
        raise ValueError('тестовая поломка обработчика')


class Grow(SingleShotSession):
    """Обработчик, который ничего не уменьшает (текст как был) — для бесполезных итераций."""

    def process(self, input, parameters):
        return TextChunk(''.join(chunk.text for chunk in _texts(input)))


def llm():
    return Processor(name='processor_any_llm', session=FakeLlm, universality=UNIVERSAL_BINARY_AND_TEXT,
                     parameters=(Field('system_prompt', 'str', default=''), Field('model_selector', default=None)),
                     max_duration=30.0)


def broken():
    return Processor(name='processor_test_broken', session=Broken, types=('text/plain',), max_duration=30.0)


def grow():
    return Processor(name='processor_test_grow', session=Grow, types=('text/plain',), max_duration=30.0)
