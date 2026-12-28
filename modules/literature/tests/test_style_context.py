# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Scanner candidates retain their source location. Deliberate dialogue stays a human decision."""
from unittest import TestCase

from modules.literature.sentry import report


class StyleContextTest(TestCase):
    def contrast_count(self, text, lang='ru'):
        return report(text, lang)['groups'].get('contrast', 0)

    def test_spoken_or_quoted(self):
        for text, lang in (('Не пророчество. Инструкция.', 'ru'),
                           ('— Не пророчество. Инструкция.', 'ru'),
                           ('«Не пророчество. Инструкция.»', 'ru'),
                           ('— «Не пророчество. Инструкция.»', 'ru'),
                           ('“Not a prophecy. An instruction.”', 'en')):
            with self.subTest(text=text):
                self.assertEqual(self.contrast_count(text, lang), 1)

    def test_short_pair_across_a_break(self):
        for sep in ('\n', '\n\n', '\r\n\r\n'):
            with self.subTest(sep=sep):
                text = 'Не пророчество.' + sep + 'Инструкция.'
                result = report('# Заголовок' + sep + text, 'ru')
                self.assertEqual(result['groups']['contrast'], 1)
                number, _, excerpt = result['examples'][0]
                self.assertEqual(number, 1 + sep.count('\n'))
                self.assertEqual(excerpt, text.replace('\r\n', '\n'))
        self.assertEqual(self.contrast_count('Not a prophecy.\n\nAn instruction.', 'en'), 1)

    def test_boundaries_and_invitations(self):
        for text in ('— Алиса, а не хотите вы назавтра ещё немножко заработать?',
                     'Иван, а не могли бы вы подвинуться?',
                     'Не пророчество.\n\n— Инструкция.',
                     'Не пророчество.\n\n# Глава 2\nИнструкция.',
                     'Не пророчество.\n* * *\nИнструкция.',
                     'Не пророчество.\n\n\nИнструкция.'):
            with self.subTest(text=text):
                self.assertEqual(self.contrast_count(text), 0)
        self.assertGreater(self.contrast_count('— Мне нужен ключ, а не замок.'), 0)
        self.assertGreater(self.contrast_count('— Не в восемь, а в семь.'), 0)

    def test_no_double_count_and_bounded_samples(self):
        line = '— Не пророчество. Инструкция.'
        many = '\n\n'.join([line] * 40)
        result = report(many, 'ru')
        self.assertEqual(result['groups']['contrast'], 40)
        self.assertEqual(len(result['examples']), 3)
        self.assertEqual([x[0] for x in result['examples']], [1, 3, 5])
