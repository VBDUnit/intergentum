# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля скачивания, общее (навык modules §13): загрузился — восемь тулов группы `network`, внешние, с метками
потоков и без `compress.result_prompt`, умолчания аргументов — из настроек; выгрузился — без автоснятия ядром; физика
настроек; разбор адресов и имён файлов (`urls.py`); тройка снимков — `None` и тело воскрешения.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import dataclasses
import importlib

from tests.stand.download._support import DownloadStandCase

TOOLS = ('download', 'download_async', 'download_inline', 'get_info', 'get_size', 'get_type', 'get_creation_date',
         'get_change_date', 'get_hash')


class ModuleTest(DownloadStandCase):
    async def test_tools_are_registered_by_the_canon(self):
        for name in TOOLS:
            info = self.kernel.tools.kernel_get_tool_info_atomic(name)
            meta = dict(info.meta)
            self.assertEqual(info.group, 'network', name)
            self.assertTrue(info.external, name)
            self.assertFalse(info.required, name)
            self.assertEqual(tuple(meta['auto_export_mark']), ('url',), name)
            self.assertEqual(tuple(meta['auto_import_mark']), ('network',), name)
            self.assertNotIn('compress.result_prompt', meta, name)
            self.assertIn('ru', info.description)
            self.assertIn('en', info.description)
        defaults = {argument.name: argument.default
                    for argument in self.kernel.tools.kernel_get_tool_info_atomic('download_inline').arguments}
        self.assertEqual(defaults['compress'], 'true')
        self.assertEqual(defaults['max_bytes'], str(31457280))
        self.assertEqual(self.kernel.tools.kernel_get_tool_info_atomic('download').default_timeout, 86400)
        self.assertEqual(self.kernel.tools.kernel_get_tool_info_atomic('get_info').default_timeout, 300)

    async def test_unload_leaves_nothing_to_the_kernel(self):
        await self.kernel.kernel_shutdown_async(0)
        auto = [n for n in self.notifications(self.kernel, 'modules.registration_auto_removed')
                if 'download' in str(n.payload)]
        self.assertEqual(auto, [])

    async def test_settings_physics(self):
        schema = importlib.import_module('modules.download.schema')
        # профили браузера и поставщики защиты — данные поставки settings.toml; прогресс стенд ускорил — вернуть умолчание
        settings = dataclasses.replace(self.state.SETTINGS, progress=schema.ProgressSettings())
        self.assertIs(schema.check(settings), settings)
        windows = settings.browser.profiles['chrome_windows']
        for change in ({'inline': dataclasses.replace(settings.inline, flush_bytes=100)},
                       {'inline': dataclasses.replace(settings.inline, compress='maybe')},
                       {'behavior': dataclasses.replace(settings.behavior, replace_policy='never')},
                       {'progress': dataclasses.replace(settings.progress, min_percent=0)},
                       {'browser': dataclasses.replace(settings.browser, profiles={})},
                       {'browser': dataclasses.replace(settings.browser, profile='firefox')},
                       {'browser': dataclasses.replace(settings.browser, profiles={
                           **settings.browser.profiles,
                           'chrome_windows': dataclasses.replace(windows, headers=[['X-Bad', '{nope}']])})},
                       {'cookies': dataclasses.replace(settings.cookies, max_total=0)}):
            with self.assertRaises(ValueError):
                schema.check(dataclasses.replace(settings, **change))

    async def test_snapshot_triple(self):
        main = importlib.import_module('modules.download.main')
        self.assertIsNone(main.get_i_state(None, None, lambda: ()))
        self.assertIsNone(main.get_p_state(None, None, lambda: (), None, ()))
        self.assertIsNone(main.restore_state(None, None, (), None))
        self.assertIsNone(main.get_tool_i_state(None, None, None))
        self.assertIsNone(main.get_tool_p_state(None, None, None, None, ()))


class UrlsTest(DownloadStandCase):
    async def test_split_resolve_and_names(self):
        urls = importlib.import_module('modules.download.urls')
        self.assertEqual(urls.split('HTTPS://h.test:8080/a/b?x=1#frag'), ('https', 'h.test:8080', '/a/b', 'x=1'))
        self.assertEqual(urls.split('http://h.test'), ('http', 'h.test', '/', ''))
        base = 'https://h.test/a/b/c?q=1'
        self.assertEqual(urls.resolve(base, 'https://o.test/x'), 'https://o.test/x')
        self.assertEqual(urls.resolve(base, '//o.test/x'), 'https://o.test/x')
        self.assertEqual(urls.resolve(base, '/root'), 'https://h.test/root')
        self.assertEqual(urls.resolve(base, 'd'), 'https://h.test/a/b/d')
        self.assertEqual(urls.resolve(base, '../d?z=2'), 'https://h.test/a/d?z=2')
        self.assertEqual(urls.resolve(base, '?only'), 'https://h.test/a/b/c?only')
        self.assertTrue(urls.is_web('http://h.test/x'))
        for bad in ('ftp://h/x', 'https://', 'https:///x', 'https://h.test/a b', 'h.test/x'):
            self.assertFalse(urls.is_web(bad), bad)
        self.assertEqual(urls.unquote('a%20b%D0%AF'), 'a bЯ')
        self.assertEqual(urls.name_from('https://h.test/dir/file%20name.tar.gz?x'), 'file name.tar.gz')
        self.assertIsNone(urls.name_from('https://h.test/'))
        self.assertEqual(urls.clean_name('../../etc/passwd'), 'passwd')
        self.assertEqual(urls.clean_name('a:b*c?.txt'), 'a_b_c_.txt')
        self.assertIsNone(urls.clean_name('..'))
        long_name = 'x' * 400 + '.pdf'
        self.assertTrue(urls.clean_name(long_name).endswith('.pdf'))
        self.assertLessEqual(len(urls.clean_name(long_name)), 255)
        self.assertEqual(urls.extension_of('https://h.test/a/page.HTML'), 'html')
