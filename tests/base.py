# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Базовый класс тестов системы и его помощники (`reglament_dev_00_general` §13).

`FmaosTestCase` — для синхронных тестов, `FmaosAsyncTestCase` — для асинхронных
(`unittest.IsolatedAsyncioTestCase`, §13.7). Помощники живут в общей примеси `FmaosHelpers`,
чтобы обе ветки давали один и тот же набор.

Часть помощников — заглушки: они опираются на подсистемы ядра, которых ещё нет. Заглушка бросает
`NotImplementedError` с адресом захода, который её закрывает; молчаливого «пока вернём True» нет —
иначе тест, который думает, что проверил тишину, не проверит ничего (§4: молчаливых ошибок не бывает).
"""
import os
import unittest

#: Корень репозитория: `tests/base.py` -> `tests/` -> корень.
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
#: Каталог эталонов; эталоны — данные, не код (§13.4), правятся только вердиктом архитектора.
GOLDEN_DIR = os.path.join(ROOT, 'tests', 'golden')
#: Каталог временных выводов тестов; в git не попадает (.gitignore).
OUT_DIR = os.path.join(ROOT, 'tests', '_out')


class FmaosHelpers:
    """Помощники, общие для синхронных и асинхронных тестов системы."""

    def assert_silent(self):
        """Ассерт по умолчанию (§13.5): оповещений уровня WARNING и выше не было.

        Реализуется в заходе 1.3 — вместе с `KernelNotifications`: помощник подписывается на
        оповещения на время теста и падает, если пришло WARNING+, не перечисленное явно.
        """
        raise NotImplementedError(
            'assert_silent ждёт заход 1.3 (KernelNotifications): реестр оповещений ещё не существует'
        )

    def dummy_time(self):
        """Управляемые часы теста (§13.3-2): затенение атомарного акта `sys.time.now` дамми-телом.

        Реализуется в заходе 1.5 — вместе с менеджером актов: до него затенять нечего, а спать
        и ждать реального времени в тестах запрещено (§13.6).
        """
        raise NotImplementedError(
            'dummy_time ждёт заход 1.5 (менеджер актов): затенять акт sys.time.now пока нечем'
        )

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
