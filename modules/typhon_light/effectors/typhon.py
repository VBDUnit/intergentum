# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Эффекторы Typhon (арх §9): анализатор «посчитай число» и обработчик «преобразуй содержимое» над любым типом —
кодом (многострочным) и выражением. Каждая операция — дважды: числом для политик сжатия и бюджетов, содержимым для
преобразования. Все немаршрутизируемые, универсальные, в процессе системы (тело зовёт библиотеку, а та — акты: в пуле
воркеров ядра без ядра это невозможно); сеанс асинхронный разовый.

Содержимое — коду в переменной `value`: текстовый чанк — строкой, бинарный — байтами (тело читается асинхронно
окном целиком); набор чанков — списком. Результат обработчика: строка — текстовый чанк, байты — бинарный чанк без
подсказки типа (арх §6: тип неизвестен, выдумывать нельзя), кортеж или список — чанк на элемент по порядку.

Оговорка из арх §9 — в описаниях: Typhon медленный и защищён вегетативно, сотни мегабайт им не обрабатывают."""
from kernel.entities.chunks import TextChunk
from kernel.multimodal import AsyncSingleShotSession, Field, Schema
from kernel.multimodal.effectors import UNIVERSAL_BINARY_AND_TEXT, Analyzer, Processor
from kernel.serialization.structural.detached_chunk import DetachedBinaryChunk
from modules.typhon_light import run

#: Предел работы эффектора в худшем случае, секунды: тот же принцип, что у таймаута тулов модуля (самый медленный
#: честный сценарий с запасом; первый запуск поднимает процесс-песочницу).
MAX_DURATION = 300
#: Стоимость маршрутизатора не нужна (эффекторы немаршрутизируемы), но поле честное: процесс-песочница и
#: интерпретатор с вегетативной защитой — дорогая операция относительно стоковых (у них 1–5).
COST = 1000
NUMBER = Schema((Field('value', 'float'),))
#: Подсказка типа текстового выхода — та же, что у стоковых текстовых эффекторов ядра (либа типов ядра модулю закрыта).
TEXT_PLAIN = 'text/plain'


async def content_of(input):
    """Содержимое входа для скрипта: строка, байты или список их (вход не меняется — чанки неизменяемы)."""
    if isinstance(input, (list, tuple)):
        return [await content_of(item) for item in input]
    if isinstance(input, TextChunk):
        return input.text
    return bytes(await input.read_async(0, input.size))


def chunks_of(value):
    """Результат скрипта → чанки выхода (новые; входной не трогается)."""
    if isinstance(value, (list, tuple)):
        out = []
        for item in value:
            out.extend(chunks_of(item))
        return out
    if isinstance(value, bytes):
        return [DetachedBinaryChunk(value)]
    if isinstance(value, str):
        return [TextChunk(value, type_hint=TEXT_PLAIN)]
    return [TextChunk(repr(value), type_hint=TEXT_PLAIN)]


async def evaluate(source, input):
    result = await run.execute(run.code_job(source, {'value': await content_of(input)}), run.PATH_EFFECTOR)
    return run.value_or_raise(result)


def _single(chunks):
    return chunks[0] if len(chunks) == 1 else chunks


class AnalyzerCodeSession(AsyncSingleShotSession):
    async def process(self, input, parameters):
        return {'value': await evaluate(parameters['code'], input)}


class AnalyzerExpressionSession(AsyncSingleShotSession):
    async def process(self, input, parameters):
        return {'value': await evaluate(parameters['expression'], input)}


class ProcessorCodeSession(AsyncSingleShotSession):
    async def process(self, input, parameters):
        return _single(chunks_of(await evaluate(parameters['code'], input)))


class ProcessorExpressionSession(AsyncSingleShotSession):
    async def process(self, input, parameters):
        return _single(chunks_of(await evaluate(parameters['expression'], input)))


CODE = Field('code', 'str')
EXPRESSION = Field('expression', 'str')
_COMMON = dict(universality=UNIVERSAL_BINARY_AND_TEXT, routable=False, execution='in_process_only', cost=COST,
               max_duration=MAX_DURATION)


def effectors():
    """Свежие паспорта на каждый `init`: паспорт регистрируется один раз и принадлежит своему менеджеру."""
    return (
        Analyzer(name='analyzer_any_typhon_code', session=AnalyzerCodeSession, parameters=(CODE,), output_schema=NUMBER,
                 **_COMMON),
        Analyzer(name='analyzer_any_typhon_expression', session=AnalyzerExpressionSession, parameters=(EXPRESSION,),
                 output_schema=NUMBER, **_COMMON),
        Processor(name='processor_any_typhon_code', session=ProcessorCodeSession, parameters=(CODE,), lossy=True, **_COMMON),
        Processor(name='processor_any_typhon_expression', session=ProcessorExpressionSession, parameters=(EXPRESSION,),
                  lossy=True, **_COMMON),
    )
