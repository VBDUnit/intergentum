# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Двери текста настроек (заход К-1 ТЗ 2.6; арх 060 «Двери контекста»; записка головной сессии 17.10): прочитать файл
настроек модуля или ядра целиком со штампом; записать целиком — только если файл ещё такой (`expect`), после проверки
TOML, с сохранением BOM и стиля переводов строк; у ядра — классы изменяемости (применено сразу / после перезапуска).

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import asyncio
import os
import tomllib

from kernel.config import KernelConfigError, CONFIG_CHANGING
from kernel.events import FORM_SYNC, HandlerResult
from kernel.launch_config import LaunchConfiguration
from kernel.modules import (ModuleNotLoadedError, ModuleSettingsError, SettingsChangedError, SettingsStamp, SettingsText,
                            SettingsTextError, SettingsWriteOutcome)
from tests._support import world
from tests._support.frames import as_module
from tests.contract.kernel.modules_manager._support import (ModulesAsyncContractCase, module_state, set_dir,
                                                            writable_set_folder)

KERNEL_SETTINGS_TEXT = '''# настройки ядра стенда
kernel_language = "ru"   # язык
debug = "minimal"
'''


class _TextMixin:
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.folder = writable_set_folder('settings_write')
        world.copy_tree(set_dir('settings_write'), self.folder, dirs_exist_ok=True)
        self.kernel_path = os.path.join(self.folder, 'global_settings.toml')
        world.write_text(self.kernel_path, KERNEL_SETTINGS_TEXT)
        self.kernel = self.make_modules_kernel(launch=LaunchConfiguration(settings_path=self.kernel_path),
                                               kernel_language='ru')
        self.kernel.modules.kernel_load_modules_non_atomic(self.folder, {})
        self.modules = self.kernel.modules
        self.ctx = module_state('settings_writable').CTX
        self.module_path = os.path.join(self.folder, 'settings_writable', 'settings.toml')

    def _text(self, path=None):
        return world.read_text(path or self.module_path)


class ReadSettingsTextTest(_TextMixin, ModulesAsyncContractCase):
    async def test_module_text_is_the_file_as_is_with_a_stamp(self):
        got = await self.modules.kernel_read_settings_text_async('settings_writable')
        self.assertIsInstance(got, SettingsText)
        self.assertEqual(got.target, 'settings_writable')
        self.assertEqual(got.path, self.module_path)
        self.assertEqual(got.text, self._text(), 'текст целиком, с комментариями')
        self.assertIsInstance(got.stamp, SettingsStamp)
        self.assertEqual(got.stamp.size, len(world.read_bytes(self.module_path)))
        self.assertFalse(got.stamp.bom)
        self.assertEqual(got.stamp.newline, '\n')
        self.assertFalse(got.changed_since_start)

    async def test_kernel_text_is_the_global_settings_file(self):
        got = await self.modules.kernel_read_settings_text_async(None)
        self.assertIsNone(got.target)
        self.assertEqual(got.path, self.kernel_path)
        self.assertEqual(got.text, KERNEL_SETTINGS_TEXT)

    async def test_unknown_module_and_kernel_without_a_file_are_refused(self):
        with self.assertRaises(ModuleNotLoadedError):
            await self.modules.kernel_read_settings_text_async('no_such_module_0905')
        self.kernel.shutdown()
        kernel = self.make_modules_kernel()
        with self.assertRaises(ModuleSettingsError):
            await kernel.modules.kernel_read_settings_text_async(None)

    async def test_bom_and_crlf_are_reported_in_the_stamp(self):
        world.write_bytes(self.module_path, b'\xef\xbb\xbf[module]\r\nname = "settings_writable"\r\n[limits]\r\nmax_items = 3\r\n')
        got = await self.modules.kernel_read_settings_text_async('settings_writable')
        self.assertTrue(got.stamp.bom)
        self.assertEqual(got.stamp.newline, '\r\n')
        self.assertFalse(got.text.startswith('﻿'), 'BOM — в штампе, не в тексте')
        self.assertNotIn('\r', got.text, 'переводы строк — в штампе, текст с `\\n`')

    async def test_context_doors_exist(self):
        got = await self.ctx.kernel_read_settings_text_async('settings_writable')
        self.assertEqual(got.text, self._text())


