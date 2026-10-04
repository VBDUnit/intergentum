# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Оценщик токенов текста (ТЗ 1.11г §1 п.28, §2.7; исследование `docs_ru/dev/research/token_estimation_research.md`):
базовый класс и реализация по классам символов, профили коэффициентов, точечная оценка и верхняя граница. Тот, кто
считает, держит оценщика и не знает метода."""
from kernel.lib.tokens import O200K, CharClassTokenEstimator, TextTokenEstimator, TokenProfile
from tests.base import FmaosTestCase


class TokenEstimatorTest(FmaosTestCase):
    def setUp(self):
        self.estimator = CharClassTokenEstimator()

    def test_contract_of_the_base_class(self):
        self.assertTrue(issubclass(CharClassTokenEstimator, TextTokenEstimator))
        with self.assertRaises(NotImplementedError):
            TextTokenEstimator().estimate('текст')
        self.assertIs(self.estimator.profile, O200K, 'умолчание — эталон o200k')

    def test_empty_and_type(self):
        self.assertEqual(self.estimator.estimate(''), 0)
        with self.assertRaises(TypeError):
            self.estimator.estimate(b'bytes')

    def test_english_prose_is_near_one_and_a_quarter_tokens_per_word(self):
        text = ('The quick brown fox jumps over the lazy dog while the cautious farmer watches from the old wooden '
                'porch and thinks about the harvest that will come in autumn. ') * 4
        words = len(text.split())
        ratio = self.estimator.estimate(text) / words
        self.assertTrue(1.0 <= ratio <= 1.5, ratio)

    def test_cyrillic_costs_more_per_char_than_latin_prose(self):
        russian = 'Быстрая бурая лиса перепрыгивает через ленивую собаку, пока фермер смотрит с крыльца. ' * 4
        per_char = self.estimator.estimate(russian) / len(russian)
        self.assertTrue(0.2 <= per_char <= 0.4, per_char)

    def test_han_is_near_point_seven_per_character(self):
        chinese = '敏捷的棕色狐狸跳过了懒狗农夫在门廊上看着' * 5
        per_char = self.estimator.estimate(chinese) / len(chinese)
        self.assertTrue(0.55 <= per_char <= 0.85, per_char)

    def test_numbers_by_groups_of_three_in_reference_profile(self):
        self.assertEqual(self.estimator.estimate('123456789012'), 4)
        per_digit = CharClassTokenEstimator(TokenProfile.derive(O200K, name='digits', digits_per_token=1))
        self.assertEqual(per_digit.estimate('123456789012'), 12)

    def test_whitespace_runs_and_newlines(self):
        base = self.estimator.estimate('word')
        self.assertEqual(self.estimator.estimate('word word'), base * 2, 'одиночный пробел прилипает к слову')
        self.assertGreater(self.estimator.estimate('word' + ' ' * 40 + 'word'), base * 2, 'длинная серия пробелов стоит')
        self.assertGreater(self.estimator.estimate('word\n\nword'), base * 2, 'перевод строки стоит')

    def test_junk_detectors(self):
        uuid = '123e4567-e89b-12d3-a456-426614174000'
        self.assertTrue(15 <= self.estimator.estimate(uuid) <= 22)
        url = 'https://example.com/some/long/path/to/resource?query=value&other=thing'
        self.assertGreater(self.estimator.estimate(url), self.estimator.estimate('example'))
        noise = 'QmFzZTY0IGVuY29kZWQgbm9pc2UgdGhhdCBnb2VzIG9uIGFuZCBvbg=='
        self.assertGreater(self.estimator.estimate(noise), len(noise) * 0.5)

    def test_emoji_clusters(self):
        single = self.estimator.estimate('🙂')
        family = self.estimator.estimate('👨‍👩‍👧')
        self.assertGreaterEqual(single, 1)
        self.assertGreater(family, single * 2)

    def test_nfc_normalization(self):
        composed = 'café'
        decomposed = 'café'
        self.assertEqual(self.estimator.estimate(composed), self.estimator.estimate(decomposed))

    def test_upper_bound_is_not_below_the_estimate(self):
        for text in ('', 'a', 'Привет, мир!', 'The quick brown fox' * 10, '数据' * 30):
            self.assertGreaterEqual(self.estimator.upper_bound(text), self.estimator.estimate(text))
        self.assertGreater(self.estimator.upper_bound('The quick brown fox ' * 50),
                           self.estimator.estimate('The quick brown fox ' * 50))

    def test_profile_changes_the_estimate(self):
        heavy = CharClassTokenEstimator(TokenProfile.derive(O200K, name='heavy', cyrillic=0.5))
        text = 'Проверка профиля коэффициентов оценщика'
        self.assertGreater(heavy.estimate(text), self.estimator.estimate(text))

    def test_profile_is_immutable_and_named(self):
        with self.assertRaises(Exception):
            O200K.cyrillic = 1.0
        with self.assertRaises(ValueError):
            TokenProfile.derive(O200K, name='bad', cyrillic=-1)
        self.assertEqual(O200K.name, 'o200k')
