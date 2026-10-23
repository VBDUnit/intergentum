# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Публичные функции модуля работы с файлами (арх §8), заход 1: класс совпадает с декларацией, вызов — по
обязательной процедуре; канонизация пути (ссылки по компоненту, выход за базу, правила Windows), известные папки,
рабочая папка.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import os
import unittest

from kernel.modules import FUNCTION_ATOMIC, FUNCTION_NON_ATOMIC
from tests._support.frames import as_module
from tests.stand.files._support import MODULE, FilesStandCase

DECLARED = {
    'canonize_path': FUNCTION_NON_ATOMIC,
    'get_known_dir': FUNCTION_NON_ATOMIC,
    'set_working_directory_pf': FUNCTION_NON_ATOMIC,
    'register_virtual_alias': FUNCTION_ATOMIC,
    'unregister_virtual_alias': FUNCTION_ATOMIC,
}


class PublicFunctionsStand(FilesStandCase):
    def call(self, function, *args):
        """Обязательная процедура: модуль загружен → функция есть и класс тот → вызов дверью класса."""
        modules = self.kernel.modules
        with as_module('tester'):
            self.assertTrue(modules.kernel_module_exists_atomic(MODULE))
            found = {f.name: f for f in modules.kernel_get_module_public_functions_atomic(MODULE)}
            self.assertEqual(found[function].function_class, DECLARED[function])
            if DECLARED[function] == FUNCTION_ATOMIC:
                return modules.kernel_call_module_function_atomic(MODULE, function, *args)
            return modules.kernel_call_module_function_non_atomic(MODULE, function, *args)

    def api(self):
        return __import__(f'modules.{MODULE}.public.api', fromlist=['api'])

    async def test_classes_match_declaration(self):
        found = {f.name: f.function_class
                 for f in self.kernel.modules.kernel_get_module_public_functions_atomic(MODULE)}
        self.assertEqual(found, DECLARED)

    async def test_canonize_relative_and_dots(self):
        base = os.path.realpath(self.tmp_dir())
        self.assertEqual(self.call('canonize_path', base, 'a/./b/../c.txt'), base + '/a/c.txt')
        self.assertEqual(self.call('canonize_path', base, '/etc//hosts'), '/etc/hosts')

    async def test_canonize_refuses_escape(self):
        base = os.path.realpath(self.tmp_dir())
        with self.assertRaises(self.api().PathEscapesBase):
            self.call('canonize_path', base, '../outside.txt')

    async def test_canonize_expands_links_and_checks_them(self):
        base = os.path.realpath(self.tmp_dir())
        os.makedirs(os.path.join(base, 'real'))
        os.symlink(os.path.join(base, 'real'), os.path.join(base, 'inner'))
        os.symlink('/etc', os.path.join(base, 'out'))
        os.symlink('../..', os.path.join(base, 'real', 'up'))
        os.symlink('real', os.path.join(base, 'near'))
        self.assertEqual(self.call('canonize_path', base, 'inner/x.txt'), base + '/real/x.txt')
        self.assertEqual(self.call('canonize_path', base, 'near/x.txt'), base + '/real/x.txt')
        for escaping in ('out/hosts', 'real/up/etc'):
            with self.subTest(path=escaping), self.assertRaises(self.api().PathEscapesBase):
                self.call('canonize_path', base, escaping)

    async def test_canonize_link_loop_hits_the_ceiling(self):
        base = os.path.realpath(self.tmp_dir())
        os.symlink(os.path.join(base, 'b'), os.path.join(base, 'a'))
        os.symlink(os.path.join(base, 'a'), os.path.join(base, 'b'))
        with self.assertRaises(self.api().LinkDepthExceeded):
            self.call('canonize_path', base, 'a')
        self.assertEqual(len(self.notifications(self.kernel, 'files.canonize_link_depth')), 1)

    async def test_canonize_windows_rules(self):
        state = self.module_state
        previous, state.PLATFORM = state.PLATFORM, 'win32'
        try:
            for bad in ('C:/dir/CON.txt', 'C:/dir/file.txt:stream', 'C:/dir/name. ', '//?/C:/x', 'C:relative'):
                with self.subTest(path=bad), self.assertRaises(self.api().PathInvalid):
                    self.call('canonize_path', 'C:/', bad)
        finally:
            state.PLATFORM = previous

    async def test_known_dirs_exist(self):
        for kind in ('temp', 'user_home'):
            with self.subTest(kind=kind):
                path = self.call('get_known_dir', kind)
                self.assertTrue(os.path.isdir(path), path)
        with self.assertRaises(ValueError):
            self.call('get_known_dir', 'nowhere')

    async def test_set_working_directory(self):
        target = os.path.realpath(self.tmp_dir())
        previous = self.call('set_working_directory_pf', target)
        self.assertEqual(previous, self.workspace)
        self.assertEqual(self.kernel.globals.kernel_global_try_get_atomic('working_dir'), (True, target))
        with self.assertRaises(FileNotFoundError):
            self.call('set_working_directory_pf', os.path.join(target, 'absent'))
        self.call('set_working_directory_pf', self.workspace)

    async def test_alias_collision_and_removal(self):
        self.assertEqual(self.call('register_virtual_alias', '/skills', str), '/skills')
        with self.assertRaises(ValueError):
            self.call('register_virtual_alias', '/skills/inner', str)
        self.assertTrue(self.call('unregister_virtual_alias', '/skills'))
        self.assertFalse(self.call('unregister_virtual_alias', '/skills'))


if __name__ == '__main__':
    unittest.main()
