# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Похожесть вызова на тул (ТЗ 2.3 §2.6, решение архитектора 20.10): точный вызов — ровно 1.0; опечатка в имени
дешевле чужого слова; `file_path` вместо `path` дешевле чужого аргумента; нет обязательного — штраф; починки разбора
общие для всех тулов; порядок совпадений детерминирован."""
import dataclasses
import importlib
import unittest

from tests.stand.recognizer._support import MODULE, package, settings


def _code(name):
    package()
    return importlib.import_module(f'modules.{MODULE}.{name}')


@dataclasses.dataclass(frozen=True)
class Arg:
    name: str
    optional: bool = False


@dataclasses.dataclass(frozen=True)
class Tool:
    name: str
    arguments: tuple
    aliases: tuple = ()


READ = Tool('read_file', (Arg('path'), Arg('encoding', True)), ('cat',))
DELETE = Tool('delete_file', (Arg('path'),))
DELETE_MANY = Tool('delete_files', (Arg('paths'),))
FETCH = Tool('fetch', (Arg('url'), Arg('method', True)))


class ScoringTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.model = _code('detector.model')
        cls.algorithm = _code('scoring.algorithm')
        cls.penalties = settings().detector.penalties
        cls.scorer = cls.algorithm.FastCallScorer(cls.penalties)

    def call(self, name, arguments, defects=()):
        return self.model.DecodedCall(name, tuple(arguments), tuple(defects), 0, (0, 1), self.model.ZONE_PLAIN)

    def best(self, call, tools):
        return self.scorer.score(call, tools)[0]

    def kinds(self, match):
        return [defect.kind for defect in match.defects]

    def test_exact_call_is_one(self):
        match = self.best(self.call('read_file', [('path', 'a')]), (READ, FETCH))
        self.assertEqual((match.tool, match.similarity, match.defects), ('read_file', 1.0, ()))
        self.assertEqual(self.best(self.call('cat', [('path', 'a')]), (READ,)).similarity, 1.0, 'алиас — точно')

    def test_safe_normalization(self):
        match = self.best(self.call('functions.ReadFile', [('path', 'a')]), (READ,))
        self.assertEqual(self.kinds(match), [self.model.NAME_NORMALIZED])
        self.assertAlmostEqual(match.similarity, 0.97)

    def test_one_letter_beats_other_word(self):
        # Сравнивается весь вызов: имя на букву от `delete_files`, но аргумент — его; у `delete_file` имя точное, а
        # аргумент с опечаткой. Ближе — `delete_files`, и оба рядом (дальше это «спросить»).
        matches = self.scorer.score(self.call('delete_file', [('paths', 'a\nb')]), (DELETE, DELETE_MANY))
        self.assertEqual([match.tool for match in matches], ['delete_files', 'delete_file'])
        self.assertLess(matches[0].similarity - matches[1].similarity, 0.25)
        typo = self.best(self.call('delte_file', [('path', 'a')]), (DELETE, FETCH))
        self.assertEqual((typo.tool, self.kinds(typo)), ('delete_file', [self.model.NAME_TYPO]))
        far = self.best(self.call('remove_entry', [('path', 'a')]), (DELETE,))
        self.assertLess(far.similarity, typo.similarity)

    def test_transposed_letters_are_one_edit(self):
        self.assertTrue(self.algorithm.one_edit('raed_file', 'read_file'))
        self.assertFalse(self.algorithm.one_edit('rade_file', 'read_file'))

    def test_renamed_argument_cheaper_than_unknown(self):
        renamed = self.best(self.call('read_file', [('file_path', 'a')]), (READ,))
        self.assertEqual(self.kinds(renamed), [self.model.ARG_RENAMED_TOKENS])
        self.assertEqual(renamed.arguments, (('path', 'a'),), 'восстановленный вызов — по именам схемы')
        unknown = self.best(self.call('read_file', [('path', 'a'), ('mode', 'r')]), (READ,))
        self.assertEqual(self.kinds(unknown), [self.model.ARG_UNKNOWN])
        self.assertGreater(renamed.similarity, unknown.similarity * self.scorer.penalty(self.model.ARG_MISSING))

    def test_missing_required_and_positional(self):
        missing = self.best(self.call('read_file', []), (READ,))
        self.assertEqual(self.kinds(missing), [self.model.ARG_MISSING])
        positional = self.best(self.call('read_file', [('#0', 'a')]), (READ,))
        self.assertEqual(positional.arguments, (('path', 'a'),))
        self.assertEqual(self.kinds(positional), [self.model.ARG_POSITIONAL])

    def test_parse_defects_are_shared(self):
        defects = (self.model.Defect(self.model.FENCE), self.model.Defect(self.model.TRAILING_COMMA))
        matches = self.scorer.score(self.call('read_file', [('path', 'a')], defects), (READ, FETCH))
        self.assertAlmostEqual(matches[0].similarity, 0.99 * 0.98)
        self.assertLess(matches[1].similarity, matches[0].similarity)

    def test_order_is_deterministic(self):
        twins = (Tool('beta', (Arg('x'),)), Tool('alpha', (Arg('x'),)))
        matches = self.scorer.score(self.call('gamma', [('x', 1)]), twins)
        self.assertEqual([match.tool for match in matches], ['alpha', 'beta'])

    def test_penalties_from_settings_override(self):
        scorer = self.algorithm.FastCallScorer(dict(self.penalties, **{self.model.NAME_TYPO: 0.5}))
        self.assertAlmostEqual(scorer.score(self.call('delte_file', [('path', 'a')]), (DELETE,))[0].similarity, 0.5)


if __name__ == '__main__':
    unittest.main()
