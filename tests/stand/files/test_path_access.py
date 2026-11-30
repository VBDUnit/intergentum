# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""The request grammar and the persisted policy grammar have different compatibility contracts."""
import importlib
from itertools import product

from tests.stand.files._support import FilesStandCase


class DeclarationSyntaxTest(FilesStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.syntax = importlib.import_module('modules.files.lib.path_access')

    def pairs(self, text, **options):
        return [(entry.path, entry.mode) for entry in self.syntax.parse(text, **options)]

    def test_inline_forms(self):
        for separator, header in product((';', ', ', '  ;   ', '\r\n', '\n'), ('', 'list:\r\n')):
            with self.subTest(separator=separator, header=header):
                text = header + '  FLUX3_Klein  r' + separator + 'FLUX3_Klein/jpg_512   rw '
                self.assertEqual(self.pairs(text), [('FLUX3_Klein', 'r'), ('FLUX3_Klein/jpg_512', 'rw')])

    def test_literal_punctuation_and_spaces(self):
        for path in ('каталог,  июнь', 'rw', ',data', 'a rx; b', 'a r b', "it's mine", '1' + ',' * 3900):
            self.assertEqual(self.pairs(path + ' rw'), [(path, 'rw')])
        for value in (None, '', '   ', '\r\n'):
            self.assertEqual(self.pairs(value), [])
        self.assertEqual(self.pairs('r r;w w,rw rw;'), [('r', 'r'), ('w', 'w'), ('rw', 'rw')])

    def test_quoted_round_trip(self):
        names = ['a""b', 'shots r, final', 'x w; y', ',next', 'clip  7', 'C:\\Каталог\\', 'x"', '"']
        for left, right, separator in product(names, names, (',', ';', '\n')):
            quoted = ['"' + name.replace('"', '""') + '"' for name in (left, right)]
            self.assertEqual(self.pairs(quoted[0] + ' r' + separator + quoted[1] + ' w'), [(left, 'r'), (right, 'w')])

    def test_access_aliases_and_record_boundaries(self):
        for read, write, separator in product(('r', 'read'), ('w', 'write'), (',', ', ', ';', '; ')):
            for first, second in ((read, write), (write, read)):
                self.assertEqual(self.pairs('a ' + first + separator + second + '; b r'), [('a', 'rw'), ('b', 'r')])
                self.assertEqual(self.pairs('a ' + first + separator + second + ' r'),
                                 [('a', first[0]), (second, 'r')])
        for path in ('a', '"a"'):
            for mode in ('wr', 'read write', 'write read', 'readwrite', 'writeread'):
                self.assertEqual(self.pairs(path + ' ' + mode), [('a', 'rw')])
            self.assertEqual(self.pairs(path + ' read only; b write only'), [('a', 'r'), ('b', 'w')])
        self.assertEqual(self.pairs('a r, w r', policy=True), [('a r, w', 'r')])

    def test_saved_policy_grammar(self):
        self.assertEqual(self.pairs('shots r, final r', policy=True), [('shots r, final', 'r')])
        self.assertEqual(self.pairs('list:\nshots deny; final hide_and_deny', policy=True),
                         [('shots', 'deny'), ('final', 'hide_and_deny')])
        with self.assertRaises(self.syntax.ParseError):
            self.pairs('list:\n"a""b" r', policy=True)

    def test_boundaries_and_positions(self):
        self.assertEqual(self.pairs('a' * self.syntax.MAX_PATH_LENGTH + ' r'), [('a' * self.syntax.MAX_PATH_LENGTH, 'r')])
        for value, reason, line, column in (
            ('project r; project/tmp rx', 'invalid_mode', 1, 12),
            ('project r; project/tmp', 'missing_mode', 1, 12),
            ('я r;,"b" w', 'empty', 1, 5), ('\r\n  "путь', 'quote', 2, 3),
            ('"docs"', 'missing_mode', 1, 1), ('"docs"rw', 'spacing', 1, 7),
            ('"docs" r more', 'separator', 1, 10),
            ('a r; "" r', 'path', 1, 6), ('r', 'path', 1, 1), ('list:\r\n', 'list', 1, 1),
            ('a\t r', 'control', 1, 2), ('b\u00a0 r', 'control', 1, 2), ('x r\r', 'control', 1, 4),
            ('a r; "a/../b" rw', 'dot', 1, 6), ('a deny', 'invalid_mode', 1, 1),
            ('a hide_and_deny', 'invalid_mode', 1, 1), ('x' * (self.syntax.MAX_PATH_LENGTH + 1) + ' r', 'length', 1, 1),
        ):
            with self.subTest(reason=reason, line=line, column=column):
                with self.assertRaises(self.syntax.ParseError) as ctx:
                    self.pairs(value)
                error = ctx.exception
                self.assertEqual((error.reason, error.line, error.column), (reason, line, column))
                self.assertIn(f'line {line}, column {column}', error.message('en'))
                self.assertIn(f'строка {line}, столбец {column}', error.message('ru'))
