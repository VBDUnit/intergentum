# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Нагрузка тулов модуля работы с файлами — медленный слой: ступень 6 лестницы правки (Левенштейн по окнам) на файле
в 20 000 строк — обычном и из почти одинаковых строк (там решает бюджет сравнений, ответ — честное «не найдено»);
поиск по содержимому дерева из 2000 файлов; копирование дерева.

Пороги — с пятикратным запасом над замером 22.10 на машине разработки (обычный файл — около 1 с, одинаковые строки —
около 2,5 с, поиск — около 2 с)."""
import hashlib
import os

from tests._support import world
from tests.stand.files.test_tools_reading import ToolsCase

LINES = 20000
EDIT_CEILING = 10.0
REPETITIVE_CEILING = 15.0
FILES = 2000
SEARCH_CEILING = 20.0
COPY_CEILING = 30.0


class ToolsLoadTest(ToolsCase):
    async def timed(self, name, **arguments):
        started = world.monotonic()
        answer = await self.call(name, seconds=300, **arguments)
        return answer, world.monotonic() - started

    async def test_fuzzy_edit_on_big_files(self):
        words = [hashlib.md5(str(index).encode()).hexdigest()[:8] for index in range(LINES * 3)]
        lines = [' '.join(words[index * 3:index * 3 + 3]) + f' line {index}' for index in range(LINES)]
        self.put('varied.txt', '\n'.join(lines) + '\n')
        typo = lines[15000][:-2] + 'X0\n' + lines[15001]
        answer, seconds = await self.timed('edit_file', path=self.rel('varied.txt'), old_text=typo, new_text='CHANGED')
        self.assertIn('%', answer)
        self.assertLess(seconds, EDIT_CEILING)
        self.assertEqual(world.read_text(os.path.join(self.workspace, self.rel('varied.txt'))).split('\n')[15000],
                         'CHANGED')
        same = [f'    value_{index} = compute_something(alpha_{index})  # n {index}' for index in range(LINES)]
        self.put('same.py', '\n'.join(same) + '\n')
        answer, seconds = await self.timed('edit_file', path=self.rel('same.py'),
                                           old_text=same[12345].replace('something', 'somthing'), new_text='x')
        self.assertLess(seconds, REPETITIVE_CEILING)
        self.assertEqual(world.read_text(os.path.join(self.workspace, self.rel('same.py'))), '\n'.join(same) + '\n')

    async def test_search_and_copy_tree(self):
        for index in range(FILES):
            self.put(f'tree/d{index % 40}/f{index}.txt', f'line one\nneedle {index}\nline three\n')
        answer, seconds = await self.timed('search_files', query='needle 1999', path=self.rel('tree'),
                                           check_content='true')
        self.assertIn('f1999.txt:2:', answer)
        self.assertLess(seconds, SEARCH_CEILING)
        answer, seconds = await self.timed('copy_file', source=self.rel('tree'), destination=self.rel('copy'))
        self.assertIn(str(FILES), answer)
        self.assertLess(seconds, COPY_CEILING)
