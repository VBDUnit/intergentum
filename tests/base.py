# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Базовый класс тестов системы и его помощники (`reglament_dev_00_general` §13).

`FmaosTestCase` — для синхронных тестов, `FmaosAsyncTestCase` — для асинхронных
(`unittest.IsolatedAsyncioTestCase`, §13.7). Помощники живут в общей примеси `FmaosHelpers`,
чтобы обе ветки давали один и тот же набор.

Здесь — помощники, которым ядро не нужно (временный каталог) или приходит аргументом (оповещения); помощники с
ядром и слоем `sync/` — пакет `tests/_support/` (ТЗ 1.15ж, этап 0.3). Ядро в этот файл не импортируется.
"""
import os
import shutil
import tempfile
import unittest

#: Корень репозитория: `tests/base.py` -> `tests/` -> корень.
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
#: Каталог эталонов; эталоны — данные, не код (§13.4), правятся только вердиктом архитектора.
GOLDEN_DIR = os.path.join(ROOT, 'tests', 'golden')
#: Каталог временных выводов тестов; в git не попадает (.gitignore).
OUT_DIR = os.path.join(ROOT, 'tests', '_out')


class FmaosHelpers:
    """Помощники, общие для синхронных и асинхронных тестов системы."""

    def tmp_dir(self, prefix='tests-'):
        """Временный каталог на тест; уборка — в cleanup, повторная уборка и чужое удаление — не ошибка."""
        path = tempfile.mkdtemp(prefix=prefix)
        self.addCleanup(shutil.rmtree, path, True)
        return path

    @staticmethod
    def notifications(kernel, code=None, severity=None):
        """Оповещения из кольца ядра, по коду и/или уровню (без фильтра — все)."""
        ring = kernel.notifications.ring_snapshot()
        return tuple(n for n in ring if (code is None or n.code == code) and (severity is None or n.severity == severity))

    def assert_no_warnings(self, kernel, allowed=()):
        """Ассерт по умолчанию (§13.5): оповещений уровня WARNING и выше не было, кроме перечисленных кодов `allowed`."""
        from kernel.notifications import SEVERITY_CRITICAL, SEVERITY_ERROR, SEVERITY_WARNING
        loud = [n for n in kernel.notifications.ring_snapshot()
                if n.severity in (SEVERITY_WARNING, SEVERITY_ERROR, SEVERITY_CRITICAL) and n.code not in allowed]
        self.assertEqual(loud, [], f'неожиданные оповещения: {[(n.code, n.payload) for n in loud]}')

    def golden_path(self, name):
        """Путь к эталону `tests/golden/<name>`; отсутствие эталона — диагностируемая ошибка, не `None`."""
        path = os.path.join(GOLDEN_DIR, name)
        if not os.path.exists(path):
            raise FileNotFoundError(
                f'эталон не найден: tests/golden/{name}; эталоны — данные канона, '
                f'создаются вердиктом архитектора, а не тестом (§13.4)'
            )
        return path

    def out_path(self, name):
        """Путь к временному выводу теста `tests/_out/<name>`; каталог создаётся при первом обращении."""
        os.makedirs(OUT_DIR, exist_ok=True)
        return os.path.join(OUT_DIR, name)


class FmaosTestCase(FmaosHelpers, unittest.TestCase):
    """Базовый класс синхронного теста системы."""


class FmaosAsyncTestCase(FmaosHelpers, unittest.IsolatedAsyncioTestCase):
    """Базовый класс асинхронного теста системы (§13.7: `unittest` + `asyncio`, сторонних раннеров нет)."""
