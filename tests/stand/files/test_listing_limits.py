# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Оснастка — не образец. Ограничения листинга на настоящем модуле и реальной ФС."""
import dataclasses
import importlib
import os

from tests.stand.files._support import FilesStandCase


class ListingLimitsTest(FilesStandCase):
    async def test_listing_result_is_not_wrapped_in_llm_compression(self):
        for name in ('list_dir', 'virt_list_dir'):
            tool, _alias = self.kernel.tools.kernel_find_tool_atomic(name)
            self.assertNotIn('compress.result_prompt', dict(tool.meta))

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

    async def test_default_global_budget_and_unfiltered_totals(self):
        self.populate(130)
        value = await self.listing()
        self.assertEqual(len(value['entries']), 128)
        self.assertEqual((value['total_files'], value['total_folders']), (130, 130))
        self.assertTrue(value['files_cut'] and value['folders_cut'])
        self.assertEqual([row['name'] for row in value['entries'][:2]], ['d000', 'd001'])
        self.assertEqual(value['entries'][-1]['name'], 'd127')
        text = await self.call('list_dir', path=self.folder)
        self.assertLessEqual(len(text.splitlines()), 128)
        self.assertIn('partial listing', text)

    async def test_hidden_subfolders_are_not_walked_and_text_reports_totals(self):
        self.populate(4)
        self.write(f'{self.folder}/.folder.toml', '[folder]\nsealed = true\n')
        settings = self.module_state.SETTINGS
        self.module_state.SETTINGS = dataclasses.replace(settings, tools=dataclasses.replace(
            settings.tools, sealed_max_files_per_folder=2, sealed_max_folders_per_folder=1))
        args = dict(max_depth='3')
        value = await self.listing(**args)
        self.assertEqual([row['name'] for row in value['entries']], ['d000', '.folder.toml', 'f000.txt'])
        self.assertEqual([row['name'] for row in value['entries'][0]['entries']], ['child.txt'])
        text = await self.call('list_dir', path=self.folder, **args)
        self.assertIn('...', text)
        self.assertIn('5 files and 4 subfolders', text)
        self.assertNotIn('d001', text)
        cut = await self.listing(max_lines='1', **args)
        self.assertEqual((cut['total_files'], cut['total_folders']), (5, 4))

    async def test_sealed_defaults_and_configured_limits(self):
        self.populate(12)
        self.write(f'{self.folder}/.folder.toml', '[folder]\nsealed = true\n')
        value = await self.listing()
        self.assertEqual(len(value['entries']), 20)
        self.assertEqual((value['total_files'], value['total_folders']), (13, 12))
        settings = self.module_state.SETTINGS
        self.module_state.SETTINGS = dataclasses.replace(settings, tools=dataclasses.replace(
            settings.tools, sealed_max_files_per_folder=3, sealed_max_folders_per_folder=2))
        value = await self.listing()
        self.assertEqual([row['name'] for row in value['entries']],
                         ['d000', 'd001', '.folder.toml', 'f000.txt', 'f001.txt'])

    async def test_recursive_listing_shows_marked_folder_without_opening_it(self):
        vault = f'{self.folder}/recordings'
        self.write(f'{vault}/.folder.toml', '[folder]\nexclude_from_file_search = true\n')
        self.write(f'{vault}/hidden.txt', 'recorded')
        self.write(f'{self.folder}/src/current.txt', 'current')
        value = await self.listing(max_depth='2')
        marked, ordinary = value['entries']
        self.assertEqual(marked['name'], 'recordings')
        self.assertTrue(marked['search_excluded'])
        self.assertNotIn('entries', marked)
        self.assertEqual(ordinary['entries'][0]['name'], 'current.txt')
        filtered = await self.listing(max_depth='3', filter='*.txt;??only_files??')
        self.assertEqual([row['name'] for row in filtered['entries']], ['current.txt'])
        text = await self.call('list_dir', path=vault, max_depth='2')
        self.assertIn('excluded from traversal', text)
        self.assertIn('max_depth=1', text)
        yaml = await self.call('list_dir', path=vault, max_depth='2', format='yaml')
        root = self.kernel.kernel_load_yaml_non_atomic(yaml)
        self.assertTrue(root['search_excluded'])
        self.assertNotIn('total_files', root)
        self.assertIn('hidden.txt', await self.call('list_dir', path=vault, max_depth='1'))
        settings = self.module_state.SETTINGS
        self.module_state.SETTINGS = dataclasses.replace(settings, tools=dataclasses.replace(
            settings.tools, respect_search_excludes=False))
        self.addCleanup(setattr, self.module_state, 'SETTINGS', settings)
        self.assertIn('hidden.txt', await self.call('list_dir', path=self.folder, max_depth='2'))

    async def test_filter_applies_before_limit_and_counts_are_unfiltered(self):
        self.populate(4)
        self.write(f'{self.folder}/z.py', 'x')
        value = await self.listing(filter='*.py')
        self.assertEqual([row['name'] for row in value['entries']], ['z.py'])
        self.assertEqual(value['total_files'], 5)
        self.assertFalse(value['files_cut'])
        value = await self.listing(filter='??only_dirs??', max_lines='1')
        self.assertEqual([row['name'] for row in value['entries']], ['d000'])

    async def test_global_limit_still_caps_the_whole_tree(self):
        self.populate(4)
        value = await self.listing(max_depth='3', max_lines='2')
        self.assertEqual(value['cut_at'], 2)
        self.assertEqual(len(value['entries']), 1)
        self.assertEqual(len(value['entries'][0]['entries']), 1)

    async def test_selectors_aliases_masks_and_literal_similar_names(self):
        self.populate(2)
        self.write(f'{self.folder}/only_files.docx', 'document')
        self.write(f'{self.folder}/seq_data/item', 'item')
        for alias in ('only_dirs', 'only_dir', 'dirs_only', 'dir_only', 'only_directories', 'directories_only',
                      'only_folders', 'folder_only'):
            value = await self.listing(filter=f'seq_*;??{alias}??')
            self.assertEqual([row['name'] for row in value['entries']], ['seq_data'])
        for alias in ('only_files', 'only_file', 'files_only', 'file_only'):
            value = await self.listing(filter=f'*.txt;??{alias}??')
            self.assertEqual([row['name'] for row in value['entries']], ['f000.txt', 'f001.txt'])
        value = await self.listing(filter='only_files.docx')
        self.assertEqual([row['name'] for row in value['entries']], ['only_files.docx'])
        refused = await self.call('list_dir', path=self.folder, filter='??only_dirs??;??only_files??')
        self.assertIn('cannot be combined', refused)

    async def test_files_only_walks_hidden_route_folders_with_the_original_paths(self):
        self.write(f'{self.folder}/route/deeper/a.txt', 'a')
        self.write(f'{self.folder}/root.txt', 'root')
        value = await self.listing(filter='*.txt;??only_files??', max_depth='3')
        self.assertEqual([row['name'] for row in value['entries']], ['a.txt', 'root.txt'])
        self.assertTrue(value['entries'][0]['path'].endswith('/route/deeper/a.txt'))
        self.assertTrue(all(row['kind'] == 'f' for row in value['entries']))
        text = await self.call('list_dir', path=self.folder, filter='*.txt;??only_files??', max_depth='3')
        self.assertIn('a.txt', text)
        self.assertIn('route/deeper/a.txt', text, 'у скрытых родителей путь к файлу остаётся понятным')

    async def test_directory_mask_does_not_hide_the_route_to_a_matching_descendant(self):
        self.write(f'{self.folder}/route/seq_data/file.txt', 'file')
        value = await self.listing(filter='seq_*;??only_dirs??', max_depth='2')
        self.assertEqual([row['name'] for row in value['entries']], ['seq_data'])
        self.assertTrue(value['entries'][0]['path'].endswith('/route/seq_data'))

    async def test_line_and_entry_budgets_include_text_header_and_warning(self):
        self.populate(20)
        for limit in (1, 2, 3, 7, 12):
            text = await self.call('list_dir', path=self.folder, max_lines=str(limit))
            self.assertLessEqual(len(text.splitlines()), limit, text)
            self.assertIn('partial listing', text)
            value = await self.listing(max_lines=str(limit))
            self.assertEqual(len(value['entries']), limit)
            self.assertTrue(value['partial'])

    async def test_text_and_yaml_clamp_long_names_and_escape_expansion(self):
        name = 'start_' + 'x' * 180 + '_end.txt'
        self.write(f'{self.folder}/{name}', 'value')
        text = await self.call('list_dir', path=self.folder, max_line_length='80')
        self.assertTrue(all(len(line) <= 80 for line in text.splitlines()), text)
        self.assertIn('...[*path_was_clamped*]...', text)
        self.assertIn('_end.txt', text)
        raw = await self.call('list_dir', path=self.folder, max_line_length='80', format='yaml')
        self.assertTrue(all(len(line) <= 80 for line in raw.splitlines()), raw)
        value = self.kernel.kernel_load_yaml_non_atomic(raw)
        self.assertTrue(value['paths_clamped'])
        self.assertIn('...[*path_was_clamped*]...', value['entries'][0]['path'])
        full = await self.listing(max_line_length='1000000')
        self.assertEqual(full['entries'][0]['name'], name)
        self.assertTrue(full['entries'][0]['path'].endswith('/' + name))
        self.assertNotIn('paths_clamped', full)

    async def test_clamp_prefers_whole_components_and_handles_windows_paths(self):
        output = importlib.import_module('modules.files.tools.listing_output')
        for separator in ('/', '\\'):
            path = separator.join(('C:', 'begin', 'middle' * 30, 'last', 'filename.txt'))
            shown = output.clamp_path(path, 64)
            self.assertLessEqual(len(shown), 64)
            self.assertTrue(shown.startswith('C:' + separator))
            self.assertTrue(shown.endswith(separator + 'filename.txt'))
            self.assertIn(output.CLAMP_MARKER, shown)
        raw = {'path': '\x01' * 200, 'entries': [{'name': 'a\n' * 100, 'path': '\\' * 200}]}
        answer = output.yaml_answer(raw, 80)
        self.assertTrue(all(len(line) <= 80 for line in answer.splitlines()), answer)
        self.assertTrue(self.kernel.kernel_load_yaml_non_atomic(answer)['paths_clamped'])

    async def test_control_characters_cannot_expand_text_into_extra_lines(self):
        if os.name == 'nt':
            self.skipTest('Windows does not allow control characters in file names')
        self.write(f'{self.folder}/line\nsecond\tname.txt', 'x')
        text = await self.call('list_dir', path=self.folder)
        self.assertIn(r'line\nsecond\tname.txt', text)
        self.assertEqual(len(text.splitlines()), 2)

    async def test_registration_has_six_arguments_and_bounds_come_from_settings(self):
        info = self.kernel.tools.kernel_get_tool_info_atomic('list_dir')
        self.assertEqual([argument.name for argument in info.arguments],
                         ['path', 'filter', 'max_depth', 'max_lines', 'max_line_length', 'format'])
        defaults = {argument.name: argument.default for argument in info.arguments}
        self.assertEqual((defaults['max_lines'], defaults['max_line_length']), (None, '512'))
        self.populate(1)
        refused = await self.call('list_dir', path=self.folder, max_depth='64', max_line_length='64', format='yaml')
        self.assertIn('max_line_length', refused)

    async def test_refusal_paths_are_bounded_without_breaking_yaml(self):
        path = self.folder + '/' + 'missing' * 100
        for form in ('text', 'yaml'):
            answer = await self.call('list_dir', path=path, max_lines='2', max_line_length='80', format=form)
            self.assertTrue(all(len(line) <= 80 for line in answer.splitlines()), answer)
            if form == 'yaml':
                value = self.kernel.kernel_load_yaml_non_atomic(answer)
                self.assertIn('refused', value)
                self.assertTrue(value['paths_clamped'])
            else:
                self.assertLessEqual(len(answer.splitlines()), 2)
            self.assertIn('...[*path_was_clamped*]...', answer)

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
        for name in ('max_lines', 'max_line_length'):
            text = await self.call('list_dir', path=self.folder, **{name: '0'})
            self.assertIn(name, text)
        schema = importlib.import_module('modules.files.schema')
        for name in ('list_max_lines', 'list_max_line_length',
                     'sealed_max_files_per_folder', 'sealed_max_folders_per_folder'):
            with self.assertRaises(ValueError):
                schema.ToolsSettings(**{name: 0})

    async def test_virtual_volume_and_feed_keep_the_same_listing_path(self):
        await self.call('create_virtual_disk', name='/listing-limit', size='2MB', children_visible='false')
        await self.call('write_file', path='/listing-limit/a.txt', text='a')
        await self.call('write_file', path='/listing-limit/b.txt', text='bb')
        await self.call('write_file', path='/listing-limit/.folder.toml', text='[folder]\nsealed = true\n')
        value = self.kernel.kernel_load_yaml_non_atomic(await self.call(
            'virt_list_dir', path='/listing-limit', format='yaml', max_lines='1'))
        self.assertEqual([row['name'] for row in value['entries']], ['.folder.toml'])
        self.assertEqual(value['total_files'], 3)
        self.attach(self.root, 'alpha', 'txt', b'a')
        self.attach(self.root, 'beta', 'txt', b'bb')
        value = self.kernel.kernel_load_yaml_non_atomic(await self.call(
            'list_dir', path=self.emitter_feed, format='yaml', max_lines='2'))
        self.assertNotIn('refused', value)
        self.assertEqual([row['name'] for row in value['entries']], ['alpha.txt', 'beta.txt'])
        self.assertEqual(value['total_files'], 2)
        self.assertEqual([row['size'] for row in value['entries']], [1, 2])
        self.assert_no_warnings(self.kernel)
