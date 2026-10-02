#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Генератор golden-набора транспорта между процессами (`tests/golden/transport_075/`; ТЗ 1.11б §3 п.5).

Случаи строит `tests/golden/transport_075/builders.py` (сущности без ядра с фиксированными идентификаторами);
генератор пишет `cases.toml`, `text_<имя>.bin` (текстовый протокол) и `native_<имя>.bin` (нативный протокол)
текущей реализацией. Эталоны — данные канона: перегенерация — только вердиктом архитектора.
Запуск: `python tools/golden_075.py [--check]` — `--check` не пишет, а сверяет файлы и возвращает 1 при расхождении.
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from tests.golden.transport_075 import builders  # noqa: E402

OUT_DIR = os.path.join(ROOT, 'tests', 'golden', 'transport_075')
TEXT_CASES = builders.TEXT_CASES
NATIVE_CASES = builders.NATIVE_CASES


def render_table():
    lines = ['# SPDX-License-Identifier: Apache-2.0', '# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)',
             '# Golden-набор транспорта — ДАННЫЕ канона (сгенерировано tools/golden_075.py; правка — вердиктом).',
             '# protocol — text | native; name — имя случая (строитель — builders.build_<protocol>(name));',
             '# байты — в <protocol>_<name>.bin.', '']
    for protocol, cases in (('text', TEXT_CASES), ('native', NATIVE_CASES)):
        for name in cases:
            lines += ['[[case]]', f'protocol = "{protocol}"', f'name = "{name}"', '']
    return '\n'.join(lines)


def main(argv):
    check = '--check' in argv
    expected = {'cases.toml': render_table().encode('utf-8')}
    for name in TEXT_CASES:
        expected[f'text_{name}.bin'] = builders.build_text(name)
    for name in NATIVE_CASES:
        expected[f'native_{name}.bin'] = builders.build_native(name)
    mismatched = []
    for filename, content in expected.items():
        path = os.path.join(OUT_DIR, filename)
        if check:
            try:
                with open(path, 'rb') as f:
                    same = f.read() == content
            except FileNotFoundError:
                same = False
            if not same:
                mismatched.append(filename)
        else:
            with open(path, 'wb') as f:
                f.write(content)
    if check:
        for filename in mismatched:
            print(f'[golden_075] расходится: {filename}')
        print(f'[golden_075] проверено {len(expected)} файлов, расхождений {len(mismatched)}')
        return 1 if mismatched else 0
    print(f'[golden_075] записано {len(expected)} файлов в {os.path.relpath(OUT_DIR, ROOT)}')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
