# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.13 §4 п.6: настройки модуля через ctx — чтение без схемы и со схемой (валидатор §1 п.6), `[tool_timeouts]`
доезжает до тула (приложение 1.10 §12); запись — дверью настроек в текущий файл папки пользователя с сохранением
комментариев, две записи одного чтения не затирают друг друга молча (ТЗ `TZ_kernel_settings_storage_and_timers`)."""
import asyncio
import os
import tomllib

from kernel.launch_config import LaunchConfiguration
from kernel.modules import ModuleSettingsError, SettingsChangedError
from tests._support import world
from tests.contract.kernel.modules_manager._support import (ModulesAsyncContractCase, ModulesContractCase, as_module,
                                                            module_state, set_dir, writable_set_folder)


class SettingsReadTest(ModulesContractCase):
    def setUp(self):
        super().setUp()
        self.kernel = self.make_modules_kernel()
        self.load(self.kernel, 'settings')
        self.state = module_state('settings_demo')
        self.ctx = self.state.CTX

    def test_plain_read_is_a_copy_without_kernel_sections(self):
        values = self.ctx.kernel_get_module_settings_atomic()
        self.assertEqual(values, {'limits': {'max_items': 3, 'ratio': 0.5, 'label': 'demo', 'tags': ['a', 'b']}})
        values['limits']['max_items'] = 99
        self.assertEqual(self.ctx.kernel_get_module_settings_atomic()['limits']['max_items'], 3, 'копия')

    def test_schema_read_returns_an_instance(self):
        settings = self.ctx.kernel_get_module_settings_atomic(self.state.Settings)
        self.assertIsInstance(settings, self.state.Settings)
        self.assertEqual(settings.limits.max_items, 3)
        self.assertEqual(settings.limits.tags, ['a', 'b'])
        self.assertTrue(settings.enabled, 'умолчание поля схемы')

    def test_invalid_settings_name_the_path(self):
        ctx = self.ctx
        with self.assertRaises(ModuleSettingsError) as caught:
            ctx.kernel_get_module_settings_atomic(self.state.Limits)
        self.assertIn('max_items', str(caught.exception))
        bad = [m for m in self.kernel.modules.kernel_get_modules_atomic() if m.name == 'settings_bad']
        self.assertEqual(len(bad), 1, 'модуль с настройками не по схеме грузится: схему применяет он сам в init')

class ToolTimeoutsTest(ModulesContractCase):
    def test_tool_timeouts_reach_the_tool(self):
        kernel = self.make_modules_kernel()
        self.load(kernel, 'tooled')
        with as_module('tooled'):
            info = kernel.tools.kernel_get_tool_info_atomic('sleeper')
        self.assertEqual(info.default_timeout, 0)
        self.assertEqual(info.effective_timeout, 7)


class SettingsWriteTest(ModulesAsyncContractCase):
    """Запись настроек модуля — в текущий файл в папке пользователя (ТЗ `TZ_kernel_settings_storage_and_timers`);
    набор фикстур — копией во временной папке, файл поставки не трогается."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.folder = writable_set_folder('settings_write')
        world.copy_tree(set_dir('settings_write'), self.folder, dirs_exist_ok=True)
        self.settings_dir = self.tmp_dir()
        self.kernel = self.make_modules_kernel(launch=LaunchConfiguration(settings_dir=self.settings_dir))
        self.kernel.modules.kernel_load_modules_non_atomic(self.folder, {})
        self.ctx = module_state('settings_writable').CTX
        self.current_path = os.path.join(self.settings_dir, 'modules', 'settings_writable', 'settings.toml')

    async def test_hand_comments_in_the_current_file_survive_a_write(self):
        settings = await self.ctx.kernel_read_settings_async('settings_writable')
        settings.set(('limits', 'max_items'), 5)
        await self.ctx.kernel_write_settings_async(settings)
        world.write_text(self.current_path, '# моя заметка\n' + world.read_text(self.current_path))
        settings = await self.ctx.kernel_read_settings_async('settings_writable')
        settings.set(('limits', 'label'), 'x')
        await self.ctx.kernel_write_settings_async(settings)
        text = world.read_text(self.current_path)
        self.assertIn('# моя заметка', text)
        self.assertEqual(tomllib.loads(text), {'limits': {'max_items': 5, 'label': 'x'}})
        self.assertEqual(self.ctx.kernel_get_module_settings_atomic()['limits']['max_items'], 3,
                         'копию ядро само не подменяет: модуль принимает по событию изменения файла (К3)')

    async def test_two_writes_from_one_reading_do_not_lose_each_other_silently(self):
        """Две копии одного чтения пишутся одновременно: одна ложится, вторая — `SettingsChangedError` (её автор
        читает заново), но ни одна не затирает другую молча."""
        first = await self.ctx.kernel_read_settings_async('settings_writable')
        second = first.copy()
        first.set(('limits', 'max_items'), 1992)
        second.set(('limits', 'label'), 'bbb')
        results = await asyncio.gather(self.ctx.kernel_write_settings_async(first),
                                       self.ctx.kernel_write_settings_async(second), return_exceptions=True)
        refused = [item for item in results if isinstance(item, SettingsChangedError)]
        self.assertEqual(len(refused), 1, results)
        parsed = tomllib.loads(world.read_text(self.current_path))
        self.assertEqual(len(parsed['limits']), 1, 'в файле — ровно одна запись, вторая отказана явно')
