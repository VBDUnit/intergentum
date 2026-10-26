# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Публичные `fs.*` отказывают на файлах защищённых настроек модулей (ТЗ `TZ_kernel_protected_settings` §2.4,
решение архитектора 26.10): `settings.bin`, его поколения и временные файлы, `settings.lock` в папке модуля —
`ProtectedSettingsFileError` и чтению, и записи. Только эти файлы: прочие внутренние файлы системы (`settings.toml`
рядом) публичные `fs.*` читают как прежде — отсев «вне рабочей папки» делают тулы, не акты."""
import os

from kernel.modules.errors import ProtectedSettingsFileError
from tests._support import world
from tests.contract.kernel.modules_manager._support import ModulesContractCase, as_module, set_dir, writable_set_folder

PROTECTED = ('settings.bin', 'settings.bin.1', 'settings.bin.12', 'settings.bin.tmp', 'settings.bin.3.tmp',
             'settings.lock')
NOT_PROTECTED = ('settings.toml', 'settings.bin.old', 'settings.bin.0', 'my_settings.bin', 'main.py')


class ProtectedFilesTest(ModulesContractCase):
    def setUp(self):
        super().setUp()
        self.folder = writable_set_folder('protected_store')
        world.copy_tree(set_dir('protected_store'), self.folder, dirs_exist_ok=True)
        self.kernel = self.make_modules_kernel()
        self.kernel.modules.kernel_load_modules_non_atomic(self.folder, {})
        self.module_dir = self.kernel.modules.kernel_get_module_info_atomic('store_owner').path
        self.created = []
        self.addCleanup(self._clean)

    def _clean(self):
        for path in self.created:
            if world.exists(path):
                world.remove(path)

    def put(self, name, data=b'payload'):
        path = os.path.join(self.module_dir, name)
        world.write_bytes(path, data)
        self.created.append(path)
        return path

    def act(self, name):
        return self.kernel.acts.kernel_get_act_atomic(name)

    def test_reads_and_writes_are_refused(self):
        for name in PROTECTED:
            path = self.put(name)
            with self.subTest(file=name):
                with as_module('user'):
                    for act, args in (('fs.file.read', (path,)), ('fs.binary.read', (path, 0, 4)),
                                      ('fs.binary.probe', (path, 4)), ('fs.file.write', (path, b'x')),
                                      ('fs.file.delete', (path,)), ('fs.file.session.open', (path, 'read'))):
                        with self.subTest(act=act), self.assertRaises(ProtectedSettingsFileError):
                            self.act(act).run(*args)
                self.assertTrue(world.exists(path), 'файл не тронут')

    def test_rename_onto_or_from_is_refused(self):
        source = self.put('settings.bin')
        other = os.path.join(self.module_dir, 'elsewhere.bin')
        self.created.append(other)
        with as_module('user'):
            with self.assertRaises(ProtectedSettingsFileError):
                self.act('fs.file.rename').run(source, other)
            plain = self.put('plain.bin')
            with self.assertRaises(ProtectedSettingsFileError):
                self.act('fs.file.rename').run(plain, os.path.join(self.module_dir, 'settings.lock'))

    def test_neighbours_are_readable(self):
        for name in NOT_PROTECTED:
            path = os.path.join(self.module_dir, name)
            if not world.exists(path):
                self.put(name)
            with self.subTest(file=name), as_module('user'):
                self.assertIsInstance(self.act('fs.file.read').run(path).value, bytes)

    def test_same_names_outside_module_folders_are_readable(self):
        path = os.path.join(self.tmp_dir(), 'settings.bin')
        world.write_bytes(path, b'mine')
        with as_module('user'):
            self.assertEqual(self.act('fs.file.read').run(path).value, b'mine')

    def test_private_acts_still_work(self):
        path = os.path.join(self.module_dir, 'settings.bin')
        self.created.append(path)
        self.act('protected.commit').run(path, b'sealed', 2)
        self.assertEqual(self.act('protected.read').run(path).value, b'sealed')

    def test_diagnostics_name_the_act_and_file(self):
        path = self.put('settings.bin')
        with as_module('user'), self.assertRaises(ProtectedSettingsFileError) as caught:
            self.act('fs.file.read').run(path)
        self.assertIn('fs.file.read', str(caught.exception))
        self.assertIn('settings.bin', str(caught.exception))
        self.assertIsInstance(caught.exception, PermissionError)
