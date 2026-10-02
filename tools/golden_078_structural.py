#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Генератор golden-набора структурного слоя (`tests/golden/serialization_078/structural/`).

Случаи строятся `builders.py` того же каталога (сущности без ядра с фиксированными идентификаторами); генератор
пишет `cases.toml` и `case_<имя>.bin` текущей реализацией. Эталоны — данные канона: перегенерация — только
вердиктом архитектора. Запуск: `python tools/golden_078_structural.py [--check]` — `--check` не пишет, а сверяет
файлы с реализацией и возвращает 1 при расхождении.
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from kernel.serialization import kernel_serialize_non_atomic  # noqa: E402
from tests.golden.serialization_078.structural import builders  # noqa: E402

OUT_DIR = os.path.join(ROOT, 'tests', 'golden', 'serialization_078', 'structural')


def render_table():
    lines = ['# SPDX-License-Identifier: Apache-2.0', '# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)',
             '# Golden-набор структурного слоя — ДАННЫЕ канона (сгенерировано tools/golden_078_structural.py; правка — вердиктом).',
             '# name — имя случая; строитель — builders.build(name); байты — в case_<name>.bin.', '']
    for name in builders.CASES:
        lines += ['[[case]]', f'name = "{name}"', '']
    return '\n'.join(lines)


def main(argv):
    check = '--check' in argv
    expected = {'cases.toml': render_table().encode('utf-8')}
    for name in builders.CASES:
        expected[f'case_{name}.bin'] = kernel_serialize_non_atomic(builders.build(name))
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
            print(f'[golden_078_structural] расходится: {filename}')
        print(f'[golden_078_structural] проверено {len(expected)} файлов, расхождений {len(mismatched)}')
        return 1 if mismatched else 0
    print(f'[golden_078_structural] записано {len(expected)} файлов в {os.path.relpath(OUT_DIR, ROOT)}')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
