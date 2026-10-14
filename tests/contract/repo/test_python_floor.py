# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Гейт канона: система живёт на Python 3.11 и выше.

Пол — не вкус, а физика доктрины нуля зависимостей: настройки модулей (`settings.toml`), паспорта либ
(`LIB.toml`) и конфигурация заголовков лицензии читаются `tomllib`, который появился в 3.11; сторонний
`tomli` запрещён, то есть на 3.10 система не может прочитать собственные настройки.

Рекомендуемая версия — 3.13 и выше: там есть `sys._is_gil_enabled()` (дефолт `spin` Slim-примитивов и
строка в boot-лог при старте). Требованием версии это не делается — на 3.11 и 3.12 атрибут читается через
`getattr` с дефолтом «GIL включён», и код это переживает. Свободно-поточная сборка — не версия, а вторая
сборка в CI (`sync-primitives` §10: тесты гоняются на обеих).
"""
import os
import sys
import unittest

from tests._support import world
from tests._support.runner import MIN_PYTHON
from tests.base import ROOT, FmaosTestCase

#: Версия, начиная с которой в стандартной библиотеке есть `tomllib`.
TOMLLIB_SINCE = (3, 11)


class PythonFloorTest(FmaosTestCase):
    """Пол версии Python объявлен и соблюдён."""

    def test_floor_is_where_tomllib_appeared(self):
        """Пол раннера стоит ровно там, где `tomllib` появился в стандартной библиотеке."""
        self.assertEqual(MIN_PYTHON, TOMLLIB_SINCE, 'пол версии двигается только вместе с его причиной')

    def test_tomllib_reads_our_own_config(self):
        """`tomllib` на месте и читает наш же конфиг: настройки системы держатся на нём, и только на нём."""
        import tomllib

        conf = world.read_toml(os.path.join(ROOT, 'tools', 'license_header.toml'))
        self.assertIn('author', conf)

    def test_interpreter_satisfies_floor(self):
        """Прогон идёт на версии не ниже пола — иначе нулевой слой раннера не пустил бы сюда."""
        self.assertGreaterEqual(sys.version_info[:2], MIN_PYTHON)


if __name__ == '__main__':
    unittest.main()
