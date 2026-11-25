# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Анализаторы распознавания и цены (арх §6, §6.4, §9): в процессе системы, синхронные по шапке.

- `analyzer_model_is_content` — распознавание типа по байтам для двери ядра (`analyzer_*_is_content`, арх 043 §7а):
  ответ «подсказка, расширения» или отказ `{'value': None}`; любой бинарный чанк. Синхронно решает по шапке; там, где
  шапки мало (glTF JSON, текстовый `.m3d`, 3MF), — честный отказ синхронной попытки, асинхронное тело дочитывает.
  Отвечает и за EXR / HDR (их кодеки — у этого модуля до переезда в картинки).
- `analyzer_model_version_key` — ключ группы версий одной сцены для сжатия: видимое имя без приписки ядра ` (N)`.
- `get_<подсказка>_tokens` — грубая цена в контексте (навык content-modules §6): у сцены — плашка файла плюс «первый
  взгляд» фиксированного размера (картинка видов или ASCII-виды — большее: анализатор не знает, какую модель кормят;
  не растёт с треугольниками); у EXR / HDR — площадь по шапке, не больше предела, на пиксели токена."""
import math

from kernel.multimodal import (UNIVERSAL_BINARY, Analyzer, AsyncSingleShotSession, Field, Schema, SingleShotSession,
                               SyncAttemptRefusedError)
from modules.graphics3d import formats, measure
from modules.graphics3d.effectors.common import HEAD_DURATION
from modules.graphics3d.effectors.views import picture_size

#: Ключ версии сцены — строка.
TEXT = Schema((Field('value', 'str'),))
RECOGNIZED = Schema((Field('value', 'any'), Field('extensions', 'list', default=[])))
INT = Schema((Field('value', 'int'),))
#: Подписи ракурса у ASCII-вида — строк сверх рисунка.
ASCII_CAPTION_LINES = 2


def answer(fmt):
    """Ответ распознавания: подсказка и расширения формата либо отказ."""
    if fmt is None or fmt is formats.UNDECIDED:
        return {'value': None, 'extensions': []}
    return {'value': fmt.hint, 'extensions': list(fmt.extensions)}


class IsContentSession(SingleShotSession):
    def process(self, input, parameters):
        found = measure.recognize(input)
        if found is formats.UNDECIDED:
            raise SyncAttemptRefusedError(f'{input.diagnostic_name}: the header is not enough, read further')
        return answer(found)


class IsContentAsyncSession(AsyncSingleShotSession):
    async def process(self, input, parameters):
        return answer(await measure.recognize_async(input))


def version_key(visible_name):
    """Ключ группы версий одной сцены (вторая ступень отбора сжатия, `except_latest_by`; решение владельца 05.11):
    видимое имя без приписки ядра ` (N)` перед расширением — «scene (3).m3d» → «scene.m3d» (канон 005: коллизия имён
    в ленте — приписка ` (2)`, ` (3)`… к хвосту). Номер не считается: «последний» в группе — по положению в наборе."""
    stem, dot, extension = visible_name.rpartition('.')
    if not dot:
        stem, extension = visible_name, ''
    head, mark, tail = stem.rpartition(' (')
    if mark and tail.endswith(')') and tail[:-1].isdigit() and head:
        stem = head
    return f'{stem}.{extension}' if dot else stem


class VersionKeySession(SingleShotSession):
    def process(self, input, parameters):
        return {'value': version_key(input.visible_name)}


def scene_tokens(parameters):
    """Цена сцены: плашка + большее из фактического холста видов (с подписями и пустой ячейкой) и ASCII-видов (ракурсы × столбцы ×
    строки с подписями)."""
    side = parameters['views_size']
    width, height = picture_size(side)
    picture = math.ceil(width * height / parameters['pixels_per_token'])
    chars = parameters['ascii_views'] * (parameters['ascii_cols'] + 1) * (parameters['ascii_rows'] + ASCII_CAPTION_LINES)
    text = math.ceil(chars / parameters['chars_per_token'])
    return parameters['stub_tokens'] + max(picture, text)


def picture_tokens(size, parameters):
    """Цена картинки EXR / HDR: площадь (по шапке; не видно — предел) не больше предела, на пиксели токена."""
    area = parameters['max_pixels'] if size is None else min(size[0] * size[1], parameters['max_pixels'])
    return max(1, math.ceil(area / parameters['pixels_per_token']))


class SceneTokensSession(SingleShotSession):
    def process(self, input, parameters):
        return {'value': parameters['stub_tokens'] if parameters['stub_only'] else scene_tokens(parameters)}


class PictureTokensSession(SingleShotSession):
    def process(self, input, parameters):
        return {'value': picture_tokens(measure.picture_size(input), parameters)}


def effectors(settings, normalize):
    """Паспорта анализаторов (порядок канона: распознавание → токены). `normalize` — нормализация подсказки типа
    ядром (`kernel_normalize_type_hint_atomic`): имя анализатора токенов строится только ей."""
    tokens, views, ascii_views = settings.tokens, settings.views, settings.ascii_views
    made = [Analyzer(name='analyzer_model_is_content', session=IsContentSession, async_session=IsContentAsyncSession,
                     universality=UNIVERSAL_BINARY, output_schema=RECOGNIZED, cost=1, max_duration=HEAD_DURATION)]
    made.append(Analyzer(name='analyzer_model_version_key', session=VersionKeySession, input_types=formats.MODEL_HINTS,
                         output_schema=TEXT, cost=1, max_duration=HEAD_DURATION))
    scene_parameters = (Field('pixels_per_token', 'int', default=tokens.pixels_per_token),
                        Field('chars_per_token', 'int', default=tokens.chars_per_token),
                        Field('stub_tokens', 'int', default=tokens.stub_tokens),
                        Field('views_size', 'int', default=views.size),
                        Field('ascii_views', 'int', default=len(ascii_views.views)),
                        Field('ascii_cols', 'int', default=ascii_views.cols),
                        Field('ascii_rows', 'int', default=ascii_views.rows))
    for fmt in formats.MODELS:
        made.append(Analyzer(name=f'get_{normalize(fmt.hint)}_tokens', session=SceneTokensSession,
                             input_types=(fmt.hint,), parameters=scene_parameters +
                             (Field('stub_only', 'bool', default=fmt.exchange_only),),
                             output_schema=INT, cost=1, max_duration=HEAD_DURATION))
    picture_parameters = (Field('pixels_per_token', 'int', default=tokens.pixels_per_token),
                          Field('max_pixels', 'int', default=tokens.max_pixels))
    for fmt in formats.PICTURES:
        made.append(Analyzer(name=f'get_{normalize(fmt.hint)}_tokens', session=PictureTokensSession,
                             input_types=(fmt.hint,), parameters=picture_parameters, output_schema=INT, cost=1,
                             max_duration=HEAD_DURATION))
    return made
