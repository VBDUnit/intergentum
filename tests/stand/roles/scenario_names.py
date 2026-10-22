# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля ролей, часть «имена» (ТЗ 2.5 §2.4; решения 22.10): конвенция субролей через точку — одна функция
разбора имени; публичные функции уровня, цепочки и проверки имени; утверждения `roles.depth_in_range` и
`roles.descendant_of` — синхронные, без учёта регистра, путь вместо имени — провал с причиной, не исключение."""
from kernel.modules import FUNCTION_ATOMIC
from tests.stand.roles._support import MODULE, RolesStandCase

DEPTH = 'assert: roles.depth_in_range\nmin: {lo}\nmax: {hi}\n'
DESCENDANT = 'assert: roles.descendant_of\nancestor: {ancestor}\nmin_levels: {lo}\nmax_levels: {hi}\n'


class NamesTest(RolesStandCase):
    async def test_valid_names(self):
        names = self.code('names')
        for name in ('coding', 'coding.python', 'Coding.Python_3', 'image_ocr.reader', '_x', 'a1.b2.c3'):
            with self.subTest(name):
                self.assertTrue(names.is_valid(name))
        for name in ('', '.coding', 'coding.', 'coding..python', '1coding', 'coding.2d', 'код', 'coding python',
                     'module:coding', '/abs/path/coding.md', None, 7):
            with self.subTest(name):
                self.assertFalse(names.is_valid(name))

    async def test_depth_and_chain(self):
        names = self.code('names')
        self.assertEqual(names.depth('coding'), 0)
        self.assertEqual(names.depth('coding.python.messengers'), 2)
        self.assertEqual(names.chain('coding.python.messengers'),
                         ('coding', 'coding.python', 'coding.python.messengers'))
        with self.assertRaises(ValueError):
            names.depth('coding..x')

    async def test_descendant_is_by_segments_and_ignores_case(self):
        names = self.code('names')
        self.assertTrue(names.is_descendant('Coding.Python', 'coding', 1, 1))
        self.assertTrue(names.is_descendant('coding.python', 'coding.python', 0, 0))
        self.assertFalse(names.is_descendant('coding.python_old', 'coding.python', 0, 99), 'граница — сегмент')
        self.assertFalse(names.is_descendant('coding.python.x', 'coding', 1, 1))
        self.assertFalse(names.is_descendant('codingx', 'coding', 0, 99))

    async def test_public_functions_are_atomic_and_answer(self):
        functions = {item.name: item for item in self.kernel.modules.kernel_get_module_public_functions_atomic(MODULE)}
        for name in ('roles_name_depth', 'roles_name_chain', 'roles_name_is_valid'):
            with self.subTest(name):
                self.assertEqual(functions[name].function_class, FUNCTION_ATOMIC)
        self.assertEqual(self.call_atomic('roles_name_depth', 'a.b.c'), 2)
        self.assertEqual(self.call_atomic('roles_name_chain', 'a.b'), ('a', 'a.b'))
        self.assertIs(self.call_atomic('roles_name_is_valid', 'a..b'), False)
        with self.assertRaises(ValueError):
            self.call_atomic('roles_name_depth', '/abs/a.md')


class NameAssertionsTest(RolesStandCase):
    async def test_concierge_sees_only_top_level(self):
        tree = DEPTH.format(lo=0, hi=0)
        self.assertIs(self.check(tree, 'coding'), True)
        self.assertIs(self.check(tree, 'CODING'), True)
        self.assertIsNot(self.check(tree, 'coding.python'), True)

    async def test_direct_subroles_only(self):
        tree = DESCENDANT.format(ancestor='coding', lo=1, hi=1)
        self.assertIs(self.check(tree, 'coding.python'), True)
        self.assertIs(self.check(tree, 'Coding.Python'), True, 'регистр не важен')
        self.assertIsNot(self.check(tree, 'coding'), True)
        self.assertIsNot(self.check(tree, 'coding.python.messengers'), True)
        self.assertIsNot(self.check(tree, 'testing.photoshop'), True)

    async def test_role_and_all_its_subroles(self):
        tree = DESCENDANT.format(ancestor='coding.python', lo=0, hi=99)
        self.assertIs(self.check(tree, 'coding.python'), True)
        self.assertIs(self.check(tree, 'coding.python.messengers'), True)
        self.assertIsNot(self.check(tree, 'coding.python_old'), True)

    async def test_a_path_or_garbage_is_a_reasoned_failure(self):
        for value in ('/abs/coding.md', 'coding..x', ''):
            with self.subTest(value):
                reason = self.check(DEPTH.format(lo=0, hi=5), value)
                self.assertIsNot(reason, True)
                self.assertTrue(reason, 'провал с причиной')

    async def test_assertions_are_sync_with_prose(self):
        for name in ('roles.depth_in_range', 'roles.descendant_of'):
            with self.subTest(name):
                found = [item for item in self.kernel.rules.kernel_get_assertions_atomic() if item.name == name]
                self.assertEqual(len(found), 1)
                self.assertIs(found[0].sync_allowed, True)
                self.assertEqual(found[0].owner, MODULE)
        tree = self.kernel.rules.kernel_parse_assertion_tree_non_atomic(DESCENDANT.format(ancestor='coding', lo=1,
                                                                                          hi=1), 'yaml', strict=True)
        self.assertIn('coding', tree.prose('en'))
        self.assertIn('coding', tree.prose('ru'))
