# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модуль поиска целиком на стенде (навык modules §13): загрузился — регистрации в реестрах; выгрузился — ни одной
своей регистрации и ни одного предупреждения об автоснятии; состояния в снимке нет; настройки поставки проходят схему.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import importlib

from kernel.modules.model import FUNCTION_ASYNC, FUNCTION_ATOMIC
from tests._support.frames import as_module
from tests.stand.search._support import MODULE, SearchStandCase


class ModuleStand(SearchStandCase):
    async def test_registrations(self):
        self.assertTrue(self.kernel.tools.kernel_tool_exists_atomic('web_search'))
        functions = {info.name: info.function_class
                     for info in self.kernel.modules.kernel_get_module_public_functions_atomic(MODULE)}
        self.assertEqual(functions, {'search_web': FUNCTION_ASYNC, 'search_list_providers': FUNCTION_ATOMIC})
        self.assert_no_warnings(self.kernel, allowed=('search.provider_invalid',))

    async def test_tool_passport(self):
        """Карточка тула по канону §7 и ТЗ §1.5: внешний, метки потоков, шаблон сжатия, `attachments` — чанки,
        умолчание провайдера — из настроек, таймаут — по приложению."""
        info = self.kernel.tools.kernel_get_tool_info_atomic('web_search')
        meta = dict(info.meta)
        self.assertTrue(info.external)
        self.assertEqual(tuple(meta['auto_export_mark']), ('web_search',))
        self.assertEqual(tuple(meta['auto_import_mark']), ('web_search',))
        self.assertEqual(meta['compress.result_prompt'], 'Результаты поиска по запросу: {{query}}. Оставь пункты, '
                                                         'релевантные запросу, с адресами; остальное убери')
        arguments = {argument.name: argument for argument in info.arguments}
        self.assertEqual(list(arguments), ['query', 'attachments', 'max_results', 'provider', 'fetch_previews', 'lang'])
        self.assertEqual(arguments['attachments'].kind, 'chunks')
        self.assertFalse(arguments['query'].optional)
        self.assertEqual(arguments['provider'].default, 'duckduckgo')
        self.assertEqual(info.default_timeout, 600)
        for language in ('ru', 'en'):
            self.assertTrue(info.describe(language))

    async def test_unload_leaves_nothing(self):
        await self.kernel.kernel_shutdown_async(0)
        self.assertEqual(self.notifications(self.kernel, code='modules.registration_auto_removed'), ())
        self.assertEqual(self.notifications(self.kernel, code='modules.journal_gap'), ())

    async def test_no_state_in_snapshots(self):
        main = importlib.import_module(f'modules.{MODULE}.main')
        self.assertIsNone(main.get_i_state(None, None, ()))
        self.assertIsNone(main.get_p_state(None, None, (), None, ()))
        self.assertIsNone(main.restore_state(None, None, (), None))
        self.assertIsNone(main.get_tool_i_state(None, None, None))
        self.assertIsNone(main.get_tool_p_state(None, None, None, None, ()))

    async def test_settings_defaults_and_bounds(self):
        schema = importlib.import_module(f'modules.{MODULE}.schema')
        settings = self.state.SETTINGS
        self.assertEqual(settings.search.default_provider, 'duckduckgo')
        self.assertEqual(settings.search.provider_timeout_s, 30)
        self.assertEqual(settings.search.max_results_cap, 50)
        self.assertEqual(settings.limits.preview_max_bytes, 1048576)
        self.assertEqual(settings.limits.query_max_chars, 4096)
        self.assertEqual(settings.http.max_redirects, 5)
        self.assertNotIn('@', settings.http.user_agent)          # нейтральное имя клиента, не адрес почты
        self.assertEqual(settings.providers['duckduckgo']['endpoint'], 'https://html.duckduckgo.com/html/')
        defaults = schema.SearchSettings()
        self.assertEqual((defaults.search, defaults.limits, defaults.http),
                         (settings.search, settings.limits, settings.http))
        broken = schema.SearchSettings()
        broken.search.provider_timeout_s = 0
        with self.assertRaises(ValueError):
            schema.check(broken)

    async def test_restart_body_repeats_the_call(self):
        """Снапшот-контракт тула — рестарт: тело воскрешения зовёт тот же тул с аргументами из записи."""
        snapshot = importlib.import_module(f'modules.{MODULE}.snapshot')

        class Activity:
            tool_name = 'web_search'
            arguments = (('query', 'q'), ('provider', 'wiki_two: wiki'))

        message = await snapshot.restart_body(Activity())()
        self.assertIn('https://wiki-two.local/1', self.text_of(message))


class SettingsMarkupStand(SearchStandCase):
    async def test_every_setting_has_titles_and_defaults_match(self):
        """Разметка `#@` (навык modules §7): у каждого ключа — заголовок на ru и en, `#@ default` равен значению
        поставки; ни одного слайдера (`min` + `max`) — все числа вводятся точно."""
        with as_module('tester'):
            settings = await self.kernel.modules.kernel_read_settings_async(MODULE)
        # Ключи внутри встроенной таблицы (регионы по языку) — значения одного ключа, своей разметки у них нет.
        nodes = [node for node in settings.nodes()
                 if node.path[0] in ('search', 'limits', 'http', 'providers') and len(node.path) <= 3]
        self.assertGreaterEqual(len(nodes), 8)
        for node in nodes:
            markup = dict(node.markup)
            title = dict(markup.get('title') or {})
            self.assertEqual(set(title), {'ru', 'en'}, node.path)
            self.assertEqual(markup.get('default'), node.default, node.path)
            self.assertFalse('min' in markup and 'max' in markup, node.path)
        header = dict(settings.header)
        self.assertEqual(set(dict(header['title'])), {'ru', 'en'})
