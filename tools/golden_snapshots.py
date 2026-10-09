#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Генератор golden-кадров снимков (`tests/golden/snapshots/`; ТЗ 1.15 §2.8).

Случаи строятся `tests/golden/snapshots/builders.py` без ядра (сущности стороны без ядра с фиксированными
идентификаторами и временем); генератор пишет `cases.toml` (имя и вид кадра) и `case_<имя>.bin` текущей реализацией.
Эталоны — данные канона: перегенерация — только вердиктом архитектора. Запуск: `python tools/golden_snapshots.py
[--check]` — `--check` не пишет, а сверяет файлы с реализацией и возвращает 1 при расхождении.
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from kernel.serialization import kernel_serialize_non_atomic  # noqa: E402
from tests.golden.snapshots import builders  # noqa: E402

OUT_DIR = os.path.join(ROOT, 'tests', 'golden', 'snapshots')


def render_table():
    lines = ['# SPDX-License-Identifier: Apache-2.0', '# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)',
             '# Golden-кадры снимков — ДАННЫЕ канона (сгенерировано tools/golden_snapshots.py; правка — вердиктом).',
             '# name — имя случая (builders.build(name)), kind — вид кадра; байты — в case_<name>.bin.', '']
    for name in builders.CASES:
        lines += ['[[case]]', f'name = "{name}"', f'kind = "{builders.kind_of(name)}"', '']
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
            print(f'[golden_snapshots] расходится: {filename}')
        print(f'[golden_snapshots] проверено {len(expected)} файлов, расхождений {len(mismatched)}')
        return 1 if mismatched else 0
    print(f'[golden_snapshots] записано {len(expected)} файлов в {os.path.relpath(OUT_DIR, ROOT)}')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
