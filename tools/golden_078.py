#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Генератор golden-набора сериализации 078 (`tests/golden/serialization_078/`).

Таблица случаев — ЗДЕСЬ, данными: имя, выражение значений блока (кортеж значений верхнего уровня; имена — только
конструкторы замкнутого набора), флаг сжатия. Генератор пишет `cases.toml` и `case_<имя>.bin` эталонной
реализацией ядра. Эталоны — данные канона: после заморозки перегенерация — только вердиктом архитектора
(README слоя golden, `general-coding` §13.4). Запуск: `python tools/golden_078.py [--check]` — `--check` не пишет,
а сверяет файлы с текущей реализацией и возвращает 1 при расхождении.
"""
import datetime
import decimal
import fractions
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from kernel.serialization import kernel_serialize_non_atomic  # noqa: E402

OUT_DIR = os.path.join(ROOT, 'tests', 'golden', 'serialization_078')
UTC = datetime.timezone.utc
NAMESPACE = {'Decimal': decimal.Decimal, 'Fraction': fractions.Fraction, 'datetime': datetime.datetime,
             'timedelta': datetime.timedelta, 'timezone': datetime.timezone, 'UTC': UTC, 'inf': float('inf'),
             'nan': float('nan'), 'frozenset': frozenset, 'set': set}

#: (имя, выражение значений блока, сжатие). Выражение — кортеж значений верхнего уровня.
CASES = (
    ('empty_block', '()', False),
    ('none', '(None,)', False),
    ('bools', '(True, False)', False),
    ('u8_bounds', '(0, 255)', False),
    ('u16_bounds', '(256, 65535)', False),
    ('u32_bounds', '(65536, 4294967295)', False),
    ('u64_bounds', '(4294967296, 18446744073709551615)', False),
    ('i8_bounds', '(-1, -128)', False),
    ('i16_bounds', '(-129, -32768)', False),
    ('i32_bounds', '(-32769, -2147483648)', False),
    ('i64_bounds', '(-2147483649, -9223372036854775808)', False),
    ('big_int', '(18446744073709551616, -9223372036854775809, 3 ** 200, -(10 ** 40))', False),
    ('floats', '(0.0, -0.0, 1.5, -2.25, 1e300, 5e-324)', False),
    ('float_specials', '(inf, -inf, nan)', False),
    ('strings', '("", "ascii", "кириллица", "日本語", "🎉 emoji")', False),
    ('string_interning', '("abc", "abc", "xyz", "abc", "xyz", "")', False),
    ('bytes_any_content', '(b"", b"AB", bytes(range(256)), b"\\x09\\xf8\\x2f\\x01\\x05\\x09\\x19\\x92")', False),
    ('text_vs_bytes', '("AB", b"AB")', False),
    ('empties_do_not_shift', '(["", b"", [], "после"],)', False),
    ('decimal', '(Decimal("0"), Decimal("-1.10"), Decimal("1E+30"), Decimal("123456789012345678901234567890.000000000001"), Decimal("NaN"))', False),
    ('fraction', '(Fraction(1, 3), Fraction(-10 ** 30, 7), Fraction(0, 1), Fraction(5, 1))', False),
    ('datetime_aware_utc', '(datetime(2026, 9, 25, 12, 30, 15, 123456, tzinfo=UTC),)', False),
    ('datetime_aware_offset', '(datetime(2026, 9, 25, 15, 30, 15, 123456, tzinfo=timezone(timedelta(hours=3))),)', False),
    ('datetime_naive_bounds', '(datetime(1, 1, 1), datetime(9999, 12, 31, 23, 59, 59, 999999), datetime(1970, 1, 1))', False),
    ('timespan', '(timedelta(0), timedelta(microseconds=-1), timedelta(days=-1, seconds=5, microseconds=7), timedelta(days=365))', False),
    ('list', '([1, "a", None, [2.5, b"b"]],)', False),
    ('tuple', '((1, (2, 3), ()),)', False),
    ('set', '({1, 2, 3}, set(), frozenset({"x"}))', False),
    ('dict_rich_keys', '({"k": 1, 2: "v", True: None, (1, "x"): [True], frozenset({7}): {}},)', False),
    ('nested_mixed', '({"nested": {"deep": [({"x": (b"y",)},)]}},)', False),
    ('dict_key_interning', '([{"name": 1, "kind": 2}, {"name": 3, "kind": 4}, "name"],)', False),
    ('many_values', '(1, "два", [3], (4,), {5}, {6: 7}, b"8", None, True, 9.0)', False),
    ('depth_32', '(' + '[' * 32 + '0' + ']' * 32 + ',)', False),
    ('compressed_repeats', '(["повтор " * 200, b"\\x00" * 1000],)', True),
    ('compressed_small', '(1,)', True),
)


def evaluate(expr):
    return eval(expr, {'__builtins__': {'bytes': bytes, 'range': range}}, NAMESPACE)


def toml_string(text):
    return '"' + text.replace('\\', '\\\\').replace('"', '\\"') + '"'


def render_table():
    lines = ['# SPDX-License-Identifier: Apache-2.0', '# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)',
             '# Golden-набор сериализации 078 — ДАННЫЕ канона (сгенерировано tools/golden_078.py; правка — вердиктом).',
             '# values — выражение кортежа значений верхнего уровня блока; байты — в case_<name>.bin.', '']
    for name, expr, compress in CASES:
        lines += ['[[case]]', f'name = {toml_string(name)}', f'values = {toml_string(expr)}']
        if compress:
            lines.append('compress = true')
        lines.append('')
    return '\n'.join(lines)


def main(argv):
    check = '--check' in argv
    names = [name for name, _, _ in CASES]
    assert len(names) == len(set(names)), 'имена случаев уникальны'
    expected = {'cases.toml': render_table().encode('utf-8')}
    for name, expr, compress in CASES:
        expected[f'case_{name}.bin'] = kernel_serialize_non_atomic(evaluate(expr), compress=compress)
    mismatched = []
    for filename, content in expected.items():
        path = os.path.join(OUT_DIR, filename)
        if check:
            with open(path, 'rb') as f:
                if f.read() != content:
                    mismatched.append(filename)
        else:
            with open(path, 'wb') as f:
                f.write(content)
    if check:
        for filename in mismatched:
            print(f'[golden_078] расходится: {filename}')
        print(f'[golden_078] проверено {len(expected)} файлов, расхождений {len(mismatched)}')
        return 1 if mismatched else 0
    print(f'[golden_078] записано {len(expected)} файлов в {os.path.relpath(OUT_DIR, ROOT)}')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
