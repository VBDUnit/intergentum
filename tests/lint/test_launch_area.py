# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Область `launch/` — точки входа процессов, до-ядерный код (вердикт архитектора при сдаче 1.11в; канон 070 §2).

Это код системы: на нём действуют запреты сторонних библиотек, чужих сериализаций, JSON, печати и голых примитивов
потоков. Внешний мир до-ядерный код трогает напрямую — актов ещё нет (канон 070 §2 шаг 3), поэтому правило «внешний
мир только актами» здесь не действует; цикл событий процесса крутит именно точка входа."""
from tests.base import FmaosTestCase
from tools.lint import core, rules_imports


class LaunchAreaTest(FmaosTestCase):
    def test_launch_is_a_system_area(self):
        self.assertEqual(core.area_of('launch/worker.py'), core.AREA_LAUNCH)
        self.assertIn(core.AREA_LAUNCH, core.SYSTEM_AREAS)
        self.assertIn(core.AREA_LAUNCH, rules_imports.NO_THREADS_AREAS)
        self.assertNotIn(core.AREA_LAUNCH, rules_imports.NO_WORLD_AREAS, 'до-ядерный код трогает внешний мир сам')

    def test_launch_files_are_collected(self):
        rels = {unit.rel for unit in core.collect(scope=core.AREA_LAUNCH)}
        self.assertIn('launch/worker.py', rels)
