# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Обнаружение повторений в последовательности — утилита ядра (концепт 040 «Алгоритм обнаружения повторений»).

Чистая функция над последовательностью элементов любого сравнимого типа: находит в КОНЦЕ последовательности
повторяющийся блок — какой он и сколько раз подряд повторился. Что считать зацикливанием, решает вызывающий
(менеджер событий — два повтора блока; ловля зацикливаний LLM — свои пороги).

Алгоритм: префикс-функция Кнута–Морриса–Пратта по развёрнутому хвосту. Для суффикса длины `L` наименьший
период равен `L − π[L−1]`; суффикс есть целое число повторов блока, когда период делит `L`. Один проход —
O(n) времени и O(n) памяти на массив π, без хеширования и без квадратичного перебора периодов; на хвосте
каскада событий (≤ 17 элементов) это единицы микросекунд — годится под замком ядра.
"""
import dataclasses


@dataclasses.dataclass(frozen=True, slots=True)
class Repetition:
    """Повтор в конце последовательности: блок, длина блока, число повторов подряд, длина покрытого хвоста."""

    pattern: tuple
    period: int
    repeats: int

    @property
    def length(self):
        return self.period * self.repeats


def find_repetition(sequence, *, min_period=1, min_repeats=2):
    """Самый длинный периодический суффикс с периодом ≥ `min_period` и ≥ `min_repeats` полных повторов, или `None`.

    `sequence` — любая последовательность (кортеж, список, строка) элементов, сравнимых на равенство.
    Возвращается `Repetition(pattern, period, repeats)`; `pattern` — блок в исходном порядке (конец
    последовательности — конец блока). Частичный повтор (A B A) повтором не считается.
    """
    if min_period < 1 or min_repeats < 2:
        raise ValueError('min_period ≥ 1, min_repeats ≥ 2: меньшее не является повторением')
    tail = tuple(sequence)
    n = len(tail)
    if n < min_period * min_repeats:
        return None
    # Префикс-функция развёрнутого хвоста: π[i] — длина наибольшего собственного суффикса rev[:i+1],
    # совпадающего с его префиксом; суффикс исходной длины i+1 тогда имеет период (i+1) − π[i].
    rev = tail[::-1]
    pi = [0] * n
    k = 0
    for i in range(1, n):
        while k and rev[i] != rev[k]:
            k = pi[k - 1]
        if rev[i] == rev[k]:
            k += 1
        pi[i] = k
    # Самый длинный подходящий суффикс: идём от полной длины вниз, первый годный — ответ.
    for length in range(n, min_period * min_repeats - 1, -1):
        period = length - pi[length - 1]
        if period < min_period or length % period:
            continue
        repeats = length // period
        if repeats >= min_repeats:
            return Repetition(tail[n - period:], period, repeats)
    return None
