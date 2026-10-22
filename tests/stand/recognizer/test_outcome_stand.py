# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Исход оценки вызова на плоскости «похожесть × отрыв» (ТЗ 2.3 §2.6, решение архитектора 20.10, второй круг):
картинки по умолчанию из `settings.toml` на примерах обсуждения, форма картинки, полоса вопроса, точный вызов до
плоскости, выражение вместо значения — не исполнять без спроса."""
import dataclasses
import importlib
import unittest

from tests.stand.recognizer._support import MODULE, package, settings


def _code(name):
    package()
    return importlib.import_module(f'modules.{MODULE}.{name}')


@dataclasses.dataclass(frozen=True)
class M:
    tool: str
    similarity: float
    defects: tuple = ('починка',)
    arguments: tuple = ()


class OutcomeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.outcome = _code('scoring.outcome')
        config = settings()
        cls.marked = cls.outcome.Plane(config.outcome.marked, 'marked')
        cls.unmarked = cls.outcome.Plane(config.outcome.unmarked, 'unmarked')
        cls.band = config.detector.ask_band

    def kind(self, plane, *similarities):
        matches = tuple(M(f't{i}', s) for i, s in enumerate(similarities))
        return self.outcome.decide(matches, plane, self.band).kind

    def test_examples_with_marker(self):
        o = self.outcome
        self.assertEqual(self.kind(self.marked, 0.8, 0.1), o.EXECUTE, 'опечатка в имени, соседей нет')
        self.assertEqual(self.kind(self.marked, 0.97, 0.3), o.EXECUTE, 'одна починка разбора')
        self.assertEqual(self.kind(self.marked, 0.75, 0.75), o.ASK, 'ничья: «X или Y?»')
        self.assertEqual(self.kind(self.marked, 0.8, 0.6), o.ASK, 'отрыв 0.25 — спросить')
        self.assertEqual(self.kind(self.marked, 0.5), o.ASK, 'нет обязательного аргумента')
        self.assertEqual(self.kind(self.marked, 0.3), o.ASK, 'один слабый кандидат: «ты хотел X?»')
        self.assertEqual(self.kind(self.marked, 0.3, 0.29), o.REMARK, 'слабо и без отрыва')
        self.assertEqual(self.kind(self.marked, 0.1, 0.05), o.REMARK, 'мусор в маркере')
        self.assertEqual(self.kind(self.marked, 0.95, 0.75), o.EXECUTE, 'очень похож, отрыв 0.21')

    def test_examples_without_marker(self):
        o = self.outcome
        self.assertEqual(self.kind(self.unmarked, 0.97, 0.2), o.EXECUTE)
        self.assertEqual(self.kind(self.unmarked, 0.75), o.ASK, 'без маркера осторожнее: спросить')
        self.assertEqual(self.kind(self.unmarked, 0.9, 0.6), o.ASK, 'отрыв 0.33 — мало для исполнения без маркера')
        self.assertEqual(self.kind(self.unmarked, 0.4), o.SILENCE)
        self.assertEqual(self.kind(self.unmarked, 0.1, 0.1), o.SILENCE)

    def test_exact_call_skips_the_plane(self):
        exact = (M('read_file', 1.0, ()), M('read_files', 0.99))
        decision = self.outcome.decide(exact, self.unmarked, self.band)
        self.assertEqual((decision.kind, decision.best.tool), (self.outcome.EXECUTE, 'read_file'))

    def test_band_lists_close_tools(self):
        matches = (M('a', 0.8), M('b', 0.75), M('c', 0.5))
        decision = self.outcome.decide(matches, self.marked, self.band)
        self.assertEqual([match.tool for match in decision.band], ['a', 'b'])
        self.assertAlmostEqual(decision.gap, 0.0625)

    def test_no_candidates(self):
        self.assertEqual(self.outcome.decide((), self.marked, self.band).kind, self.outcome.REMARK)
        self.assertEqual(self.outcome.decide((), self.unmarked, self.band).kind, self.outcome.SILENCE)

    def test_plane_shape_is_checked(self):
        for rows in ((), ('',), ('ВВ', 'В'), ('ВX',)):
            with self.subTest(rows=rows), self.assertRaises(self.outcome.PlaneError):
                self.outcome.Plane(rows, 'тест')
        tiny = self.outcome.Plane(('ПВ', 'ИП'), 'тест')
        self.assertEqual(tiny.at(1.0, 1.0), self.outcome.EXECUTE)
        self.assertEqual(tiny.at(0.0, 0.0), self.outcome.SILENCE)
        self.assertEqual(tiny.at(0.49, 0.51), self.outcome.ASK)

    def test_expression_value_is_not_executed_without_asking(self):
        model = _code('detector.model')
        pycall = _code('detector.pycall')
        _name, arguments, defects = pycall.decode_one('read_file(path)', model.StepBudget(1992), 92)
        self.assertEqual([defect.kind for defect in defects], [model.EXPRESSION_VALUE])
        self.assertEqual(arguments, (('#0', 'path'),))
        literal = pycall.decode_one('read_file("a.txt")', model.StepBudget(1992), 92)
        self.assertEqual(literal[2], ())


if __name__ == '__main__':
    unittest.main()
