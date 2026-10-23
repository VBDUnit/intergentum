# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Расстояние правки и сходство строк — либа ядра `kernel/lib/similarity.py` (арх 040 §6.3; решение владельца 23.10):
Левенштейн, вариант с перестановкой соседних (OSA), отсечение `limit` с полосой вокруг диагонали, сходство с
порогом; сверка с эталонным полным перебором на случайных парах."""
from kernel.lib import similarity
from tests._support import world
from tests.base import FmaosTestCase


def _reference(left, right, transpositions):
    """Эталон: полная таблица без оптимизаций."""
    table = [[0] * (len(right) + 1) for _ in range(len(left) + 1)]
    for i in range(len(left) + 1):
        table[i][0] = i
    for j in range(len(right) + 1):
        table[0][j] = j
    for i in range(1, len(left) + 1):
        for j in range(1, len(right) + 1):
            value = min(table[i - 1][j] + 1, table[i][j - 1] + 1, table[i - 1][j - 1] + (left[i - 1] != right[j - 1]))
            if (transpositions and i > 1 and j > 1 and left[i - 1] == right[j - 2]
                    and left[i - 2] == right[j - 1]):
                value = min(value, table[i - 2][j - 2] + 1)
            table[i][j] = value
    return table[len(left)][len(right)]


class SimilarityTest(FmaosTestCase):
    def test_known_pairs(self):
        self.assertEqual(similarity.edit_distance('kitten', 'sitting'), 3)
        self.assertEqual(similarity.edit_distance('', 'abc'), 3)
        self.assertEqual(similarity.edit_distance('ёлка', 'елка'), 1)
        self.assertEqual(similarity.edit_distance('retrun', 'return'), 2)
        self.assertEqual(similarity.edit_distance('retrun', 'return', transpositions=True), 1)
        self.assertEqual(similarity.edit_distance('ca', 'abc', transpositions=True), 3, 'OSA, не полный Дамерау')

    def test_limit_cuts_off(self):
        self.assertEqual(similarity.edit_distance('kitten', 'sitting', limit=1), 2)
        self.assertEqual(similarity.edit_distance('a', 'abcdef', limit=2), 3, 'разница длин — сразу')
        self.assertEqual(similarity.edit_distance('kitten', 'sitting', limit=3), 3)

    def test_against_reference(self):
        rng = world.seeded_random(23)
        for _ in range(2000):
            left = ''.join(rng.choice('abc') for _ in range(rng.randint(0, 8)))
            right = ''.join(rng.choice('abc') for _ in range(rng.randint(0, 8)))
            for transpositions in (False, True):
                exact = _reference(left, right, transpositions)
                for limit in (None, 0, 1, 2, 4):
                    expected = exact if limit is None or exact <= limit else limit + 1
                    with self.subTest(left=left, right=right, limit=limit, transpositions=transpositions):
                        self.assertEqual(similarity.edit_distance(left, right, limit=limit,
                                                                  transpositions=transpositions), expected)

    def test_similarity_and_threshold(self):
        self.assertEqual(similarity.similarity('', ''), 1.0)
        self.assertEqual(similarity.similarity('abc', 'abc'), 1.0)
        self.assertAlmostEqual(similarity.similarity('config.yaml', 'confg.yaml'), 1 - 1 / 11)
        self.assertLess(similarity.similarity('abcdef', 'uvwxyz', threshold=0.8), 0.8)
        for size in (6, 10, 20, 50, 100):
            with self.subTest(size=size):
                self.assertLess(similarity.similarity('a' * size, 'b' * size, threshold=0.9), 0.9,
                                'отсечение не строже порога из-за двоичной дроби')
        self.assertAlmostEqual(similarity.similarity('a' * 9 + 'x', 'a' * 10, threshold=0.9), 0.9, msg='ровно порог')
        self.assertAlmostEqual(similarity.similarity('retrun', 'return', transpositions=True), 1 - 1 / 6)

    def test_long_strings_need_a_limit(self):
        long = 'a' * (similarity.MAX_UNLIMITED + 1)
        with self.assertRaises(ValueError):
            similarity.edit_distance(long, long + 'b')
        started = world.perf_counter()
        self.assertEqual(similarity.edit_distance(long, 'b' + long, limit=3), 1)
        self.assertLess(world.perf_counter() - started, 5.0, 'полоса вокруг диагонали — линейно по длине')

    def test_bad_arguments(self):
        with self.assertRaises(TypeError):
            similarity.edit_distance('a', 1)
        with self.assertRaises(ValueError):
            similarity.edit_distance('a', 'b', limit=-1)
        with self.assertRaises(ValueError):
            similarity.similarity('a', 'b', threshold=1.5)
