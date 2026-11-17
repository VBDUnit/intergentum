# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Оснастка — не образец. Запись описания папки при включённой защите папок на точку.

Recorder проверяется вместе с files: изолированный стенд не замечал отказа затенённого акта записи.
"""
import datetime
import importlib
import os
import shutil
import tomllib

from tests._support.frames import as_module
from tests._support.module_packages import load_modules
from tests._support.waiting import wait_until_async
from tests.stand.files._support import FilesStandCase
from tests.base import ROOT
from tests.contract.kernel.tools_manager._support import ToolsAsyncContractCase


class DotFolderTest(FilesStandCase):
    async def test_dot_files_are_writable_but_dot_folders_are_protected(self):
        base = os.path.join(self.workspace, self.id().rsplit('.', 1)[-1])
        os.makedirs(os.path.join(base, '.protected'), exist_ok=True)
        os.makedirs(os.path.join(base, 'ordinary'), exist_ok=True)
        async def scenario():
            for suffix in ('', '_async'):
                async def run(name, *args):
                    act = self.act(name + suffix)
                    return (await act.run_async(*args)).value if suffix else act.run(*args).value
                path = os.path.join(base, '.folder.toml')
                await run('fs.file.write', path, b'[folder]\nsealed = true\n')
                renamed = os.path.join(base, '.renamed')
                await run('fs.file.rename', path, renamed)
                await run('fs.file.delete', renamed)
                for name, args in (
                        ('fs.file.write', (os.path.join(base, '.protected', 'x'), b'x')),
                        ('fs.dir.create', (os.path.join(base, '.new'),)),
                        ('fs.dir.delete', (os.path.join(base, '.protected'), True)),
                        ('fs.file.rename', (os.path.join(base, '.protected'), os.path.join(base, 'out'))),
                        ('fs.file.rename', (os.path.join(base, 'ordinary'), os.path.join(base, '.out')))):
                    with self.assertRaises(PermissionError, msg=name + suffix):
                        await run(name, *args)
        _value, error, _feed = await self.in_tool(scenario)
        self.assertIsNone(error, repr(error))
        self.assertTrue(os.path.isdir(os.path.join(base, '.protected')))
        self.assertTrue(os.path.isdir(os.path.join(base, 'ordinary')))
        self.assert_no_warnings(self.kernel)


class RecorderFolderTest(ToolsAsyncContractCase):
    async def test_recorder_repairs_old_marks_and_files_snapshot_seals_them(self):
        modules = self.tmp_dir('files-recorder-')
        self.workspace = self.tmp_dir('recordings-work-')
        for module in ('files', 'recorder'):
            shutil.copytree(os.path.join(ROOT, 'modules', module), os.path.join(modules, module),
                            ignore=shutil.ignore_patterns('__pycache__'))
        settings_path = os.path.join(modules, 'files', 'settings.toml')
        with open(settings_path, encoding='utf-8') as stream:
            settings = stream.read()
        with open(settings_path, 'w', encoding='utf-8') as stream:
            stream.write(settings.replace('override = ""', f'override = {self.workspace!r}', 1))
        name = 'lentil_20261117_162539'
        folder = os.path.join(self.workspace, 'recordings', name)
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, 'recording.svg'), 'w') as stream:
            stream.write('<svg>old</svg>')
        self.kernel = self.make_tools_kernel()
        self.addAsyncCleanup(self.kernel.kernel_shutdown_async)
        load_modules(self.kernel, modules, {module: {'critical': True} for module in ('files', 'recorder')})
        self.module_state = importlib.import_module('modules.files.state')
        storage = importlib.import_module('modules.recorder.storage')
        scan = importlib.import_module('modules.files.tree_scan')
        # Скан при старте recorder создаёт отсутствующее описание старой записи.
        descriptor = os.path.join(folder, '.folder.toml')
        self.assertTrue(await wait_until_async(lambda: os.path.isfile(descriptor), seconds=10))
        with open(descriptor, 'rb') as stream:
            self.assertEqual(tomllib.load(stream)['folder'], {'icon': 'recording.svg', 'sealed': True})
        self.assertTrue(await wait_until_async(lambda: scan.entry_id_of(folder) is not None, seconds=10))
        found, root = self.module_state.TREE_ROOTS.try_get(scan.WORKDIR_KEY)
        self.assertTrue(found)
        with as_module('files'):
            async with self.module_state.TREE_JOBS.held(self.module_state.alive):
                await scan._scan(root, root.node, ())
        node_id = scan.entry_id_of(folder)
        tree, _cut = self.module_state.TREE.i_state('folder-mark-test', 0.0)
        entry = next(row for row in tree['entries'] if row[0] == node_id)
        self.assertTrue(entry[7] & 8, 'GUI получает флаг sealed')
        self.assertTrue(any(row[0] == node_id and row[2] == 'image/svg+xml' for row in tree['looks']))
        self.assertFalse(any(row[1] == node_id for row in tree['entries']), 'запись — лист дерева')
        with as_module('recorder'):
            created = await storage.create_recording(datetime.datetime(2026, 11, 17, 17, 0, tzinfo=datetime.timezone.utc))
        with open(os.path.join(created.path, '.folder.toml'), 'rb') as stream:
            self.assertTrue(tomllib.load(stream)['folder']['sealed'])
        self.assert_no_warnings(self.kernel)
