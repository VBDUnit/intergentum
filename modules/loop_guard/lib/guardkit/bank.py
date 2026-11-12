# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Выбор вариативного текста: однотипный текст в ленте сам затягивает слабые модели в повтор, поэтому вариантов много,
а подряд один и тот же не берётся (антидубль П2 канона)."""


def pick(variants, used, fraction):
    """Вариант из `variants`, которого нет в `used` (если такие есть); `fraction` — случайное число [0, 1) снаружи
    (случайность — внешний мир, её даёт вызывающий). → `(номер, текст)`. Пусто — `ValueError`."""
    if not variants:
        raise ValueError('банк текстов пуст: выбрать нечего')
    fresh = [index for index in range(len(variants)) if index not in used] or list(range(len(variants)))
    index = fresh[min(int(fraction * len(fresh)), len(fresh) - 1)]
    return index, variants[index]
