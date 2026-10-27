# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Векторы базового слоя 078 писателем ядра для тестов фронтенда: все типы, сжатие, битые блоки (v_* — хорошие,
x_* — каждый со своим отказом). argv: корень репозитория, каталог вывода. Оснастка разработки.

Из корня репозитория:
    python3 -I tools/frontend_ref078/gen_vectors.py . tests/frontend/vectors
затем эталоны — dump.py (см. его шапку)."""
import sys, os, datetime, decimal, fractions
root, out_dir = sys.argv[1], sys.argv[2]
sys.path.insert(0, root)
from kernel.serialization.writer import kernel_serialize_non_atomic
from kernel.serialization.record import Record
from kernel.serialization import format as fmt

UTC = datetime.timezone.utc
everything = (
    None, True, False,
    0, 1, 127, 128, 255, 256, 65535, 65536, 2**32 - 1, 2**32, 2**53, 2**53 + 1, 2**64 - 1,
    -1, -128, -129, -32768, -32769, -2**31, -2**31 - 1, -2**53 - 1, -2**63,
    2**64, -2**64, 2**200, -(2**200),
    0.0, -0.0, 1.5, -2.25, 1e300, 3.141592653589793,
    '', 'ascii', 'кириллица', '🙂 эмодзи', 'ascii',  # повтор — ссылка на строку
    b'', bytes(range(256)),
    datetime.datetime(2026, 10, 10, 12, 0, 0, 123456, tzinfo=UTC), datetime.datetime(1999, 12, 31, 23, 59, 59),
    datetime.datetime(1, 1, 1, tzinfo=UTC), datetime.datetime(9999, 12, 31, 23, 59, 59, 999999, tzinfo=UTC),
    datetime.timedelta(seconds=-5, microseconds=7), datetime.timedelta(days=3),
    decimal.Decimal('3.14159265358979323846'), decimal.Decimal('-0.000'),
    fractions.Fraction(-7, 3), fractions.Fraction(2**70, 3),
    (), (1, 'a', (2, ())), [], [1, [2, [3]]],
    {1, 'x', (1, 2)}, set(),
    {}, {'k': 'v', 1: [1, 2], (1, 2): {3}, frozenset({1}): None},
    Record(0, ()), Record(0x0102, (1, 'id', Record(0x0030, (1, ()))))
)
deep_ok = ()
for _ in range(31):
    deep_ok = (deep_ok,)

cases = {
    'v_all_types': kernel_serialize_non_atomic(everything),
    'v_all_types_z': kernel_serialize_non_atomic(everything, compress=True),
    'v_big_bytes': kernel_serialize_non_atomic((bytes(200_000), 'tail')),
    'v_deep_ok': kernel_serialize_non_atomic((deep_ok,)),
    'v_empty': kernel_serialize_non_atomic(()),
}
good = kernel_serialize_non_atomic(('abc', 1, (2, 3)))
bad = bytearray(good); bad[20] ^= 0xFF; cases['x_checksum'] = bytes(bad)
bad = bytearray(good); bad[-1] ^= 0xFF; cases['x_end_magic'] = bytes(bad)
cases['x_truncated'] = good[:-3]
bad = bytearray(good); bad[4] = 2; cases['x_version'] = bytes(bad)
bad = bytearray(good); bad[8] = 0x02; cases['x_reserved_flag'] = bytes(bad)
# Незнакомый id типа: тело пересобираем вручную, чтобы свёртка сошлась.
def block(body, flags=0):
    head = bytearray(fmt.START_MAGIC + fmt.pack_u32(fmt.VERSION) + fmt.pack_u16(flags))
    fmt.write_vint(len(body), head)
    return bytes(head) + body + fmt.pack_u64(fmt.fold_checksum(body)) + fmt.END_MAGIC
cases['x_unknown_type'] = block(fmt.pack_u16(0x0019))
cases['x_bad_string_ref'] = block(fmt.pack_u16(fmt.T_STRING_REF) + b'\x00')
cases['x_bad_utf8'] = block(fmt.pack_u16(fmt.T_STRING) + b'\x02\xc3\x28')
cases['x_body_overrun'] = block(fmt.pack_u16(fmt.T_BYTES) + b'\x05ab')
deep_bad = ()
for _ in range(32):
    deep_bad = (deep_bad,)
body = bytearray()
for _ in range(33):
    body += fmt.pack_u16(fmt.T_TUPLE) + b'\x01'
body += fmt.pack_u16(fmt.T_NONE)
cases['x_too_deep'] = block(bytes(body))
cases['x_list_key'] = block(fmt.pack_u16(fmt.T_DICT) + b'\x01' + fmt.pack_u16(fmt.T_LIST) + b'\x00' + fmt.pack_u16(fmt.T_NONE))
cases['x_long_vint'] = block(fmt.pack_u16(fmt.T_BYTES) + b'\xff' * 11)
for name, data in cases.items():
    with open(os.path.join(out_dir, name + '.bin'), 'wb') as f:
        f.write(data)
print(len(cases), 'векторов')
