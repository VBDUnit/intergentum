# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ошибки сериализации 078 — диагностируемые, с позицией (арх 078 §4: `SerializationError(offset, детали)`).

Позиция при чтении — смещение в переданных байтах (для сжатого тела — внутри расжатого тела, о чём говорит
текст); при записи — длина уже уложенного тела в момент отказа. Ни одна ошибка формата не глотается.
"""


class SerializationError(Exception):
    """Корень ошибок формата 078: незнакомость или несходимость байт со значениями."""

    def __init__(self, offset, detail):
        self.offset = offset
        self.detail = detail
        where = '' if offset is None else f' (смещение {offset})'
        super().__init__(f'{detail}{where}')


class IncompatibleValueError(SerializationError, TypeError):
    """Значение вне замкнутого набора типов §3.2 (чужой тип, кольцо, строка вне UTF-8) — отказ на записи с путём."""


class FormatVersionError(SerializationError):
    """Версия формата в конверте отличается от ожидаемой: отказ, конвертер — отдельная утилита."""


class BlockIntegrityError(SerializationError):
    """Свёртка, конечная магия или сжатие не сошлись: блок битый."""


class DepthLimitError(SerializationError):
    """Вложенность коллекций глубже предела — при записи и при чтении (чужой блоб — потенциальная бомба)."""


class BlockSizeError(SerializationError):
    """Блок больше предела: отказ на укладке (не усечение) и отказ читателя читать обещанный размер."""


class UnknownTypeError(SerializationError):
    """Незнакомый идентификатор типа в теле блока."""

    def __init__(self, offset, type_id):
        self.type_id = type_id
        super().__init__(offset, f'незнакомый идентификатор типа 0x{type_id:04x}')
