# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Константы формата 078 (арх 078 §1–§3): магии конверта, версия, флаги, идентификаторы типов, служебный varint,
пределы и режимы несовместимости. Один файл — одна точка правды о байтах; писатель и читатель берут всё отсюда.

Байты — little-endian везде (арх 078 §1). Идентификатор типа — u16. Длины, счётчики и номера интернирования —
служебный varint (§3.0а): семь полезных бит на байт, старший бит «есть продолжение», младшие группы первыми,
не длиннее десяти байт.
"""
import struct

#: Стартовая магия обычного блока — дата архитектора 05.09.1992 как число 19920905 в u32 LE (арх 078 §2; вердикт
#: 1.7а: смысл магии — десятичное число, байтовый литерал в доке — описка).
START_MAGIC = (19920905).to_bytes(4, 'little')
assert START_MAGIC == b'\x09\xf8\x2f\x01'
#: Вырожденный блок «ничего не изменилось» — ЦЕЛИКОМ эти четыре байта (арх 078 §2).
EMPTY_MAGIC = START_MAGIC[:3] + b'\x02'
#: Общие три байта обеих магий: по ним ресинхронизация сканирует поток.
MAGIC_PREFIX = START_MAGIC[:3]
#: Конечная константа (дата байтами «05.09.19-92») + 12 байт константы B, зафиксированной этим заходом
#: (арх 078 §7 TODO): те же байты даты в обратном порядке и число 1992090519920905 как u64 LE.
#: Проверено скриптом по методике магий 075: невалидный UTF-8, ни одного самоперекрытия, стартовой магии внутри нет.
END_MAGIC = b'\x05\x09\x19\x92' + b'\x92\x19\x09\x05' + (1992090519920905).to_bytes(8, 'little')
assert len(END_MAGIC) == 16

#: Версия формата — u32 в конверте; другая версия — отказ, конвертер — отдельная утилита (арх 078 §2).
VERSION = 1
#: Бит 0 флагов: тело сжато zlib; остальные биты — резерв, обязаны быть 0.
FLAG_COMPRESSED = 0x0001
RESERVED_FLAGS = 0xFFFF ^ FLAG_COMPRESSED

# Идентификаторы типов (арх 078 §3.1–3.2). Зона 0x0000–0x00FF — примитивы и коллекции.
T_NONE = 0x0000
T_FALSE = 0x0001
T_TRUE = 0x0002
T_I8 = 0x0003
T_I16 = 0x0004
T_I32 = 0x0005
T_I64 = 0x0006
T_U8 = 0x0007
T_U16 = 0x0008
T_U32 = 0x0009
T_U64 = 0x000A
T_BIG_INT = 0x000D
T_F32 = 0x000E
T_F64 = 0x000F
T_STRING = 0x0010
T_STRING_REF = 0x0011
T_BYTES = 0x0012
T_DATETIME = 0x0013
T_TIMESPAN = 0x0014
T_DECIMAL = 0x0015
T_FRACTION = 0x0016
T_TUPLE = 0x0017
T_SET = 0x0018
T_LIST = 0x0020
T_DICT = 0x0021
#: Запись — помеченный кортеж (`record.py`): [vint метка][vint число полей][поля…]; заход 1.11а.
T_RECORD = 0x0022

#: Фиксированные числовые укладки: id → (формат struct, нижняя граница, верхняя граница). Порядок — каскад
#: подбора минимальной ширины писателем (§3.0а).
UNSIGNED_WIDTHS = ((T_U8, '<B', 0, 0xFF), (T_U16, '<H', 0, 0xFFFF), (T_U32, '<I', 0, 0xFFFF_FFFF),
                   (T_U64, '<Q', 0, 0xFFFF_FFFF_FFFF_FFFF))
SIGNED_WIDTHS = ((T_I8, '<b', -0x80, 0x7F), (T_I16, '<h', -0x8000, 0x7FFF), (T_I32, '<i', -0x8000_0000, 0x7FFF_FFFF),
                 (T_I64, '<q', -0x8000_0000_0000_0000, 0x7FFF_FFFF_FFFF_FFFF))
#: Читатель: любой числовой id → struct-формат (правило взаимозаменяемости числовых укладок, арх 078 §3.1).
INT_FORMATS = {type_id: fmt for type_id, fmt, _, _ in UNSIGNED_WIDTHS + SIGNED_WIDTHS}
FLOAT_FORMATS = {T_F32: '<f', T_F64: '<d'}

#: Предел вложенности коллекций с обеих сторон (арх 078 §3.2 — лимит канона меты 011).
DEFAULT_MAX_DEPTH = 32
#: Предел размера блока в байтах по умолчанию (канон-тест 4: отказ на укладке, не усечение).
DEFAULT_MAX_BLOCK_BYTES = 4 * 1024 * 1024 * 1024
#: Служебный varint не длиннее десяти байт (контракт «≤ 64 бита», арх 078 §3.0а).
MAX_VINT_BYTES = 10
#: Байтовая нагрузка от этого размера не копируется в рабочий буфер писателя, а ложится в блок один раз при сборке.
LARGE_PAYLOAD_BYTES = 64 * 1024

#: Режимы несовместимости (арх 078 §3.6): запись — чужой тип; чтение — незнакомый id.
ON_ERROR = 'error'
ON_WARN_SKIP = 'warn_skip'
INCOMPATIBILITY_MODES = (ON_ERROR, ON_WARN_SKIP)

_U16 = struct.Struct('<H')
_U32 = struct.Struct('<I')
_U64 = struct.Struct('<Q')
pack_u16 = _U16.pack
pack_little = struct.pack
unpack_little = struct.unpack
calcsize = struct.calcsize
pack_u32 = _U32.pack
pack_u64 = _U64.pack
unpack_u16_from = _U16.unpack_from
unpack_u32_from = _U32.unpack_from
unpack_u64_from = _U64.unpack_from


def write_vint(value, out):
    """Дописать служебный varint в `out` (bytearray). Значение — неотрицательное."""
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return


def read_vint(data, offset):
    """Прочитать служебный varint с позиции → (значение, позиция за ним).

    Обрыв данных или больше `MAX_VINT_BYTES` байт → `ValueError` с позицией в тексте; читатель заворачивает его
    в `SerializationError` со смещением.
    """
    value = 0
    shift = 0
    position = offset
    end = len(data)
    while True:
        if position >= end:
            raise ValueError(f'обрыв данных внутри служебного varint на смещении {offset}')
        byte = data[position]
        position += 1
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value, position
        shift += 7
        if position - offset >= MAX_VINT_BYTES:
            raise ValueError(f'служебный varint длиннее {MAX_VINT_BYTES} байт на смещении {offset}')


def fold_checksum(body):
    """Свёртка тела «как едет»: XOR 8-байтовых слов LE, хвост дополнен нулями (арх 078 §2)."""
    view = memoryview(body)
    whole = len(view) - len(view) % 8
    acc = 0
    if whole:
        for (word,) in struct.iter_unpack('<Q', view[:whole]):
            acc ^= word
    if whole != len(view):
        acc ^= int.from_bytes(view[whole:], 'little')
    return acc


def fold_checksum_segments(segments):
    """Та же свёртка над телом, собранным из сегментов, без их склейки: границы сегментов могут не совпадать с
    границами слов — неполное слово переносится через границу (`pending`)."""
    acc = 0
    pending = bytearray()
    for segment in segments:
        view = memoryview(segment)
        if view.format != 'B':
            view = view.cast('B')
        size = len(view)
        start = 0
        if pending:
            take = min(8 - len(pending), size)
            pending += view[:take]
            start = take
            if len(pending) < 8:
                continue
            acc ^= int.from_bytes(pending, 'little')
            pending.clear()
        whole = start + (size - start) - (size - start) % 8
        if whole > start:
            for (word,) in struct.iter_unpack('<Q', view[start:whole]):
                acc ^= word
        if whole < size:
            pending += view[whole:]
    if pending:
        acc ^= int.from_bytes(pending, 'little')
    return acc