class WriteModuleSettingsTextTest(_TextMixin, ModulesAsyncContractCase):
    NEW_TEXT = '''# переписано целиком
[module]
name = "settings_writable"      # имя

[limits]
max_items = 1992           # новый потолок
ratio = 0.5
label = "demo"
tags = ["a", "b"]

[tool_timeouts]
sleeper = 9
'''

    async def test_whole_text_is_written_and_the_copy_waits_for_the_module(self):
        outcome = await self.modules.kernel_write_settings_text_async('settings_writable', self.NEW_TEXT)
        self.assertIsInstance(outcome, SettingsWriteOutcome)
        self.assertEqual(self._text(), self.NEW_TEXT)
        self.assertEqual(outcome.applied, ())
        self.assertEqual(set(outcome.pending), {'limits.max_items', 'tool_timeouts.sleeper'})
        self.assertEqual(outcome.refused, ())
        self.assertEqual(self.ctx.kernel_get_module_settings_atomic()['limits']['max_items'], 3,
                         'копию ядро само не подменяет: модуль принимает по событию изменения файла (К3)')
        got = await self.modules.kernel_read_settings_text_async('settings_writable')
        self.assertTrue(got.changed_since_start)
        self.assertEqual(got.stamp, outcome.stamp, 'штамп ответа — штамп записанного файла')

    async def test_expect_refuses_a_changed_file_and_accepts_a_fresh_stamp(self):
        before = await self.modules.kernel_read_settings_text_async('settings_writable')
        world.write_text(self.module_path, self._text() + '\n# правка руками\n')
        with self.assertRaises(SettingsChangedError) as caught:
            await self.modules.kernel_write_settings_text_async('settings_writable', self.NEW_TEXT,
                                                                expect=before.stamp)
        self.assertIsInstance(caught.exception.current, SettingsStamp)
        self.assertNotEqual(caught.exception.current, before.stamp)
        self.assertIn('# правка руками', self._text(), 'файл не тронут')
        fresh = await self.modules.kernel_read_settings_text_async('settings_writable')
        await self.modules.kernel_write_settings_text_async('settings_writable', self.NEW_TEXT, expect=fresh.stamp)
        self.assertEqual(self._text(), self.NEW_TEXT)

    async def test_broken_toml_is_refused_with_the_line_and_the_file_is_untouched(self):
        before = self._text()
        with self.assertRaises(SettingsTextError) as caught:
            await self.modules.kernel_write_settings_text_async('settings_writable', '[limits]\nmax_items = \n')
        self.assertEqual(caught.exception.line, 2)
        self.assertEqual(self._text(), before)
        with self.assertRaises(TypeError):
            await self.modules.kernel_write_settings_text_async('settings_writable', b'bytes')

    async def test_module_section_is_not_rewritable_but_tool_timeouts_are(self):
        before = self._text()
        with self.assertRaises(ModuleSettingsError):
            await self.modules.kernel_write_settings_text_async(
                'settings_writable', before.replace('name = "settings_writable"', 'name = "other"'))
        self.assertEqual(self._text(), before)
        with self.assertRaises(ModuleSettingsError):
            await self.modules.kernel_write_settings_text_async('settings_writable', '[limits]\nmax_items = 1\n')
        self.assertEqual(self._text(), before, 'без секции [module] — тоже отказ')
        await self.modules.kernel_write_settings_text_async('settings_writable', before.replace('sleeper = 7', 'sleeper = 9'))
        self.assertEqual(tomllib.loads(self._text())['tool_timeouts']['sleeper'], 9)

    async def test_bom_and_newline_style_of_the_file_are_kept(self):
        world.write_bytes(self.module_path, b'\xef\xbb\xbf[module]\r\nname = "settings_writable"\r\n[limits]\r\nmax_items = 3\r\n')
        got = await self.modules.kernel_read_settings_text_async('settings_writable')
        await self.modules.kernel_write_settings_text_async('settings_writable', got.text.replace('3', '5'),
                                                            expect=got.stamp)
        data = world.read_bytes(self.module_path)
        self.assertTrue(data.startswith(b'\xef\xbb\xbf'))
        self.assertIn(b'max_items = 5\r\n', data)
        self.assertEqual(data.count(b'\n'), data.count(b'\r\n'), 'одиночных `\\n` нет')

    async def test_two_writes_are_serialized_and_the_file_stays_valid(self):
        a = self.NEW_TEXT
        b = self.NEW_TEXT.replace('1992', '905')
        await asyncio.gather(self.modules.kernel_write_settings_text_async('settings_writable', a),
                             self.modules.kernel_write_settings_text_async('settings_writable', b))
        self.assertIn(self._text(), (a, b))
        parsed = tomllib.loads(self._text())
        self.assertIn(parsed['limits']['max_items'], (1992, 905), 'в файле — одна из двух записей целиком')

    async def test_context_door_writes_too(self):
        await self.ctx.kernel_write_settings_text_async('settings_writable', self.NEW_TEXT)
        self.assertEqual(self._text(), self.NEW_TEXT)


