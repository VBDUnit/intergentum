# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стоковые эффекторы ядра (концепт 043 «Стоковые эффекторы», арх 043 §1.1, §8; ТЗ 1.11г §1 п.30).

Регистрирует сам менеджер при старте, владелец — ядро; все `routable=false` (обработчик ребром маршрута не бывает,
анализаторы маршрутизатору ни к чему) и исполняются в процессе синхронно — это арифметика над текстом и шапкой.
Текстовые обработчики — все варианты: склейка, усечение процентом (склеить вход, удалить часть в начале, середине или
конце, плейсхолдер), обрезка до размера, разрезание. Классы сеансов — уровня модуля (сторона без ядра).
"""
from kernel.entities.chunks import TextChunk
from kernel.lib.tokens import DEFAULT_ESTIMATOR
from kernel.lib.type_hints import TEXT_PLAIN
from kernel.multimodal.effectors import UNIVERSAL_BINARY, UNIVERSAL_BINARY_AND_TEXT, Analyzer, Processor
from kernel.multimodal.schema import Field, Schema
from kernel.multimodal.session import SingleShotSession

MODES = ('start', 'middle', 'end')
#: Предел времени стоковых эффекторов в худшем случае (арх 043 «Предел времени»): линейный проход по тексту или шапке
#: в памяти — десятки мегабайт текста за доли секунды; 19.92 с — запас на машину под нагрузкой, не ожидание.
STOCK_MAX_DURATION = 19.92


def _texts(input):
    chunks = input if isinstance(input, list) else [input]
    for chunk in chunks:
        if not isinstance(chunk, TextChunk):
            raise ValueError(f'текстовый обработчик получил не текстовый чанк: {type(chunk).__name__}')
    return [chunk.text for chunk in chunks]


def _binary(chunk):
    if isinstance(chunk, TextChunk):
        raise ValueError('анализатор бинарных чанков получил текстовый чанк')
    return chunk


def _mode(parameters):
    mode = parameters['mode']
    if mode not in MODES:
        raise ValueError(f'режим — один из {MODES}, получено {mode!r}')
    return mode


def _keep(text, keep, mode, placeholder):
    """Оставить `keep` символов: голову (`end` — режем конец), хвост (`start`), голову и хвост (`middle`)."""
    if mode == 'end':
        return text[:keep] + placeholder
    if mode == 'start':
        return placeholder + (text[len(text) - keep:] if keep else '')
    head = keep // 2
    tail = keep - head
    return text[:head] + placeholder + (text[len(text) - tail:] if tail else '')


class ConstantSession(SingleShotSession):
    def process(self, input, parameters):
        return {'value': parameters['value']}


class HasContentSession(SingleShotSession):
    def process(self, input, parameters):
        return {'value': bool(input.text) if isinstance(input, TextChunk) else input.size > 0}


class MetaValueSession(SingleShotSession):
    def process(self, input, parameters):
        found, value = input.meta.find_visible(parameters['key'])
        return {'value': value if found else None}


class TextLengthSession(SingleShotSession):
    def process(self, input, parameters):
        return {'value': len(input.text)}


class TextTokensSession(SingleShotSession):
    def process(self, input, parameters):
        return {'value': DEFAULT_ESTIMATOR.estimate(input.text)}


class BinarySizeSession(SingleShotSession):
    def process(self, input, parameters):
        return {'value': _binary(input).size}


class BinaryHeadSession(SingleShotSession):
    def process(self, input, parameters):
        chunk = _binary(input)
        count = min(parameters['count'], chunk.size)
        head = chunk.try_read_atomic(0, count)
        if head is None:
            raise ValueError(f'первые {count} байт не в памяти: синхронно читается только шапка чанка')
        return {'value': bytes(head)}


class ConcatSession(SingleShotSession):
    def process(self, input, parameters):
        return TextChunk(parameters['separator'].join(_texts(input)), type_hint=TEXT_PLAIN)


class TruncateSession(SingleShotSession):
    def process(self, input, parameters):
        text = ''.join(_texts(input))
        percent = parameters['percent']
        if not 0 <= percent <= 100:
            raise ValueError(f'процент удаления — 0..100, получено {percent}')
        remove = round(len(text) * percent / 100)
        if not remove:
            return TextChunk(text, type_hint=TEXT_PLAIN)
        return TextChunk(_keep(text, len(text) - remove, _mode(parameters), parameters['placeholder']),
                         type_hint=TEXT_PLAIN)


class TrimSession(SingleShotSession):
    def process(self, input, parameters):
        text = ''.join(_texts(input))
        limit = parameters['max_chars']
        if limit < 1:
            raise ValueError(f'max_chars — целое ≥ 1, получено {limit}')
        if len(text) <= limit:
            return TextChunk(text, type_hint=TEXT_PLAIN)
        placeholder = parameters['placeholder'][:limit]
        return TextChunk(_keep(text, limit - len(placeholder), _mode(parameters), placeholder), type_hint=TEXT_PLAIN)


class SplitSession(SingleShotSession):
    def process(self, input, parameters):
        text = ''.join(_texts(input))
        size = parameters['max_chars']
        if size < 1:
            raise ValueError(f'max_chars — целое ≥ 1, получено {size}')
        return [TextChunk(text[start:start + size], type_hint=TEXT_PLAIN) for start in range(0, len(text), size)] or [
            TextChunk('', type_hint=TEXT_PLAIN)]


def stock_effectors():
    """Паспорта стоковых эффекторов (свежие объекты на каждое ядро)."""
    text = (TEXT_PLAIN,)
    value = Schema((Field('value'),))
    return (
        Analyzer(name='analyzer_any_constant', session=ConstantSession, universality=UNIVERSAL_BINARY_AND_TEXT,
                 parameters=(Field('value', default=None),), output_schema=value, cost=1, lossy=True,
                 max_duration=STOCK_MAX_DURATION),
        Analyzer(name='analyzer_any_has_content', session=HasContentSession, universality=UNIVERSAL_BINARY_AND_TEXT,
                 output_schema=Schema((Field('value', 'bool'),)), cost=1, max_duration=STOCK_MAX_DURATION),
        Analyzer(name='analyzer_any_meta_value', session=MetaValueSession, universality=UNIVERSAL_BINARY_AND_TEXT,
                 parameters=(Field('key', 'str'),), output_schema=value, cost=1, max_duration=STOCK_MAX_DURATION),
        Analyzer(name='analyzer_text_length', session=TextLengthSession, input_types=text,
                 output_schema=Schema((Field('value', 'int'),)), cost=1, max_duration=STOCK_MAX_DURATION),
        Analyzer(name='analyzer_text_tokens', session=TextTokensSession, input_types=text,
                 output_schema=Schema((Field('value', 'int'),)), cost=5, max_duration=STOCK_MAX_DURATION),
        Analyzer(name='analyzer_binary_size', session=BinarySizeSession, universality=UNIVERSAL_BINARY,
                 output_schema=Schema((Field('value', 'int', unit='bytes'),)), cost=1, max_duration=STOCK_MAX_DURATION),
        Analyzer(name='analyzer_binary_head', session=BinaryHeadSession, universality=UNIVERSAL_BINARY,
                 parameters=(Field('count', 'int', default=16),), output_schema=Schema((Field('value', 'bytes'),)),
                 cost=1, max_duration=STOCK_MAX_DURATION),
        Processor(name='processor_text_concat', session=ConcatSession, types=text,
                  parameters=(Field('separator', 'str', default=''),), cost=1, lossy=False,
                  max_duration=STOCK_MAX_DURATION),
        Processor(name='processor_text_truncate', session=TruncateSession, types=text,
                  parameters=(Field('percent', 'int'), Field('mode', 'str', default='middle'),
                              Field('placeholder', 'str', default='')), cost=1, lossy=True,
                              max_duration=STOCK_MAX_DURATION),
        Processor(name='processor_text_trim', session=TrimSession, types=text,
                  parameters=(Field('max_chars', 'int'), Field('mode', 'str', default='middle'),
                              Field('placeholder', 'str', default='')), cost=1, lossy=True,
                              max_duration=STOCK_MAX_DURATION),
        Processor(name='processor_text_split', session=SplitSession, types=text,
                  parameters=(Field('max_chars', 'int'),), cost=1, lossy=False, max_duration=STOCK_MAX_DURATION),
    )
