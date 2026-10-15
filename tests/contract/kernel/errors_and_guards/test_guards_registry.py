# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.16 §3 п.5: реестр сторожей ядра `kernel/guards.py` — данными; у каждого сторожа есть contract-тест, и реестр
сверяется с папкой тестов (файл, класс, метод существуют); на штатной нагрузке сторожа молчат."""
import ast
import os

from kernel.guards import GUARDS, Guard
from tests.base import ROOT
from tests._support import world
from tests.contract.kernel.errors_and_guards._support import ErrorsAsyncContractCase, ErrorsContractCase

#: Сторожа ТЗ §2 — каждый обязан быть в реестре.
REQUIRED = {'await_under_lock', 'render_under_lock', 'iterative_search_from_sync', 'atomic_act_honesty',
            'abandoned_session', 'lock_hierarchy', 'event_cascade', 'dead_context', 'long_lock_hold',
            'block_fingerprint'}


def _test_methods(path):
    """`{(класс, метод)}` теста по AST — без импорта файла."""
    tree = ast.parse(world.read_text(path), path)
    found = set()
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name.startswith('test'):
                    found.add((node.name, item.name))
    return found


class GuardsRegistryTest(ErrorsContractCase):
    def test_registry_is_data_with_every_required_guard(self):
        self.assertTrue(all(isinstance(guard, Guard) for guard in GUARDS))
        names = [guard.name for guard in GUARDS]
        self.assertEqual(len(names), len(set(names)), 'имена сторожей уникальны')
        self.assertEqual(REQUIRED - set(names), set(), 'сторож без записи в реестре')

    def test_every_guard_has_where_what_and_an_existing_contract_test(self):
        for guard in GUARDS:
            with self.subTest(guard=guard.name):
                self.assertTrue(guard.where and guard.catches, 'где стоит и что ловит — словами')
                file_part, class_name, method = guard.test.split('::')
                self.assertTrue(file_part.startswith('tests/contract/'), 'сторож без contract-теста — не сторож')
                path = os.path.join(ROOT, *file_part.split('/'))
                self.assertTrue(world.isfile(path), f'{guard.test}: файла нет')
                self.assertIn((class_name, method), _test_methods(path), f'{guard.test}: теста нет')

    def test_where_points_at_kernel_or_sync_code(self):
        for guard in GUARDS:
            with self.subTest(guard=guard.name):
                module_path = guard.where.split(':')[0]
                self.assertTrue(module_path.startswith(('kernel/', 'sync/')), guard.where)
                self.assertTrue(world.isfile(os.path.join(ROOT, *module_path.split('/'))), guard.where)


class QuietOnRegularLoadTest(ErrorsAsyncContractCase):
    async def test_guards_stay_silent_on_a_regular_scenario(self):
        """Штатная работа (комната, агент, сообщения, тул, события) с отладкой примитивов — ни одного WARNING+."""
        kernel = self.make_errors_kernel(strict=True, debug='verbose')
        room_id, root = self.room(kernel)
        agent = self.agent(kernel, room_id)
        for index in range(19):
            self.add(kernel, agent, f'сообщение {index}')

        async def body(**kwargs):
            return 'готово'
        self.register(kernel, 'regular', body)
        payload = await self.run_tool(kernel, root, 'regular')
        self.assertEqual(payload.outcome, 'result')
        self.assertEqual(self.reports, [])
        self.assert_no_warnings(kernel)
