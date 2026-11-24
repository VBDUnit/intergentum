# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модуль на стенде (навык modules §13): регистрации по арх §7 и их снятие; снапшот-контракт — рестарт; деградация по
поставщикам (арх §3): нет модулей скачивания и поиска — их источники уходят плашкой «… недоступны», остальные
работают.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import dataclasses
import importlib
import inspect

from tests.stand.universal_access._support import BARE, AccessStandCase

FAILED = 'universal_access.source_failed'


class Registrations(AccessStandCase):
    async def test_open_and_fetch_in_group_web(self):
        for name in ('open', 'fetch'):
            with self.subTest(tool=name):
                info = self.kernel.tools.kernel_get_tool_info_atomic(name)
                meta = dict(info.meta)
                self.assertEqual((info.group, info.external, info.required, info.default_timeout),
                                 ('web', True, False, 600))
                self.assertIn('{{sources', meta['compress.result_prompt'])
                self.assertIn('{{context|', meta['compress.result_prompt'])
                arguments = ['sources', 'max_tokens_total', 'max_tokens_each', 'max_bytes_each',
                             'max_bytes_total', 'context', 'multimodal', 'language']
                if name == 'open':
                    arguments += ['path', 'source_sections', 'extensions', 'max_unpacked_bytes']
                self.assertEqual([argument.name for argument in info.arguments], arguments)
        self.assertIn('штампы недоверия', dict(self.kernel.tools.kernel_get_tool_info_atomic('fetch').meta)[
            'compress.result_prompt'])
        self.assertEqual(self.kernel.tools.kernel_get_tool_info_atomic('web_search').group, 'web')

    async def test_unload_leaves_nothing_to_the_kernel(self):
        await self.kernel.kernel_shutdown_async(0)
        auto = [n for n in self.notifications(self.kernel, 'modules.registration_auto_removed')
                if 'universal_access' in str(n.payload)]
        self.assertEqual(auto, [])

    async def test_settings_physics(self):
        schema = importlib.import_module('modules.universal_access.schema')
        settings = schema.AccessSettings()
        self.assertIs(schema.check(settings), settings)
        for change in ({'limits': dataclasses.replace(settings.limits, max_parallel_sources=0)},
                       {'limits': dataclasses.replace(settings.limits, source_max_chars=8)},
                       {'multimodal': dataclasses.replace(settings.multimodal, max_image_mpix=0.0)},
                       {'stamps': dataclasses.replace(settings.stamps, untrusted_prefix=' ')}):
            with self.assertRaises(ValueError):
                schema.check(dataclasses.replace(settings, **change))

    async def test_snapshot_triple_and_restart(self):
        main = importlib.import_module('modules.universal_access.main')
        self.assertIsNone(main.get_i_state(None, None, lambda: ()))
        self.assertIsNone(main.get_p_state(None, None, lambda: (), None, ()))
        self.assertIsNone(main.restore_state(None, None, (), None))
        self.assertIsNone(main.get_tool_i_state(None, None, None))
        self.assertIsNone(main.get_tool_p_state(None, None, None, None, ()))

        class Record:
            tool_name = 'fetch'
            arguments = (('sources', 'again.txt'),)
        body = main.restore_tool_state(None, Record(), None, (), None)
        self.assertTrue(inspect.iscoroutinefunction(body), 'РЕСТАРТ: тело того же тула с аргументами записи')


class NoSuppliers(AccessStandCase):
    COPIES = BARE

    async def test_missing_suppliers_degrade_per_source(self):
        self.write(b'local body', 'local.txt')
        answer = await self.open(self.agent(), 'local.txt; https://example.test/x; how to cook pasta')
        self.assertEqual(answer.meta['import'], 'file;url;web_search')
        self.assertIn('local body', answer.text)
        self.assertIn('network sources are not available: there is no tool download_inline', answer.text)
        self.assertIn('search queries are not available: there is no tool web_search', answer.text)
        self.assertEqual(sorted(n.payload['kind'] for n in self.codes(FAILED)), ['url', 'web_search'])
        self.assert_no_warnings(self.kernel, allowed=(FAILED,))
