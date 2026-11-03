# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Перечень провайдеров (арх search §4, справблок §2; ТЗ §1.3): собран по «все модули загружены» из `providers/`
модуля и `.search/` загруженных модулей; битые файлы — предупреждение и пропуск; совпадение имён — «модуль: имя».

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
from tests.stand.search._support import SearchStandCase


class RegistryStand(SearchStandCase):
    async def test_listing_order_and_sources(self):
        listing = self.providers()
        names = [name for name, _module, _path in listing]
        self.assertEqual(names[0], 'duckduckgo')                     # свои стоковые — первыми
        self.assertEqual(listing[0][1], 'search')
        self.assertTrue(listing[0][2].endswith('providers/duckduckgo.py'))
        self.assertIn('slow', names)
        self.assertNotIn('_helper', names)                           # служебный файл — не провайдер
        self.assertNotIn('broken', names)
        self.assertNotIn('crashing', names)

    async def test_invalid_files_warn_and_are_skipped(self):
        invalid = {n.payload['file']: n.payload for n in self.notifications(self.kernel, code='search.provider_invalid')}
        self.assertEqual(set(invalid), {'broken.py', 'crashing.py'})
        self.assertIn('async def search', invalid['broken.py']['reason'])
        self.assertIn('RuntimeError', invalid['crashing.py']['reason'])
        self.assertEqual(invalid['broken.py']['module'], 'wiki_one')
        self.assert_no_warnings(self.kernel, allowed=('search.provider_invalid',))

    async def test_name_collision_is_qualified(self):
        names = [name for name, _module, _path in self.providers()]
        self.assertIn('wiki_one: wiki', names)
        self.assertIn('wiki_two: wiki', names)
        self.assertNotIn('wiki', names)
        collisions = self.notifications(self.kernel, code='search.name_collision')
        self.assertEqual(len(collisions), 1)
        self.assertEqual(collisions[0].severity, 'INFO')
        self.assertEqual(collisions[0].payload, {'name': 'wiki', 'modules': ['wiki_one', 'wiki_two']})

    async def test_qualified_name_finds_each_provider(self):
        one = await self.search('x', 'wiki_one: wiki')
        two = await self.search('x', 'WIKI_TWO:wiki')                # регистр и пробел у двоеточия — не важны
        self.assertTrue(one[0]['url'].startswith('https://wiki-one.local/'))
        self.assertEqual(two[0]['url'], 'https://wiki-two.local/1')

    async def test_bare_name_in_collision_is_ambiguous(self):
        with self.assertRaises(LookupError) as caught:
            await self.search('x', 'wiki')
        self.assertEqual(caught.exception.key, 'provider_ambiguous')
        self.assertIn('wiki_one: wiki', caught.exception.values['names'])

    async def test_unknown_provider_lists_available(self):
        with self.assertRaises(LookupError) as caught:
            await self.search('x', 'altavista')
        self.assertEqual(caught.exception.key, 'provider_not_found')
        self.assertIn('duckduckgo', caught.exception.values['names'])

    async def test_unqualified_name_also_takes_module_form(self):
        self.page('ddg_empty.html')
        self.assertEqual(await self.search('qwzxjvbnmkl', 'search: duckduckgo'), [])
