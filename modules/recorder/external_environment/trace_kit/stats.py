# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# external-environment
"""Сводка записи: заголовок первого кадра, число кадров, сколько записей каждой метки:
`python3 stats.py <папка записи>`."""
import collections
import sys

import os

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from frames import frames, label, records  # noqa: E402


def main(argv):
    if len(argv) < 2:
        sys.exit('usage: python3 stats.py <recording folder>')
    found = frames(argv[1])
    if not found:
        sys.exit('no frames in the folder')
    counter = collections.Counter()
    for index, frame in enumerate(found):
        head, recs = records(frame)
        if index == 0 and head is not None:
            print('header:', head.fields)
        for record in recs:
            counter[label(record)] += 1
    print(f'frames: {len(found)} (numbers {found[0].number}…{found[-1].number}), '
          f'from {found[0].time} to {found[-1].time}')
    for name, count in counter.most_common():
        print(f'{name:24} {count}')


if __name__ == '__main__':
    main(sys.argv)
