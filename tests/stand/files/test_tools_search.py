# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд `search_files` (арх §7): имена и содержимое в режимах text и glob, потолки, похожие имена; regex без
модуля TyphonLight — честный отказ (стенд грузит только модуль файлов).

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
from tests.stand.files.test_tools_reading import ToolsCase


class SearchTest(ToolsCase):
    def tree(self):
        self.put('src/main.py', 'import os\nprint("hello")\n# TODO: fix\n')
        self.put('src/util/helpers.py', 'def helper():\n    return 42  # todo later\n')
        self.put('docs/readme.md', 'Hello world\n')
        self.put('docs/image.png', b'\x89PNG\r\n\x1a\n\x00\x00TODO')

    async def test_name_search_default_is_first_hit(self):
        self.tree()
        answer = await self.call('search_files', query='helpers', path=self.rel())
        self.assertTrue(answer.endswith('src/util/helpers.py'), answer)
        cut = await self.call('search_files', query='.py', path=self.rel())
        self.assertIn('max_results', cut)
        many = await self.call('search_files', query='.py', path=self.rel(), max_results='10')
        self.assertIn('main.py', many)
        self.assertIn('helpers.py', many)
        dirs = await self.call('search_files', query='util', path=self.rel(), check_files='false', max_results='5')
        self.assertIn('util/', dirs)

    async def test_glob_names(self):
        self.tree()
        answer = await self.call('search_files', query='*.md', mode='glob', path=self.rel(), max_results='5')
        self.assertIn('readme.md', answer)
        self.assertNotIn('main.py', answer)

    async def test_content_lines_case_and_word(self):
        self.tree()
        answer = await self.call('search_files', query='todo', path=self.rel(), check_content='true')
        self.assertIn('main.py:3: # TODO: fix', answer)
        self.assertIn('helpers.py:2:', answer)
        self.assertNotIn('image.png', answer)
        strict = await self.call('search_files', query='TODO', path=self.rel(), check_content='true',
                                 case_sensitive='true')
        self.assertNotIn('helpers.py', strict)
        only_md = await self.call('search_files', query='hello', path=self.rel(), check_content='true',
                                  content_ext='*.md')
        self.assertIn('readme.md:1:', only_md)
        self.assertNotIn('main.py', only_md)
        word = await self.call('search_files', query='help', path=self.rel(), check_content='true',
                               whole_word='true')
        self.assertIn('nothing', word)

    async def test_context_and_fragment(self):
        self.tree()
        around = await self.call('search_files', query='print', path=self.rel(), check_content='true',
                                 context_lines='1')
        self.assertIn('main.py:1- import os', around)
        self.assertIn('main.py:3- # TODO: fix', around)
        piece = await self.call('search_files', query='hello', path=self.rel('src'), check_content='true',
                                out_format='fragment:2')
        self.assertIn('main.py:2: ("hello")', piece)

    async def test_similar_names_and_limits(self):
        self.tree()
        answer = await self.call('search_files', query='helper.py', path=self.rel(), max_results='3')
        self.assertIn('helpers.py', answer)
        shallow = await self.call('search_files', query='helpers', path=self.rel(), max_depth='1')
        self.assertNotIn('util/helpers.py', shallow)
        cut = await self.call('search_files', query='zzz', path=self.rel(), max_scan='2')
        self.assertIn('max_scan', cut)

    async def test_regex_without_typhon_is_refused(self):
        self.tree()
        answer = await self.call('search_files', query='TO+DO', mode='regex', path=self.rel(), check_content='true')
        self.assertIn('regex', answer)
