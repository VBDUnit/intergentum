# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Единая шкала LOD для рендера, анализа и проверки шаблонов."""
import math


def index(level, count):
    return math.floor(level * (count - 1) + 0.5)


def levels(counts):
    """Минимальный представитель каждого интервала постоянного выбора на общей шкале.

    На границе важно то, куда попал реальный float после умножения и сложения. Ищем первый
    представимый уровень новой ветки. Совпадающие переходы разных блоков сливаются.
    """
    starts = {0.0}
    for count in set(counts):
        for branch in range(1, count):
            x = (branch - 0.5) / (count - 1)
            while index(x, count) < branch:
                x = math.nextafter(x, 1.0)
            while index(math.nextafter(x, 0.0), count) >= branch:
                x = math.nextafter(x, 0.0)
            starts.add(x)
    return tuple(sorted(starts))
