# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Эффекторы регулярных выражений над текстом (арх §9): число совпадений, замена, разбиение, фильтр строк.

Вход — текстовый чанк (`text/plain`, как у стоковых текстовых эффекторов ядра) или набор: каждый чанк обрабатывается
отдельно, выход — чанк на вход (у разбиения — части всех входов по порядку). Одна операция — прямой вызов `tre`;
фильтр строк — статичный код тулов (`tools.regex.FILTER_LINES_CODE`), одно определение на модуль."""
from kernel.entities.chunks import TextChunk
from kernel.multimodal import AsyncSingleShotSession, Field, Schema
from kernel.multimodal.effectors import Analyzer, Processor
from modules.typhon_light import flags, run
from modules.typhon_light.effectors.typhon import COST, MAX_DURATION, TEXT_PLAIN
from modules.typhon_light.tools.regex import FILTER_LINES_CODE, LINE_SEPARATOR

TEXT = (TEXT_PLAIN,)


def _texts(input):
    return [chunk.text for chunk in input] if isinstance(input, (list, tuple)) else [input.text]


async def _tre(operation, *args):
    return run.value_or_raise(await run.execute(run.regex_job(operation, *args), run.PATH_EFFECTOR))


def _out(texts):
    chunks = [TextChunk(text, type_hint=TEXT_PLAIN) for text in texts]
    return chunks[0] if len(chunks) == 1 else chunks


class CountSession(AsyncSingleShotSession):
    async def process(self, input, parameters):
        mask = flags.parse(parameters['flags'] or None)
        total = 0
        for text in _texts(input):
            total += len(await _tre('findall', parameters['pattern'], text, mask))
        return {'value': total}


class SubSession(AsyncSingleShotSession):
    async def process(self, input, parameters):
        mask = flags.parse(parameters['flags'] or None)
        return _out([await _tre('sub', parameters['pattern'], parameters['replacement'], text, parameters['count'], mask)
                     for text in _texts(input)])


class SplitSession(AsyncSingleShotSession):
    async def process(self, input, parameters):
        mask = flags.parse(parameters['flags'] or None)
        parts = []
        for text in _texts(input):
            parts.extend(part for part in await _tre('split', parameters['pattern'], text, parameters['maxsplit'], mask)
                         if part is not None)
        return _out(parts)


class FilterLinesSession(AsyncSingleShotSession):
    async def process(self, input, parameters):
        mask = flags.parse(parameters['flags'] or None)
        out = []
        for text in _texts(input):
            inputs = {'lines': text.split(LINE_SEPARATOR), 'pattern': parameters['pattern'], 'flags': mask,
                      'invert': parameters['invert']}
            kept = run.value_or_raise(await run.execute(run.code_job(FILTER_LINES_CODE, inputs), run.PATH_EFFECTOR))
            out.append(LINE_SEPARATOR.join(kept))
        return _out(out)


PATTERN = Field('pattern', 'str')
FLAGS = Field('flags', 'str', default='')
_COMMON = dict(routable=False, execution='in_process_only', cost=COST, max_duration=MAX_DURATION)


def effectors():
    """Свежие паспорта на каждый `init`: паспорт регистрируется один раз и принадлежит своему менеджеру."""
    return (
        Analyzer(name='analyzer_text_regex_count', session=CountSession, input_types=TEXT, parameters=(PATTERN, FLAGS),
                 output_schema=Schema((Field('value', 'int'),)), **_COMMON),
        Processor(name='processor_text_regex_sub', session=SubSession, types=TEXT,
                  parameters=(PATTERN, Field('replacement', 'str'), Field('count', 'int', default=0), FLAGS), lossy=True,
                  **_COMMON),
        Processor(name='processor_text_regex_split', session=SplitSession, types=TEXT,
                  parameters=(PATTERN, Field('maxsplit', 'int', default=0), FLAGS), lossy=True, **_COMMON),
        Processor(name='processor_text_regex_filter_lines', session=FilterLinesSession, types=TEXT,
                  parameters=(PATTERN, Field('invert', 'bool', default=False), FLAGS), lossy=True, **_COMMON),
    )
