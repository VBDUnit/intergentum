# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.13 §4 п.6: настройки модуля через ctx — чтение без схемы и со схемой (валидатор §1 п.6), запись по месту с
сохранением комментариев (§1 п.7), запрет секций ядра, `[tool_timeouts]` доезжает до тула (приложение 1.10 §12)."""
import os
import shutil
import tempfile
import tomllib

from kernel.modules import ModuleSettingsError
from tests.contract.kernel.modules_manager._support import (ModulesAsyncContractCase, ModulesContractCase, as_module,
                                                            module_state, set_dir)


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
    """Запись идёт в копию набора во временной папке — один путь на процесс (пакет `modules.<имя>` один), поэтому
    копия делается на класс, а не на тест; фикстуры репозитория не трогаются."""

    folder = None

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.folder = tempfile.mkdtemp(prefix='modules-settings-')
        cls.addClassCleanup(lambda: shutil.rmtree(cls.folder, ignore_errors=True))
        shutil.copytree(set_dir('settings_write'), cls.folder, dirs_exist_ok=True)

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.kernel = self.make_modules_kernel()
        self.kernel.modules.kernel_load_modules_non_atomic(self.folder, {})
        self.ctx = module_state('settings_writable').CTX

    def _text(self):
        with open(os.path.join(self.folder, 'settings_writable', 'settings.toml'), encoding='utf-8') as f:
            return f.read()

    async def test_update_keeps_comments_and_other_lines(self):
        before = self._text()
        await self.ctx.kernel_update_module_settings_async({('limits', 'max_items'): 5, ('limits', 'label'): 'x',
                                                            ('limits', 'tags'): ['c'], ('extra', 'new_key'): True})
        after = self._text()
        self.assertIn('# потолок', after)
        self.assertIn('# имя', after)
        self.assertIn('# Настройки модуля-фикстуры', after)
        self.assertEqual(before.count('\n') + 3, after.count('\n'), 'добавились пустая строка, секция и ключ')
        parsed = tomllib.loads(after)
        self.assertEqual(parsed['limits'], {'max_items': 5, 'ratio': 0.5, 'label': 'x', 'tags': ['c']})
        self.assertEqual(parsed['extra'], {'new_key': True})
        self.assertEqual(parsed['tool_timeouts'], {'sleeper': 7})
        self.assertEqual(self.ctx.kernel_get_module_settings_atomic()['limits']['max_items'], 5, 'кеш обновлён')

    async def test_kernel_sections_are_not_writable(self):
        with self.assertRaises(ModuleSettingsError):
            await self.ctx.kernel_update_module_settings_async({('module', 'priority'): 5})
        with self.assertRaises(ModuleSettingsError):
            await self.ctx.kernel_update_module_settings_async({('tool_timeouts', 'sleeper'): 1})
        self.assertIn('sleeper = 7', self._text())
