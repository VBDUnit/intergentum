# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля gui, часть «модуль»: загрузка после транспорта, настройки по умолчанию и их диапазоны, свой акт,
выгрузка без автоснятий, тишина."""
import importlib

from kernel.acts import SYNC
from kernel.modules import STATE_LOADED
from tests._support.frames import as_module
from tests.stand.gui._support import MODULE, NET, GuiStandCase


class ModuleLifecycleTest(GuiStandCase):
    async def test_loaded_after_transport_critical_and_silent(self):
        modules = self.kernel.modules
        info = modules.kernel_get_module_info_atomic(MODULE)
        self.assertEqual((info.state, info.critical, tuple(info.requires_modules)), (STATE_LOADED, True, (NET,)))
        names = modules.kernel_get_module_names_atomic()
        self.assertLess(names.index(NET), names.index(MODULE), 'транспорт грузится раньше интерфейса')
        self.assert_no_warnings(self.kernel)

    async def test_settings_defaults_match_table(self):
        state = importlib.import_module('modules.gui.state')
        settings = state.SETTINGS
        self.assertEqual((settings.server.bind, settings.server.port, settings.server.open_browser),
                         ('127.0.0.1', 8080, True))
        self.assertEqual(settings.server.users, [])
        self.assertEqual((settings.stream.fps, settings.stream.ring_size, settings.stream.session_buffer_max,
                          settings.stream.write_timeout_s), (10, 512, 8 * 1024 * 1024, 5))
        self.assertEqual((settings.limits.command_body_max, settings.limits.chunk_upload_max),
                         (1024 * 1024, 64 * 1024 * 1024))
        self.assertEqual((settings.feed.keep_last, settings.menu.state_timeout_s, settings.create_agent.empty_max),
                         (200, 3, 3))
        self.assertEqual((settings.nodes.agent_w, settings.nodes.agent_h, settings.nodes.tool_w, settings.nodes.tool_h),
                         (336, 485, 220, 293))
        self.assertTrue(settings.operator.allow_meta_edit)
        schema = importlib.import_module('modules.gui.schema')
        self.assertEqual(settings.create_agent.empty_task, schema.EMPTY_TASK, 'файл и схема — одно умолчание')

    async def test_empty_task_renders_by_kernel_language(self):
        """Шаблон выбирает язык условием по глобальной `kernel_language` — рендер обязан подставлять глобальные (без
        этого условие всегда ложно и приветствие всегда английское: найдено вживую 30.10). Русская ветка — той же
        настройкой с глобальной-пробником (язык ядра стенда — английский)."""
        settings = importlib.import_module('modules.gui.state').SETTINGS
        options = importlib.import_module('modules.gui.server.actions').EMPTY_TASK_RENDER
        template = settings.create_agent.empty_task
        russian, english = {'Привет!', 'Ку!', 'Как дела?'}, {'Hi!', 'Hey!', 'How are you?'}
        with as_module(MODULE):
            text = self.kernel.kernel_try_render_text_non_atomic(template, None, options)
        self.assertIn(text, russian if self.kernel.language == 'ru' else english)
        for value, variants in (('ru', russian), ('en', english), ('es', english)):
            with as_module('tester'):
                self.kernel.globals.kernel_global_set_atomic('language_probe', value)
            probe = template.replace('global.kernel_language', 'global.language_probe')
            with as_module(MODULE):
                seen = {self.kernel.kernel_try_render_text_non_atomic(probe, None, options) for _ in range(12)}
            self.assertTrue(seen <= variants, f'{value}: {seen}')

    async def test_ranges_refuse_out_of_table(self):
        schema = importlib.import_module('modules.gui.schema')
        good = schema.GuiSettings()
        self.assertIs(schema.check(good), good)
        for change, needle in ((lambda s: setattr(s.server, 'port', 0), 'port'),
                               (lambda s: setattr(s.stream, 'fps', 50), 'fps'),
                               (lambda s: setattr(s.server, 'tls_cert', 'a.pem'), 'парой'),
                               (lambda s: s.server.users.extend([schema.UserSettings('a', 't'),
                                                                 schema.UserSettings('a', 'u')]), 'повторяется'),
                               (lambda s: s.server.users.append(schema.UserSettings('a', '')), 'токен')):
            settings = schema.GuiSettings()
            change(settings)
            with self.subTest(needle), self.assertRaisesRegex(ValueError, needle):
                schema.check(settings)

    async def test_browser_act_registered(self):
        with as_module(MODULE):
            act = self.kernel.acts.kernel_get_act_atomic('gui.browser.open')
        self.assertEqual((act.sync, tuple(act.categories)), (SYNC, ('local', 'process')))

    async def test_unload_leaves_no_registrations_behind(self):
        await self.kernel.kernel_shutdown_async(0)
        self.assertEqual(self.notifications(self.kernel, code='modules.registration_auto_removed'), ())
        self.assertEqual(self.notifications(self.kernel, code='modules.journal_gap'), ())
