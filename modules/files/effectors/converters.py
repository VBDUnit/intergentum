# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Конвертеры модуля работы с файлами (арх §9): бинарный чанк → текст (кодировка распознаётся) и текст → бинарный
чанк в кодировке. Первые эффекторы модуля — мост между «файлом как байтами» и «файлом как текстом» для маршрутизатора
и модулей, которым нужен текст вложения.

Распознавание кодировки — утилита ядра `kernel_detect_text_encoding_non_atomic` (через `textio`), поэтому оба
исполняются в процессе системы (`in_process_only`): в воркере пула ядра нет, а работа лёгкая — отдельный процесс
обязателен только кодировщикам и декодировщикам (решение владельца 23.10).

`converter_binary_to_text` принимает любой бинарный (универсальный вход), поэтому в маршрутах не участвует
(`routable=False`, гейт 043; решение владельца 23.10 — правка арх §9)."""
from kernel.entities.chunks import TextChunk
from kernel.multimodal import AsyncSingleShotSession, Field
from kernel.multimodal.effectors import UNIVERSAL_BINARY, Converter
from modules.files import state, textio

TEXT_PLAIN = 'text/plain'
OCTETS = 'application/octet-stream'
#: Цена по арх §9: дёшев и детерминирован.
COST = 10
MAX_DURATION = 300
ENCODING = Field('encoding', 'str', default='')


class DetectionError(ValueError):
    """Кодировка бинарного чанка не распознаётся — ошибка эффектора (арх §9: честно валит маршрут)."""


class BinaryToTextSession(AsyncSingleShotSession):
    async def process(self, input, parameters):
        data = bytes(await input.read_all_async())
        encoding = parameters['encoding'] or None
        if encoding is None and textio.looks_binary(data[:state.SETTINGS.binary.probe_size]):
            raise DetectionError('the binary chunk is not text: its encoding is not recognized')
        try:
            decoded = textio.decode(data, encoding)
        except textio.EncodingError:
            raise DetectionError(f'there is no encoding {encoding!r}') from None
        return TextChunk(decoded.text, type_hint=TEXT_PLAIN)


class TextToBinarySession(AsyncSingleShotSession):
    async def process(self, input, parameters):
        encoding = parameters['encoding'] or None
        try:
            data = textio.encode_new(input.text, encoding)
        except textio.EncodingError:
            raise ValueError(f'there is no encoding {encoding!r}') from None
        except UnicodeEncodeError as error:
            raise ValueError(f'the text has a character outside {error.encoding}: {error.object[error.start]!r}') \
                from None
        return state.CTX.kernel_create_binary_chunk_from_bytes_atomic(data, type_hint=OCTETS, extension='txt')


def effectors():
    """Свежие паспорта на каждый `init`: паспорт регистрируется один раз и принадлежит своему менеджеру."""
    return (
        Converter(name='converter_binary_to_text', session=BinaryToTextSession, output_types=(TEXT_PLAIN,),
                  parameters=(ENCODING,), universality=UNIVERSAL_BINARY, routable=False, lossy=False, cost=COST,
                  execution='in_process_only', max_duration=MAX_DURATION),
        Converter(name='converter_text_to_binary', session=TextToBinarySession, pairs={TEXT_PLAIN: OCTETS},
                  parameters=(ENCODING,), routable=True, lossy=False, cost=COST, execution='in_process_only',
                  max_duration=MAX_DURATION),
    )
