# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Встроенный домен `protected.*` — приватный контур ядра на диске для защищённых настроек модулей (ТЗ
`TZ_kernel_protected_settings` §2.4, решения 26.10; по образцу `block.*` у свопа): модулю не найти, не позвать, не
затенить. Запись — одним актом: временный файл, сброс на диск, сдвиг поколений копированием, подмена."""
import os

from kernel.acts import ActNotRegisteredError
from tests._support import world
from tests.contract.kernel.acts_manager._support import ActsAsyncContractCase, ActsContractCase, as_module

NAMES = ('protected.read', 'protected.read_generation', 'protected.commit', 'protected.reset', 'protected.key_read',
         'protected.key_write')


class ProtectedDomainTest(ActsContractCase):
    def setUp(self):
        super().setUp()
        self.dir = self.tmp_dir()
        self.path = os.path.join(self.dir, 'settings.bin')
        self.kernel = self.make_acts_kernel()
        self.get = self.kernel.acts.kernel_get_act_atomic

    def files(self):
        return sorted(world.listdir(self.dir))

    def test_private_both_forms(self):
        for name in NAMES:
            for form in (name, f'{name}_async'):
                with self.subTest(act=form):
                    self.assertIsNotNone(self.get(form))
                    with as_module('user'), self.assertRaises(ActNotRegisteredError):
                        self.kernel.acts.kernel_get_act_atomic(form)

    def test_read_missing_is_none(self):
        self.assertIsNone(self.get('protected.read').run(self.path).value)
        self.assertIsNone(self.get('protected.read_generation').run(self.path, 1).value)

    def test_commit_writes_and_shifts_generations(self):
        commit = self.get('protected.commit')
        for index in range(1, 9):
            commit.run(self.path, f'v{index}'.encode(), 5)
        self.assertEqual(self.get('protected.read').run(self.path).value, b'v8')
        for n in range(1, 6):
            self.assertEqual(self.get('protected.read_generation').run(self.path, n).value, f'v{8 - n}'.encode())
        self.assertIsNone(self.get('protected.read_generation').run(self.path, 6).value)
        self.assertEqual(self.files(), ['settings.bin'] + [f'settings.bin.{n}' for n in range(1, 6)],
                         'временного файла после записи нет, поколений ровно пять')

    def test_first_commit_has_no_generations(self):
        self.get('protected.commit').run(self.path, b'first', 3)
        self.assertEqual(self.files(), ['settings.bin'])

    def test_zero_generations(self):
        commit = self.get('protected.commit')
        commit.run(self.path, b'a', 0)
        commit.run(self.path, b'b', 0)
        self.assertEqual(self.files(), ['settings.bin'])

    def test_stale_tmp_is_overwritten(self):
        world.write_bytes(self.path + '.tmp', b'half-written garbage from a killed process')
        self.get('protected.commit').run(self.path, b'good', 2)
        self.assertEqual(self.files(), ['settings.bin'])
        self.assertEqual(self.get('protected.read').run(self.path).value, b'good')

    def test_reset_removes_everything(self):
        commit = self.get('protected.commit')
        for index in range(4):
            commit.run(self.path, bytes((index,)), 3)
        world.write_bytes(self.path + '.tmp', b'x')
        self.assertIs(self.get('protected.reset').run(self.path).value, True)
        self.assertEqual(self.files(), [])
        self.assertIs(self.get('protected.reset').run(self.path).value, False, 'нечего удалять — False')

    def test_reset_keeps_neighbours(self):
        world.write_bytes(os.path.join(self.dir, 'settings.toml'), b'[module]\n')
        world.write_bytes(os.path.join(self.dir, 'settings.bin.notes'), b'not a generation')
        self.get('protected.commit').run(self.path, b'x', 2)
        self.get('protected.reset').run(self.path)
        self.assertEqual(self.files(), ['settings.bin.notes', 'settings.toml'])

    def test_key_file(self):
        key = os.path.join(self.dir, 'local.bin')
        self.assertIsNone(self.get('protected.key_read').run(key).value)
        self.get('protected.key_write').run(key, b'\x19\x92' * 16)
        self.assertEqual(self.get('protected.key_read').run(key).value, b'\x19\x92' * 16)
        self.assertEqual(self.files(), ['local.bin'])
        if world.OS_NAME == 'posix':
            self.assertEqual(world.stat(key).st_mode & 0o777, 0o600, 'ключ — только владельцу')

    def test_bad_arguments(self):
        with self.assertRaises(ValueError):
            self.get('protected.commit').run(self.path, b'x', -1)
        with self.assertRaises(ValueError):
            self.get('protected.read_generation').run(self.path, 0)


class ProtectedDomainAsyncTest(ActsAsyncContractCase):
    async def test_async_forms_do_the_same(self):
        folder = self.tmp_dir()
        path = os.path.join(folder, 'settings.bin')
        kernel = self.make_acts_kernel()
        get = kernel.acts.kernel_get_act_atomic
        await get('protected.commit_async').run_async(path, b'one', 2)
        await get('protected.commit_async').run_async(path, b'two', 2)
        self.assertEqual((await get('protected.read_async').run_async(path)).value, b'two')
        self.assertEqual((await get('protected.read_generation_async').run_async(path, 1)).value, b'one')
        self.assertIs((await get('protected.reset_async').run_async(path)).value, True)
        self.assertEqual(world.listdir(folder), [])
