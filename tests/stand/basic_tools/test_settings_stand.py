# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд базовых тулов, часть «настройки и заглушки» (ТЗ 2.6 часть II §1, §2.10, §2.12, §5): `change_language`
через ручку ядра; `read_settings` — текст как есть со штампом; `write_settings` со штампом чтения, устаревший штамп,
битый TOML, неизвестный адресат; `run_in_background` — заглушка с исходом «ошибка»; `tool_room` — комната с
корнем-тулом из следующего вызова."""
import os

from tests.stand.basic_tools._support import MODULE, OUTCOME_ERROR, BasicToolsStandCase, settings_path


class SettingsToolsTest(BasicToolsStandCase):
    async def test_change_language_goes_through_the_kernel_handle(self):
        refused = await self.ok(self.root, 'change_language', (('language', 'klingon'),))
        self.assertIn('refused', refused)
        accepted = await self.ok(self.root, 'change_language', (('language', 'ru'),))
        self.assertIn('after restart', accepted)
        self.assertEqual(self.kernel.config.kernel_config_pending_atomic().get('kernel_language'), 'ru')

    async def test_read_and_write_settings_of_a_module_with_the_stamp(self):
        text = await self.ok(self.root, 'read_settings', (('target', MODULE),))
        self.assertIn('[protected]', text)
        self.assertIn('stamp:', text)
        self.assertNotIn('changed after the system started', text)
        stamp = [line for line in text.splitlines() if line.startswith('stamp:')][0].split(':', 1)[1].strip()
        body = text.split('\n---\n', 1)[0]
        new = body.replace('progress_interval_sec = 10', 'progress_interval_sec = 19')
        self.assertNotEqual(new, body)
        written = await self.ok(self.root, 'write_settings', (('target', MODULE), ('content', new), ('expect', stamp)))
        self.assertIn('written', written)
        self.assertIn('wait.progress_interval_sec', written)
        again = await self.ok(self.root, 'read_settings', (('target', MODULE),))
        self.assertIn('progress_interval_sec = 19', again)
        self.assertIn('changed after the system started', again)

    async def test_stale_stamp_bad_toml_and_unknown_target_are_refused(self):
        text = await self.ok(self.root, 'read_settings', (('target', MODULE),))
        stamp = [line for line in text.splitlines() if line.startswith('stamp:')][0].split(':', 1)[1].strip()
        body = text.split('\n---\n', 1)[0]
        with open(settings_path(), 'a', encoding='utf-8') as stream:
            stream.write('\n# touched by the operator\n')
        stale = await self.ok(self.root, 'write_settings', (('target', MODULE), ('content', body), ('expect', stamp)))
        self.assertIn('changed since it was read', stale)
        with open(settings_path(), encoding='utf-8') as stream:
            self.assertIn('touched by the operator', stream.read(), 'файл цел')
        broken = await self.ok(self.root, 'write_settings', (('target', MODULE), ('content', body + '\n[[[')))
        self.assertIn('not TOML', broken)
        unknown = await self.ok(self.root, 'read_settings', (('target', 'no_such_module'),))
        self.assertIn('refused', unknown)
        kernel = await self.ok(self.root, 'read_settings', (('target', 'kernel'),))
        self.assertIn('refused', kernel, 'у ядра стенда нет файла настроек — честный отказ')
        self.assertTrue(os.path.exists(settings_path()))


class RunInBackgroundTest(BasicToolsStandCase):
    """Исключение тела — ошибка этого вызова, не останов системы, и у критического модуля (вердикт 19.10)."""

    async def test_stub_raises_not_implemented(self):
        outcome = await self.call(self.root, 'run_in_background')
        self.assertEqual(outcome.outcome, OUTCOME_ERROR)
        self.assertIn('NotImplementedError', outcome.error_text)
        self.assertIn('roles', outcome.error_text)


class ToolRoomTest(BasicToolsStandCase):
    async def test_tool_room_creates_a_room_whose_root_is_the_wrapped_tool(self):
        from kernel.entities.activity import ToolLaunchParams
        room_id = self.start(self.root, 'tool_room', (('tool', ToolLaunchParams('instant', (('answer', 'inside'),))),))
        info = self.acts.kernel_get_activity_info_atomic(room_id)
        self.assertEqual((info.kind, info.tool_name, info.tool_owner, info.isolation), ('room', 'tool_room', MODULE, 'local'))
        await self.wait_gone(self.kernel, room_id)
        self.assertIn('inside', self._last[room_id] and self.text_of(self._last[room_id]))