class WriteKernelSettingsTextTest(_TextMixin, ModulesAsyncContractCase):
    async def test_live_applies_now_restart_and_fixed_wait_for_restart(self):
        text = KERNEL_SETTINGS_TEXT.replace('"minimal"', '"verbose"').replace('"ru"', '"en"') + 'lock_quantum = 0.05\n'
        outcome = await self.modules.kernel_write_settings_text_async(None, text)
        self.assertEqual(outcome.applied, ('debug',))
        self.assertEqual(set(outcome.pending), {'kernel_language', 'lock_quantum'})
        self.assertEqual(outcome.refused, ())
        self.assertEqual(self.kernel.settings.debug, 'verbose', 'live — применено сразу')
        self.assertEqual(self.kernel.settings.kernel_language, 'ru', 'restart — после перезапуска')
        self.assertEqual(self.kernel.config.kernel_config_pending_atomic(), {'kernel_language': 'en'})
        self.assertEqual(self._text(self.kernel_path), text)
        got = await self.modules.kernel_read_settings_text_async(None)
        self.assertTrue(got.changed_since_start)

    async def test_unknown_or_invalid_values_refuse_the_whole_write(self):
        before = self._text(self.kernel_path)
        with self.assertRaises(KernelConfigError):
            await self.modules.kernel_write_settings_text_async(None, KERNEL_SETTINGS_TEXT + 'no_such_setting = 1\n')
        with self.assertRaises(KernelConfigError):
            await self.modules.kernel_write_settings_text_async(None, KERNEL_SETTINGS_TEXT + 'lock_quantum = -1\n')
        self.assertEqual(self._text(self.kernel_path), before)

    async def test_veto_refuses_the_write(self):
        before = self._text(self.kernel_path)
        with as_module('security'):
            self.kernel.events.kernel_subscribe_atomic(CONFIG_CHANGING, lambda payload: HandlerResult.veto('нельзя'),
                                                       FORM_SYNC)
        with self.assertRaises(KernelConfigError):
            await self.modules.kernel_write_settings_text_async(None, KERNEL_SETTINGS_TEXT.replace('"minimal"', '"off"'))
        self.assertEqual(self._text(self.kernel_path), before)
        self.assertEqual(self.kernel.settings.debug, 'minimal')

    async def test_unchanged_text_is_a_plain_rewrite(self):
        outcome = await self.modules.kernel_write_settings_text_async(None, KERNEL_SETTINGS_TEXT + '# ещё комментарий\n')
        self.assertEqual((outcome.applied, outcome.pending, outcome.refused), ((), (), ()))
        self.assertIn('# ещё комментарий', self._text(self.kernel_path))
