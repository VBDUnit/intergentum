# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Опора contract-тестов сериализации 078 (ТЗ 1.7а §3; арх 078 «Обязательный тест-набор канона»).

Сериализатор — чистый формат без состояния и без ядра: функции зовутся напрямую. Единственная оснастка —
сборка чужих байтов руками (порча, обрыв, чужая версия) и сравнение значений с учётом NaN.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import datetime
import decimal
import fractions
import math
import struct

from kernel.serialization import format as fmt
from tests.contract.sync._support import SyncContractCase

UTC = datetime.timezone.utc


def same(left, right):
    """Равенство с учётом NaN (NaN ≠ NaN в Python) и типов коллекций (кортеж ≠ список, множество ≠ список)."""
    if type(left) is not type(right):
        if isinstance(left, (set, frozenset)) and isinstance(right, (set, frozenset)):
            return same(sorted(left, key=repr), sorted(right, key=repr))
        return False
    if isinstance(left, float):
        return (math.isnan(left) and math.isnan(right)) or (left == right and math.copysign(1, left) == math.copysign(1, right))
    if isinstance(left, (list, tuple)):
        return len(left) == len(right) and all(same(a, b) for a, b in zip(left, right))
    if isinstance(left, (set, frozenset)):
        return same(sorted(left, key=repr), sorted(right, key=repr))
    if isinstance(left, dict):
        return len(left) == len(right) and all(k in right and same(v, right[k]) for k, v in left.items())
    if isinstance(left, decimal.Decimal):
        return str(left) == str(right)          # NaN ≠ NaN и у Decimal; строка канонична и хранит хвостовые нули
    if isinstance(left, datetime.datetime):
        return left == right and (left.tzinfo is None) == (right.tzinfo is None)
    return left == right


def u16(value):
    return struct.pack('<H', value)


def vint(value):
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def xor_words(body):
    """Свёртка тела: XOR 8-байтовых слов LE, хвост дополнен нулями."""
    acc = 0
    for i in range(0, len(body), 8):
        word = body[i:i + 8]
        acc ^= int.from_bytes(word.ljust(8, b'\x00'), 'little')
    return acc


def raw_block(body, *, version=fmt.VERSION, flags=0, checksum=None, end=fmt.END_MAGIC, start=fmt.START_MAGIC):
    """Собрать блок руками — чтобы подсовывать читателю чужие и битые байты."""
    check = xor_words(body) if checksum is None else checksum
    return start + struct.pack('<I', version) + struct.pack('<H', flags) + vint(len(body)) + body + struct.pack('<Q', check) + end


SAMPLE_VALUES = (
    None, True, False, 0, 1, -1, 255, 256, 65535, 65536, 2 ** 32 - 1, 2 ** 32, 2 ** 63 - 1, 2 ** 64 - 1, -128, -129, -2 ** 63,
    2 ** 64, -2 ** 63 - 1, 10 ** 40, -(10 ** 40), 0.0, -0.0, 1.5, float('inf'), float('-inf'), float('nan'),
    '', 'ascii', 'кириллица и 日本語 и 🎉', b'', b'\x00\xff' + fmt.START_MAGIC, bytes(range(256)),
    decimal.Decimal('0'), decimal.Decimal('-1.10'), decimal.Decimal('1E+30'), decimal.Decimal('NaN'),
    fractions.Fraction(1, 3), fractions.Fraction(-10 ** 30, 7),
    datetime.datetime(2026, 9, 25, 12, 30, 15, 123456, tzinfo=UTC),
    datetime.datetime(2026, 9, 25, 12, 30, 15, 123456, tzinfo=datetime.timezone(datetime.timedelta(hours=3))),
    datetime.datetime(1, 1, 1), datetime.datetime(9999, 12, 31, 23, 59, 59, 999999),
    datetime.timedelta(days=-1, seconds=5, microseconds=7), datetime.timedelta(0),
    [], (), set(), frozenset(), {}, [1, 'a', None], (1, 2), {1, 2, 3}, {'k': 1, 2: 'v', (1, 'x'): [True]},
    {'nested': {'deep': [({'x': (b'y',)},)]}},
)


class SerializationContractCase(SyncContractCase):
    pass
