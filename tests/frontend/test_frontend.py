# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тесты фронтенда в общем прогоне: каждый `tests/frontend/*.test.mjs` — отдельный тест, исполняется node.

node — оснастка разработчика, как линтеры: системе он не нужен (фронтенд — голый JS в браузере). Нет node — тесты
пропускаются с причиной, а не проваливаются. Провал — код выхода node не ноль; в причине — хвост его вывода.
Запуск руками: `node tests/frontend/<имя>.test.mjs` из корня репозитория."""
import os
import unittest

from tests._support.world import ROOT, listdir, run_process, which

HERE = os.path.join(ROOT, 'tests', 'frontend')
SUFFIX = '.test.mjs'
#: Потолок одного файла: самый долгий (жизнь мира на макете) — около 20 с.
LIMIT_S = 100
TAIL_LINES = 30


class FrontendNodeTests(unittest.TestCase):
    """Методы `test_<имя>` строятся по файлам `*.test.mjs` ниже."""

    def run_node(self, name):
        node = which('node')
        if node is None:
            self.skipTest('node не найден в PATH — тесты фронтенда не исполнялись')
        done = run_process([node, os.path.join(HERE, name)], cwd=ROOT, capture_output=True, text=True,
                           encoding='utf-8', timeout=LIMIT_S)
        if done.returncode != 0:
            tail = '\n'.join((done.stdout + done.stderr).splitlines()[-TAIL_LINES:])
            self.fail(f'{name}: node вернул {done.returncode}\n{tail}')


def _method(name):
    def test(self):
        self.run_node(name)
    test.__doc__ = f'node tests/frontend/{name}'
    return test


for _name in sorted(n for n in listdir(HERE) if n.endswith(SUFFIX)):
    setattr(FrontendNodeTests, 'test_' + _name[:-len(SUFFIX)].replace('-', '_'), _method(_name))
