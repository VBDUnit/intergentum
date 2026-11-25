# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд `search_files` (арх §7): имена и содержимое в режимах text и glob, потолки, похожие имена; regex без
модуля TyphonLight — честный отказ (стенд грузит только модуль файлов).

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import dataclasses
import importlib
from unittest.mock import patch

from tests.stand.files.test_tools_reading import ToolsCase


class SearchTest(ToolsCase):
    def tree(self):
        self.put('src/main.py', 'import os\nprint("hello")\n# TODO: fix\n')
        self.put('src/util/helpers.py', 'def helper():\n    return 42  # todo later\n')
        self.put('docs/readme.md', 'Hello world\n')
        self.put('docs/image.png', b'\x89PNG\r\n\x1a\n\x00\x00TODO')

    def limited(self, **changes):
        """Потолки поиска — настройки модуля, не аргументы тула: тест меняет их на время."""
        state = self.module_state
        before = state.SETTINGS
        state.SETTINGS = dataclasses.replace(before, tools=dataclasses.replace(before.tools, **changes))
        self.addCleanup(setattr, state, 'SETTINGS', before)

    async def test_name_search_default_is_first_hit(self):
        self.tree()
        answer = await self.call('search_files', query='helpers', path=self.rel())
        self.assertTrue(answer.endswith('src/util/helpers.py'), answer)
        cut = await self.call('search_files', query='.py', path=self.rel())
        self.assertIn('max_results', cut)
        many = await self.call('search_files', query='.py', path=self.rel(), max_results='10')
        self.assertIn('main.py', many)
        self.assertIn('helpers.py', many)
        dirs = await self.call('search_files', query='util', path=self.rel(), scope='folders', max_results='5')
        self.assertIn('util/', dirs)
        files = await self.call('search_files', query='util', path=self.rel(), scope='files', max_results='5')
        self.assertNotIn('util/', files)

    async def test_glob_names(self):
        self.tree()
        answer = await self.call('search_files', query='*.md', mode='glob', path=self.rel(), max_results='5')
        self.assertIn('readme.md', answer)
        self.assertNotIn('main.py', answer)

    async def test_content_lines_case_and_word(self):
        self.tree()
        answer = await self.call('search_files', query='todo', path=self.rel(), scope='content')
        self.assertIn('main.py:3: # TODO: fix', answer)
        self.assertIn('helpers.py:2:', answer)
        self.assertNotIn('image.png', answer)
        strict = await self.call('search_files', query='TODO', path=self.rel(), scope='content')
        self.assertIn('main.py:3:', strict)               # заглавная в запросе — регистр учитывается
        self.assertNotIn('helpers.py', strict)
        only_md = await self.call('search_files', query='hello', path=self.rel(), scope='content', include='*.md')
        self.assertIn('readme.md:1:', only_md)
        self.assertNotIn('main.py', only_md)
        word = await self.call('search_files', query='help', path=self.rel(), scope='content', mode='word')
        self.assertIn('nothing', word)
        named = await self.call('search_files', query='todo', path=self.rel(), scope='content_files')
        self.assertIn('main.py', named)
        self.assertNotIn(':3:', named)

    async def test_context_and_long_line(self):
        self.tree()
        around = await self.call('search_files', query='print', path=self.rel(), scope='content', context_lines='1')
        self.assertIn('main.py:1- import os', around)
        self.assertIn('main.py:3- # TODO: fix', around)
        self.put('min/app.js', 'x' * 1992 + 'needle' + 'y' * 905 + '\n')
        piece = await self.call('search_files', query='needle', path=self.rel('min'), scope='content')
        self.assertIn('needle', piece)
        self.assertLess(len(piece), 1992, piece)          # строка шире экрана — кусок вокруг совпадения

    async def test_similar_names_and_limits(self):
        self.tree()
        answer = await self.call('search_files', query='helper.py', path=self.rel(), max_results='3')
        self.assertIn('helpers.py', answer)
        self.limited(search_max_depth=1)
        shallow = await self.call('search_files', query='helpers', path=self.rel())
        self.assertNotIn('util/helpers.py', shallow)
        self.limited(search_max_depth=16, search_max_scan_names=2)
        cut = await self.call('search_files', query='zzz', path=self.rel())
        self.assertIn('2', cut)
        self.assertNotIn('max_scan', cut)                  # аргумента больше нет — ответ на него не ссылается

    async def test_a_file_path_searches_inside_the_file(self):
        """Путь — файл (трасса `marrow` 09.11: агент искал заголовки в одном .md и получал «ничего не найдено» —
        тул листал файл как папку, ошибку «не папка» проглатывал): ищется содержимое этого файла, как у grep."""
        self.put('docs/concept.md', '# Title\n\ntext\n\n## Part one\nmore\n## Part two\n')
        default = await self.call('search_files', query='## ', path=self.rel('docs/concept.md'))
        self.assertIn('concept.md:5: ## Part one', default)
        self.assertIn('concept.md:7: ## Part two', default)
        content = await self.call('search_files', query='## ', path=self.rel('docs/concept.md'), scope='content')
        self.assertEqual(content, default)
        named = await self.call('search_files', query='part', path=self.rel('docs/concept.md'), scope='content_files')
        self.assertTrue(named.endswith('docs/concept.md'), named)
        by_name = await self.call('search_files', query='concept', path=self.rel('docs/concept.md'), scope='names')
        self.assertIn('is a file', by_name, 'по именам ищут в папке: честный отказ, не «ничего не найдено»')
        self.assertNotIn('nothing found', by_name)

    async def test_search_prunes_marked_folders_before_enumeration(self):
        self.put('recordings/.folder.toml', '[folder]\nexclude_from_file_search = true\n')
        self.put('recordings/recorded.txt', 'rare marker\n')
        self.put('src/current.txt', 'rare marker\n')
        textfile = importlib.import_module('modules.files.tools.textfile')
        with patch.object(textfile, 'entries', wraps=textfile.entries) as entries:
            answer = await self.call('search_files', query='rare marker', path=self.rel(), scope='content')
        self.assertIn('current.txt:1:', answer)
        self.assertIn('folders skipped due to .folder.toml: 1', answer)
        self.assertNotIn('recorded.txt', answer)
        self.assertFalse(any(call.args[0].endswith('/recordings') for call in entries.await_args_list))
        names = await self.call('search_files', query='recordings', path=self.rel(), scope='folders')
        self.assertIn('/recordings/', names)
        root = await self.call('search_files', query='recorded', path=self.rel('recordings'))
        self.assertIn('excluded from search', root)
        direct = await self.call('search_files', query='rare marker', path=self.rel('recordings/recorded.txt'))
        self.assertIn('recorded.txt:1:', direct)
        self.limited(respect_search_excludes=False)
        answer = await self.call('search_files', query='rare marker', path=self.rel(), scope='content')
        self.assertIn('recorded.txt:1:', answer)

    async def test_tool_has_few_arguments(self):
        info, _by_alias = self.kernel.tools.kernel_find_tool_atomic('search_files')
        self.assertEqual([argument.name for argument in info.arguments],
                         ['query', 'path', 'scope', 'mode', 'include', 'max_results', 'context_lines', 'context'])

    async def test_regex_without_typhon_is_refused(self):
        self.tree()
        answer = await self.call('search_files', query='TO+DO', mode='regex', path=self.rel(), scope='content')
        self.assertIn('regex', answer)
