# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`tools/sync_libs.py`, оригинал либы внутри модуля (`--from-module`): оригинал не трогается, копии получают его
код и паспорт (кроме своих name/mirrors/binary_paths), лишние файлы копии уходят, сверка видит расхождение."""
import os
import unittest

from tests._support import world
from tools import sync_libs


def write(path, text):
    world.makedirs(os.path.dirname(path), exist_ok=True)
    world.write_text(path, text)


def passport(version, mirrors='[]'):
    return f'name = "wire"\nversion = "{version}"\nsource_repo = "оригинал — modules/origin/lib/wire"\n' \
           f'status = "in_progress"\nmirrors = {mirrors}\nbinary_paths = []\n'


class FromModuleTest(unittest.TestCase):
    def setUp(self):
        holder = world.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.root = holder.name
        self.origin = os.path.join(self.root, 'modules', 'origin', 'lib', 'wire')
        self.copy = os.path.join(self.root, 'modules', 'user', 'lib', 'wire')
        write(os.path.join(self.origin, 'LIB.toml'), passport('0.2.0'))
        write(os.path.join(self.origin, '__init__.py'), 'VALUE = 2\n')
        write(os.path.join(self.origin, 'part', 'deep.py'), 'DEEP = 1\n')
        write(os.path.join(self.copy, 'LIB.toml'), passport('0.1.0', '["user/x"]'))
        write(os.path.join(self.copy, '__init__.py'), 'VALUE = 1\n')
        write(os.path.join(self.copy, 'stale.py'), 'OLD = 1\n')

    def read(self, *parts):
        return world.read_text(os.path.join(*parts))

    def test_copy_gets_origin_code_and_origin_is_untouched(self):
        before = {rel: self.read(self.origin, *rel.split('/')) for rel in sync_libs._files(self.origin, False)}
        self.assertNotEqual(sync_libs.check(['wire'], root=self.root, module='origin'), [], 'до раскладки — расхождение')
        report = dict(sync_libs.sync('wire', None, root=self.root, module='origin'))
        self.assertEqual(report[self.origin], 'оригинал — не трогается')
        self.assertEqual(report[self.copy], 'обновлено')
        after = {rel: self.read(self.origin, *rel.split('/')) for rel in sync_libs._files(self.origin, False)}
        self.assertEqual(after, before, 'оригинал не тронут')
        self.assertEqual(self.read(self.copy, '__init__.py'), 'VALUE = 2\n')
        self.assertEqual(self.read(self.copy, 'part', 'deep.py'), 'DEEP = 1\n')
        self.assertFalse(world.exists(os.path.join(self.copy, 'stale.py')), 'лишний файл копии ушёл')
        copy_passport = sync_libs.read_passport(self.copy)
        self.assertEqual((copy_passport['version'], copy_passport['mirrors']), ('0.2.0', ['user/x']))
        self.assertEqual(sync_libs.check(['wire'], root=self.root, module='origin'), [])

    def test_dry_run_writes_nothing_and_unknown_module_is_refused(self):
        sync_libs.sync('wire', None, dry_run=True, root=self.root, module='origin')
        self.assertEqual(self.read(self.copy, '__init__.py'), 'VALUE = 1\n')
        with self.assertRaises(sync_libs.SyncError):
            sync_libs.sync('wire', None, root=self.root, module='nobody')


if __name__ == '__main__':
    unittest.main()


class ReleasePackageTest(unittest.TestCase):
    def test_version_comes_from_the_passport_inside_the_release_package(self):
        """Релиз-пакет либы (microimg 1.3.0): паспорт внутри пакета, `__version__` нет — версия из паспорта, метка
        источника — из аргумента."""
        holder = world.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        write(os.path.join(holder.name, 'wire', 'LIB.toml'), passport('1.3.0'))
        write(os.path.join(holder.name, 'wire', '__init__.py'), 'VALUE = 3\n')
        meta = sync_libs.source_meta(holder.name, 'wire', 'поставка wire 1.3.0')
        self.assertEqual((meta['version'], meta['source_repo']), ('1.3.0', 'поставка wire 1.3.0'))

    def test_check_after_sync_from_release_package_is_clean(self):
        """Паспорт внутри релиз-пакета в сверке не участвует, как и паспорт копии: сразу после раскладки расхождения нет,
        после правки кода в источнике — есть."""
        holder = world.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        root, source = os.path.join(holder.name, 'root'), os.path.join(holder.name, 'release')
        write(os.path.join(source, 'wire', 'LIB.toml'), passport('1.3.0'))
        write(os.path.join(source, 'wire', '__init__.py'), 'VALUE = 3\n')
        write(os.path.join(root, 'modules', 'user', 'lib', 'wire', 'LIB.toml'), passport('1.2.0'))
        sync_libs.sync('wire', source, root=root, label='поставка wire 1.3.0')
        self.assertEqual(sync_libs.check(['wire'], source=source, root=root), [])
        write(os.path.join(source, 'wire', '__init__.py'), 'VALUE = 4\n')
        self.assertNotEqual(sync_libs.check(['wire'], source=source, root=root), [])
