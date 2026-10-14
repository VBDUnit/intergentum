# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15ж, пакет 4.11 (X-02; вердикт 2.3): разбор единиц — одна функция без знания этажа на оба стека канала.
Ошибочная единица — доклад «выброшена» и мимо; диагностики годной — доклад каждой по порядку; годные — дальше
в порядке прихода. Приёмопередатчик и канал мира зовут её, своего цикла разбора у них нет."""
import ast
import os

from kernel.transport.protocol import KIND_ERROR, KIND_MESSAGE, KIND_OBJECT, DecodedUnit, Diagnostic, screen_units
from tests._support import world
from tests.base import FmaosTestCase

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(world.abspath(__file__))))))
CALLERS = (os.path.join(ROOT, 'kernel', 'transport', 'transceiver.py'),
           os.path.join(ROOT, 'kernel', 'channels', 'node.py'))


class ScreenUnitsTest(FmaosTestCase):
    def test_errors_are_dropped_diagnostics_reported_and_good_units_pass_in_order(self):
        events = []
        units = (DecodedUnit(KIND_MESSAGE, 'm1'),
                 DecodedUnit(KIND_ERROR, 'битая'),
                 DecodedUnit(KIND_OBJECT, 'o1', (Diagnostic('x', 'первая', 19), Diagnostic('x', 'вторая', 92))),
                 DecodedUnit(KIND_MESSAGE, 'm2'))
        for unit in screen_units(units, dropped=lambda text: events.append(('выброшена', text)),
                                 diagnosed=lambda text: events.append(('диагностика', text))):
            events.append(('годная', unit.value))
        self.assertEqual(events, [('годная', 'm1'), ('выброшена', 'битая'), ('диагностика', 'первая'),
                                  ('диагностика', 'вторая'), ('годная', 'o1'), ('годная', 'm2')])

    def test_callers_have_no_own_error_kind_branch(self):
        for path in CALLERS:
            tree = ast.parse(world.read_bytes(path))
            own = [node.lineno for node in ast.walk(tree)
                   if isinstance(node, ast.Compare) and any(isinstance(c, ast.Name) and c.id == 'KIND_ERROR'
                                                            for c in node.comparators)]
            self.assertEqual(own, [], f'{path}: свой разбор ошибочных единиц (строки {own})')
