# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Анализаторы изображений (арх §9): распознавание по сигнатуре, показатели по шапке, цена в токенах.

Все — в процессе системы, синхронные по шапке (она всегда в памяти); у показателей есть и асинхронное тело — для
шапок, которые не влезли в первые килобайты (длинный EXIF у jpeg), и для числа кадров gif (проход по файлу).
Распознавание отвечает парой «подсказка, расширения» (арх 043 §7а) или отказом `{'value': None}`."""
import math

from kernel.multimodal import (UNIVERSAL_BINARY, Analyzer, AsyncSingleShotSession, Field, Schema, SingleShotSession,
                               SyncAttemptRefusedError)
from modules.images import formats, measure
from modules.images.effectors.common import HEAD_DURATION

_RECOGNIZED = Schema((Field('value', 'any'), Field('extensions', 'list', default=[])))
_INT = Schema((Field('value', 'int'),))
_BOOL = Schema((Field('value', 'bool'),))
MEASURES = ('width', 'height', 'area', 'frames', 'has_alpha')


def _answer(fmt):
    if fmt is None:
        return {'value': None, 'extensions': []}
    return {'value': fmt.hint, 'extensions': list(fmt.extensions)}


class IsImageSession(SingleShotSession):
    """Любой бинарный чанк: картинка ли это — какого формата."""

    def process(self, input, parameters):
        return _answer(formats.recognize(measure.head_of(input)))


class IsFormatSession(SingleShotSession):
    """Картинка ли формата `format` (параметр задан паспортом конкретного анализатора)."""

    def process(self, input, parameters):
        fmt = formats.recognize(measure.head_of(input))
        return _answer(fmt if fmt is not None and fmt.name == parameters['format'] else None)


class IsImageAsyncSession(AsyncSingleShotSession):
    async def process(self, input, parameters):
        head = bytes(await input.read_async(0, min(input.size, formats.HEAD)))
        return _answer(formats.recognize(head))


class IsFormatAsyncSession(AsyncSingleShotSession):
    async def process(self, input, parameters):
        head = bytes(await input.read_async(0, min(input.size, formats.HEAD)))
        fmt = formats.recognize(head)
        return _answer(fmt if fmt is not None and fmt.name == parameters['format'] else None)


def _value(measures, what):
    if what == 'width':
        return measures.width_px
    if what == 'height':
        return measures.height_px
    if what == 'area':
        return measures.area_px
    if what == 'frames':
        return measures.frame_count
    return measures.has_alpha


class MeasureSession(SingleShotSession):
    def process(self, input, parameters):
        what = parameters['measure']
        if what == 'frames' and input.type_hint not in formats.PIPELINE_HINTS:
            raise SyncAttemptRefusedError('frame count needs a pass over the whole file')
        return {'value': _value(measure.of_chunk(input), what)}


class MeasureAsyncSession(AsyncSingleShotSession):
    async def process(self, input, parameters):
        what = parameters['measure']
        return {'value': _value(await measure.of_chunk_async(input, full=what == 'frames'), what)}


def tokens(measures, parameters):
    """Грубая цена картинки в контексте (навык content-modules §6): площадь после доводки к пределам модели по
    умолчанию (`[limits_image]`) / пикселей на токен; svg идёт текстом — символы / символов на токен; emf и wmf —
    плашкой."""
    if measures.format == 'svg':
        return None
    if measures.format in ('emf', 'wmf'):
        return parameters['stub_tokens']
    width, height = measures.width_px, measures.height_px
    side = max(width, height)
    if side > parameters['max_side'] > 0:
        width, height = width * parameters['max_side'] / side, height * parameters['max_side'] / side
    area = width * height
    if area > parameters['max_pixels'] > 0:
        area = parameters['max_pixels']
    return max(1, math.ceil(area / parameters['pixels_per_token']))


class TokensSession(SingleShotSession):
    def process(self, input, parameters):
        if input.type_hint == 'image/svg+xml':
            return {'value': max(1, math.ceil(input.size / parameters['chars_per_token']))}
        try:
            measures = measure.of_chunk(input)
        except SyncAttemptRefusedError:
            # Шапка не влезла: оценка сверху — картинка в пределах модели по умолчанию.
            return {'value': max(1, math.ceil(parameters['max_pixels'] / parameters['pixels_per_token']))}
        return {'value': tokens(measures, parameters)}


def effectors(settings, normalize):
    """Паспорта анализаторов (в порядке канона: распознавание → показатели → токены). `normalize` — нормализация
    подсказки типа ядром (`kernel_normalize_type_hint_atomic`): имя анализатора токенов строится только ей."""
    tokens_settings, limits = settings.tokens, settings.limits_image
    made = [Analyzer(name='analyzer_image_is_content', session=IsImageSession, async_session=IsImageAsyncSession,
                     universality=UNIVERSAL_BINARY,
                     output_schema=_RECOGNIZED, cost=1, max_duration=HEAD_DURATION)]
    for fmt in formats.ENCODED:
        made.append(Analyzer(name=f'analyzer_image_{fmt.name}_is_content', session=IsFormatSession,
                             async_session=IsFormatAsyncSession,
                             universality=UNIVERSAL_BINARY, parameters=(Field('format', 'str', default=fmt.name),),
                             output_schema=_RECOGNIZED, cost=1, max_duration=HEAD_DURATION))
    for what in MEASURES:
        made.append(Analyzer(name=f'analyzer_image_{what}', session=MeasureSession, async_session=MeasureAsyncSession,
                             input_types=formats.ALL_HINTS, parameters=(Field('measure', 'str', default=what),),
                             output_schema=_BOOL if what == 'has_alpha' else _INT, cost=1,
                             max_duration=HEAD_DURATION))
    token_parameters = (Field('pixels_per_token', 'int', default=tokens_settings.pixels_per_token),
                        Field('chars_per_token', 'int', default=tokens_settings.chars_per_token),
                        Field('stub_tokens', 'int', default=tokens_settings.stub_tokens),
                        Field('max_side', 'int', default=limits.max_side),
                        Field('max_pixels', 'int', default=limits.max_pixels))
    for hint in formats.ALL_HINTS:
        made.append(Analyzer(name=f'get_{normalize(hint)}_tokens', session=TokensSession, input_types=(hint,),
                             parameters=token_parameters, output_schema=_INT, cost=1, max_duration=HEAD_DURATION))
    return made
