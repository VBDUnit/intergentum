# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сериализация 078 — единственный формат ядра для снимков, глобальных, начинки рамок и состояния модулей.

Чистый формат без состояния и без ввода-вывода: функции синхронные, класс `_non_atomic`. Константы — `format`,
ошибки — `errors`; писатель и читатель — `writer`/`reader`; запись (помеченный кортеж) — `record`. Это БАЗОВЫЙ слой:
элементарные значения и структуры ↔ байты. Структуры системы (мета, чанки, сообщения) — СТРУКТУРНЫЙ слой
`kernel/serialization/structural/` (заход 1.11а): он раскладывает их в записи базового слоя и собирает обратно.
"""
from kernel.serialization import format
from kernel.serialization.errors import (BlockIntegrityError, BlockSizeError, DepthLimitError, FormatVersionError,
                                         IncompatibleValueError, SerializationError, UnknownTypeError)
from kernel.serialization.record import Record
from kernel.serialization.reader import (SkippedRange, StreamReport, kernel_deserialize_first_non_atomic,
                                         kernel_deserialize_non_atomic,
                                         kernel_deserialize_stream_non_atomic, kernel_deserialize_value_non_atomic)
from kernel.serialization.writer import kernel_serialize_non_atomic, kernel_serialize_value_non_atomic

__all__ = ['format', 'SerializationError', 'IncompatibleValueError', 'FormatVersionError', 'BlockIntegrityError',
           'DepthLimitError', 'BlockSizeError', 'UnknownTypeError', 'Record', 'SkippedRange', 'StreamReport',
           'kernel_serialize_non_atomic', 'kernel_serialize_value_non_atomic', 'kernel_deserialize_non_atomic',
           'kernel_deserialize_value_non_atomic', 'kernel_deserialize_stream_non_atomic',
           'kernel_deserialize_first_non_atomic']
