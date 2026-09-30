# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.10 §3 п.12: язык системы (приложение §7): настройка `kernel_language` (`ru`/`en`/`auto`), акт
`sys.locale`, глобальная переменная `kernel_language`, служебные тексты ядра в лентах на языке системы, умолчания
языка у функций движка правил."""
from kernel.language import SUPPORTED_LANGUAGES, resolve_language
from kernel.rules import CheckContext
from tests.contract.kernel.tools_manager._support import keep, A, TOOL_FINISHED, ToolsAsyncContractCase, ToolsContractCase


class LanguageSettingTest(ToolsContractCase):
    def test_explicit_language_is_the_system_language_and_a_kernel_global(self):
        for language in ('ru', 'en'):
            with self.subTest(language=language):
                kernel = self.make_tools_kernel(kernel_language=language)
                self.assertEqual(kernel.language, language)
                self.assertEqual(kernel.globals.kernel_global_get_atomic('kernel_language'), language)
                with self.assertRaises(AttributeError):
                    kernel.language = 'ru'
                kernel.shutdown()

    def test_auto_resolves_through_the_locale_act_with_english_fallback(self):
        self.assertEqual(SUPPORTED_LANGUAGES, ('ru', 'en'))
        self.assertEqual(resolve_language('auto', 'ru_RU.UTF-8'), 'ru')
        self.assertEqual(resolve_language('auto', 'Russian_Russia.1251'), 'ru')
        self.assertEqual(resolve_language('auto', 'en_US'), 'en')
        self.assertEqual(resolve_language('auto', 'de_DE'), 'en')
        self.assertEqual(resolve_language('auto', None), 'en')
        self.assertEqual(resolve_language('ru', 'en_US'), 'ru')
        kernel = self.make_tools_kernel(kernel_language='auto')
        self.assertIn(kernel.language, SUPPORTED_LANGUAGES)
        self.assertEqual(kernel.globals.kernel_global_get_atomic('kernel_language'), kernel.language)
        locale_text = kernel.acts.kernel_get_act_atomic('sys.locale').run().value
        self.assertTrue(locale_text is None or isinstance(locale_text, str))

    def test_invalid_setting_is_refused(self):
        from kernel.settings import KernelSettings
        with self.assertRaises(ValueError):
            KernelSettings(kernel_language='fr')

    def test_rules_engine_defaults_to_the_system_language(self):
        kernel = self.make_tools_kernel(kernel_language='ru')
        tree = kernel.rules.kernel_parse_assertion_tree_non_atomic({'assert': 'str.starts_with', 'prefix': '/srv'},
                                                                   format='structure')
        self.assertEqual(tree.prose(), tree.prose('ru'))
        self.assertNotEqual(tree.prose(), tree.prose('en'))
        self.assertEqual(CheckContext().language, None, 'не задан — движок берёт язык системы')
        reason = tree.check('/tmp/x', CheckContext())
        self.assertIsNot(reason, True)
        self.assertEqual(str(reason), str(tree.check('/tmp/x', CheckContext(language='ru'))))


class FeedTextsLanguageTest(ToolsAsyncContractCase):
    async def test_first_message_error_and_timeout_texts_follow_the_system_language(self):
        for language, header, error_word in (('ru', '# тул', 'ошибка'), ('en', '# tool', 'error')):
            with self.subTest(language=language):
                kernel = self.make_tools_kernel(kernel_language=language)
                room_id, root = self.room(kernel)

                async def broken(path):
                    raise ValueError('boom')

                self.register(kernel, 'broken', broken, (A('path'),))
                texts = {}
                self.subscribe(kernel, TOOL_FINISHED, lambda p: keep(texts, 'feed', self.texts(kernel, p.activity_id)))
                await self.run_tool(kernel, root, 'broken', (('path', '/a'),))
                self.assertTrue(texts['feed'][0].casefold().startswith(header))
                self.assertIn(error_word, texts['feed'][-1].casefold())
                kernel.shutdown()
