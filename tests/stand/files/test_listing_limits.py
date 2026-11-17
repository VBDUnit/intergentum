# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Оснастка — не образец. Ограничения листинга на настоящем модуле и реальной ФС."""
import dataclasses
import importlib
import os

from tests.stand.files._support import FilesStandCase


class ListingLimitsTest(FilesStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.folder = self.id().rsplit('.', 1)[-1]

    def populate(self, count):
        for index in range(count):
            self.write(f'{self.folder}/f{index:03}.txt', 'file')
            self.write(f'{self.folder}/d{index:03}/child.txt', 'child')

    async def listing(self, **args):
        text = await self.call('list_dir', path=self.folder, format='yaml', **args)
        value = self.kernel.kernel_load_yaml_non_atomic(text)
        self.assertIsInstance(value, dict, text)
        self.assertNotIn('refused', value)
        self.assert_no_warnings(self.kernel)
        return value

    async def test_defaults_limit_files_and_folders_independently(self):
        self.populate(130)
        value = await self.listing()
        self.assertEqual(len(value['entries']), 256)
        self.assertEqual((value['total_files'], value['total_folders']), (130, 130))
        self.assertTrue(value['files_cut'] and value['folders_cut'])
        self.assertEqual([row['name'] for row in value['entries'][:2]], ['d000', 'd001'])
        self.assertEqual(value['entries'][-1]['name'], 'f127.txt')

    async def test_hidden_subfolders_are_not_walked_and_text_reports_totals(self):
        self.populate(4)
        args = dict(max_depth='3', max_files_per_folder='2', max_folders_per_folder='1')
        value = await self.listing(**args)
        self.assertEqual([row['name'] for row in value['entries']], ['d000', 'f000.txt', 'f001.txt'])
        self.assertEqual([row['name'] for row in value['entries'][0]['entries']], ['child.txt'])
        text = await self.call('list_dir', path=self.folder, **args)
        self.assertIn('...', text)
        self.assertIn('4 files and 4 subfolders', text)
        self.assertNotIn('d001', text)
        cut = await self.call('list_dir', path=self.folder, max_entries='1', **args)
        self.assertIn('4 files and 4 subfolders', cut, 'общий потолок не теряет итоги папки')

    async def test_sealed_defaults_and_configured_limits(self):
        self.populate(12)
        self.write(f'{self.folder}/.folder.toml', '[folder]\nsealed = true\n')
        value = await self.listing()
        self.assertEqual(len(value['entries']), 20)
        self.assertEqual((value['total_files'], value['total_folders']), (13, 12))
        settings = self.module_state.SETTINGS
        self.module_state.SETTINGS = dataclasses.replace(settings, tools=dataclasses.replace(
            settings.tools, sealed_max_files_per_folder=3, sealed_max_folders_per_folder=2))
        value = await self.listing(max_files_per_folder='1', max_folders_per_folder='100')
        self.assertEqual([row['name'] for row in value['entries']], ['d000', 'd001', '.folder.toml'])

    async def test_filter_applies_before_limit_and_counts_are_unfiltered(self):
        self.populate(4)
        self.write(f'{self.folder}/z.py', 'x')
        value = await self.listing(filter='*.py', max_files_per_folder='1', max_folders_per_folder='1')
        self.assertEqual([row['name'] for row in value['entries']], ['d000', 'z.py'])
        self.assertEqual(value['total_files'], 5)
        self.assertFalse(value['files_cut'])
        value = await self.listing(files='false', max_folders_per_folder='1')
        self.assertEqual([row['name'] for row in value['entries']], ['d000'])

    async def test_global_limit_still_caps_the_whole_tree(self):
        self.populate(4)
        value = await self.listing(max_depth='3', max_entries='2')
        self.assertEqual(value['cut_at'], 2)
        self.assertEqual(len(value['entries']), 1)
        self.assertEqual(len(value['entries'][0]['entries']), 1)

    async def test_names_act_has_no_sizes_and_respects_virtual_only(self):
        self.populate(2)
        path = os.path.join(self.workspace, self.folder)
        async def scenario():
            sync = self.act('fs.dir.names').run(path).value
            asynchronous = (await self.act('fs.dir.names_async').run_async(path)).value
            return sync, asynchronous
        value, error, _feed = await self.in_tool(scenario)
        self.assertIsNone(error)
        for entries in value:
            self.assertEqual({entry.name for entry in entries}, {'d000', 'd001', 'f000.txt', 'f001.txt'})
            self.assertTrue(all(entry.size is None for entry in entries))
        denied = await self.call('virt_list_dir', path=path)
        self.assertIn('Permission denied', denied)
        self.assert_no_warnings(self.kernel)

    async def test_invalid_limits_are_refused(self):
        self.populate(1)
        for name in ('max_files_per_folder', 'max_folders_per_folder'):
            text = await self.call('list_dir', path=self.folder, **{name: '0'})
            self.assertIn(name, text)
        schema = importlib.import_module('modules.files.schema')
        for name in ('max_files_per_folder', 'max_folders_per_folder',
                     'sealed_max_files_per_folder', 'sealed_max_folders_per_folder'):
            with self.assertRaises(ValueError):
                schema.ToolsSettings(**{name: 0})

    async def test_virtual_volume_and_feed_keep_the_same_listing_path(self):
        await self.call('create_virtual_disk', name='/listing-limit', size='2MB', children_visible='false')
        await self.call('write_file', path='/listing-limit/a.txt', text='a')
        await self.call('write_file', path='/listing-limit/b.txt', text='bb')
        await self.call('write_file', path='/listing-limit/.folder.toml', text='[folder]\nsealed = true\n')
        value = self.kernel.kernel_load_yaml_non_atomic(await self.call(
            'virt_list_dir', path='/listing-limit', format='yaml', max_files_per_folder='1'))
        self.assertEqual([row['name'] for row in value['entries']], ['.folder.toml'])
        self.assertEqual(value['total_files'], 3)
        self.attach(self.root, 'alpha', 'txt', b'a')
        self.attach(self.root, 'beta', 'txt', b'bb')
        value = self.kernel.kernel_load_yaml_non_atomic(await self.call(
            'list_dir', path='/mnt/feed', format='yaml', max_files_per_folder='1'))
        self.assertNotIn('refused', value)
        self.assertEqual([row['name'] for row in value['entries']], ['alpha.txt'])
        self.assertEqual(value['total_files'], 2)
        self.assertEqual(value['entries'][0]['size'], 1)
        self.assert_no_warnings(self.kernel)
