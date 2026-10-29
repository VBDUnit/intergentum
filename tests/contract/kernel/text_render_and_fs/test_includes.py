# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.12 §4 п.13–14: включения файлов — семейство трёх функций над одним графом (арх 040 §6.3; ТЗ §1 п.14–16,
§2.3; записка §7).

Директивы `@путь` — как в Claude Code (в любом месте текста, путь от файла директивы, `\\ ` — пробел, кавычки и
код — не директивы, `@~/` — домашний каталог), прозаическая `#Read before` / `#Прочитай сначала`. Граф, циклы,
`include_once`, лимиты, `on_missing`. Сборка кеша читает актами от идентичности вызывающего; синхронная
подстановка — только из кеша, на диск не ходит никогда.
"""
import dataclasses
import os

from kernel.includes import (IncludeCache, IncludeCycleError, IncludeLimitError, IncludeMissingError,
                             IncludeNotCachedError, IncludeOptions, IncludeOutsideRootError)
from tests._support import world
from tests.contract.kernel.text_render_and_fs import samples
from tests.contract.kernel.text_render_and_fs._support import (RenderAsyncContractCase, as_module, count_act_runs)


class IncludesTest(RenderAsyncContractCase):
    def setUp(self):
        super().setUp()
        self.kernel = self.make_render_kernel()
        self.root = self.make_dir()

    def file(self, name, text, encoding='utf-8'):
        return self.write(self.kernel, os.path.join(self.root, name), text, encoding)

    async def expand(self, text, options=None, cache=None, base=None):
        return await self.kernel.kernel_expand_includes_async(text, base or self.root, options, cache)

    async def test_inline_directive_anywhere(self):
        self.file('a.md', 'СОДЕРЖИМОЕ')
        self.assertEqual(await self.expand('смотри @a.md сейчас'), 'смотри СОДЕРЖИМОЕ сейчас')
        self.assertEqual(await self.expand('@a.md'), 'СОДЕРЖИМОЕ')

    async def test_path_is_relative_to_the_directive_file(self):
        self.file('docs/b.md', 'B: @c.md')
        self.file('docs/c.md', 'C')
        self.file('c.md', 'не этот')
        self.assertEqual(await self.expand('@docs/b.md'), 'B: C')

    async def test_absolute_path(self):
        path = self.file('abs.md', 'ABS')
        self.assertEqual(await self.expand(f'x @{path} y', base=self.make_dir()), 'x ABS y')

    async def test_prose_directive(self):
        self.file('a.md', 'A')
        text = 'начало\n#Read before a.md\n#прочитай СНАЧАЛА a.md\n#read BEFORE a.md\nконец'
        self.assertEqual(await self.expand(text), 'начало\nA\nA\nA\nконец')

    async def test_escaped_space(self):
        self.file('my file.md', 'ПРОБЕЛ')
        self.assertEqual(await self.expand('см. @my\\ file.md тут'), 'см. ПРОБЕЛ тут')

    async def test_only_space_or_tab_before_the_directive(self):
        self.file('a.md', 'A')
        self.assertEqual(await self.expand('x\t@a.md'), 'x\tA')                  # таб — да (вердикт к отчёту 1.12)
        for text in ('x\u00a0@a.md', 'x\u2003@a.md', 'x\x0b@a.md', 'x\x0c@a.md'):
            self.assertEqual(await self.expand(text), text, repr(text))          # прочие пробельные — нет

    async def test_windows_line_endings(self):
        self.file('a.md', 'A')
        text = 'начало\r\n#Read before a.md\r\nи @a.md\r\n```\r\n@a.md\r\n```\r\nконец'
        self.assertEqual(await self.expand(text), 'начало\r\nA\r\nи A\r\n```\r\n@a.md\r\n```\r\nконец')

    async def test_not_directives(self):
        self.file('a.md', 'A')
        for text in ('@"a.md"', "@'a.md'", 'user@a.md', 'почта: user@host', 'один @ знак', '(@a.md)'):
            self.assertEqual(await self.expand(text), text, text)

    async def test_code_is_not_expanded(self):
        self.file('a.md', 'A')
        text = 'до ` @a.md ` и `` x @a.md ``\n```\n@a.md\n#Read before a.md\n```\n~~~\n@a.md\n~~~\nпосле @a.md'
        expected = 'до ` @a.md ` и `` x @a.md ``\n```\n@a.md\n#Read before a.md\n```\n~~~\n@a.md\n~~~\nпосле A'
        self.assertEqual(await self.expand(text), expected)

    async def test_trailing_punctuation_is_not_part_of_the_path(self):
        self.file('a.md', 'A')
        self.assertEqual(await self.expand('читай @a.md. И @a.md, и @a.md!'), 'читай A. И A, и A!')

    async def test_home_directory(self):
        home = self.make_dir()
        self.write(self.kernel, os.path.join(home, 'notes.md'), 'ДОМ')
        samples.CALLS.clear()
        samples.HOME['path'] = home
        with as_module('environment'):
            self.kernel.acts.kernel_shadow_act_atomic('sys.env.get', samples.home_env)
        self.assertEqual(await self.expand('@~/notes.md'), 'ДОМ')

    async def test_depth_is_four_hops_by_default(self):
        for index in range(1, 6):
            self.file(f'{index}.md', f'{index} @{index + 1}.md' if index < 5 else '5')
        with self.assertRaises(IncludeLimitError):                 # пятый файл — пятый переход
            await self.expand('@1.md')
        self.file('4.md', '4')
        self.assertEqual(await self.expand('@1.md'), '1 2 3 4')
        deeper = IncludeOptions(max_depth=1)
        with self.assertRaises(IncludeLimitError):
            await self.expand('@1.md', deeper)

    async def test_cycle_reactions(self):
        a = self.file('a.md', 'a: @b.md')
        b = self.file('b.md', 'b: @a.md')
        chain = f'{a} → {b} → {a}'
        with self.assertRaises(IncludeCycleError) as caught:
            await self.expand('@a.md')
        self.assertIn(chain, str(caught.exception))
        self.assertEqual(await self.expand('@a.md', IncludeOptions(on_cycle='empty')), 'a: b: ')
        self.assertEqual(await self.expand('@a.md', IncludeOptions(on_cycle='marker')),
                         f'a: b: [циклическая зависимость: {chain}]')

    async def test_repeated_include_and_include_once(self):
        self.file('a.md', 'x @b.md | @b.md')
        self.file('b.md', 'B')
        self.assertEqual(await self.expand('@a.md'), 'x B | B')
        self.assertEqual(await self.expand('@a.md', IncludeOptions(include_once=True)), 'x B | ')

    async def test_missing_file(self):
        with self.assertRaises(IncludeMissingError):
            await self.expand('@nope.md')
        marked = await self.expand('x @nope.md', IncludeOptions(on_missing='marker'))
        self.assertEqual(marked, f'x [файл не найден: {os.path.join(self.root, "nope.md")}]')

    async def test_limits(self):
        self.file('big.md', 'x' * 2000)
        with self.assertRaises(IncludeLimitError):
            await self.expand('@big.md', IncludeOptions(max_include_bytes=1000))
        self.file('a.md', 'a' * 600)
        self.file('b.md', 'b' * 600)
        with self.assertRaises(IncludeLimitError):
            await self.expand('@a.md @b.md', IncludeOptions(max_total_bytes=1000))
        with self.assertRaises(IncludeLimitError):
            await self.expand('@a.md @b.md', IncludeOptions(max_files=1))
        self.assertEqual(len(await self.expand('@a.md @b.md')), 1201)

    async def test_defaults(self):
        options = IncludeOptions()
        self.assertEqual((options.max_depth, options.max_include_bytes, options.max_total_bytes, options.max_files),
                         (4, 1 << 20, 8 << 20, 256))
        self.assertEqual((options.on_cycle, options.on_missing, options.include_once), ('error', 'error', False))
        with self.assertRaises(ValueError):
            IncludeOptions(on_cycle='ignore')
        with self.assertRaises(ValueError):
            dataclasses.replace(options, max_depth=0)

    async def test_foreign_encoding(self):
        self.file('ru.md', 'Привет, мир! Это текст в однобайтовой кодировке, и он читается правильно.', 'cp1251')
        self.assertEqual(await self.expand('@ru.md'),
                         'Привет, мир! Это текст в однобайтовой кодировке, и он читается правильно.')

    async def test_base_path_must_be_absolute(self):
        with self.assertRaises(ValueError):
            await self.kernel.kernel_expand_includes_async('@a.md', 'relative/dir')


class IncludeCacheTest(RenderAsyncContractCase):
    def setUp(self):
        super().setUp()
        self.kernel = self.make_render_kernel()
        self.root = self.make_dir()
        self.file('role.md', 'Роль: @parts/a.md и @parts/b.md')
        self.file('parts/a.md', 'A')
        self.file('parts/b.md', 'B( @c.md )')
        self.file('parts/c.md', 'C')

    def file(self, name, text):
        return self.write(self.kernel, os.path.join(self.root, name), text)

    async def test_collect_builds_the_cache_and_sync_expand_never_touches_the_disk(self):
        with as_module('roles'):
            cache = await self.kernel.kernel_collect_includes_async(path=os.path.join(self.root, 'role.md'))
        self.assertIsInstance(cache, IncludeCache)
        self.assertEqual(len(cache), 4)
        entry = cache.get(os.path.join(self.root, 'parts', 'c.md'))
        self.assertEqual((entry.text, entry.encoding, entry.size), ('C', 'utf-8', 1))
        runs = count_act_runs(self.kernel, 'fs.file', kinds=('sync', 'async'))
        text = self.kernel.kernel_expand_includes_non_atomic(cache.get(os.path.join(self.root, 'role.md')).text,
                                                             self.root, None, cache)
        self.assertEqual(text, 'Роль: A и B( C )')
        self.assertEqual(runs, [])

    async def test_sync_expand_without_the_file_in_cache_is_an_error(self):
        cache = await self.kernel.kernel_collect_includes_async('@parts/a.md', base_path=self.root)
        with self.assertRaises(IncludeNotCachedError):
            self.kernel.kernel_expand_includes_non_atomic('@parts/b.md', self.root, None, cache)

    async def test_a_file_over_the_size_limit_is_refused_and_not_cached(self):
        """ТЗ 1.15ж, пакет 4.14 (R-03): правило размера одно — у развёртки; отвергнутое кеш не держит, а запись из
        кеша, собранного с потолком больше, отвергается тем же правилом."""
        self.file('parts/big.md', 'x' * 1992)
        cache = IncludeCache()
        with self.assertRaises(IncludeLimitError):
            await self.kernel.kernel_expand_includes_async('@parts/big.md', self.root,
                                                           IncludeOptions(max_include_bytes=905), cache)
        self.assertIsNone(cache.get(os.path.join(self.root, 'parts', 'big.md')), 'отвергнутое — не в кеше')
        await self.kernel.kernel_expand_includes_async('@parts/big.md', self.root, None, cache)
        self.assertIsNotNone(cache.get(os.path.join(self.root, 'parts', 'big.md')))
        with self.assertRaises(IncludeLimitError):
            await self.kernel.kernel_expand_includes_async('@parts/big.md', self.root,
                                                           IncludeOptions(max_include_bytes=905), cache)

    async def test_async_expand_reads_what_is_missing_and_fills_the_cache(self):
        cache = await self.kernel.kernel_collect_includes_async('@parts/a.md', base_path=self.root)
        self.assertEqual(len(cache), 1)
        self.assertEqual(await self.kernel.kernel_expand_includes_async('@parts/a.md @parts/b.md', self.root, None,
                                                                        cache), 'A B( C )')
        self.assertEqual(len(cache), 3)

    async def test_reads_go_through_acts_of_the_caller(self):
        runs = count_act_runs(self.kernel, 'fs.file.read', kinds=('sync', 'async'))
        with as_module('skills'):
            await self.kernel.kernel_collect_includes_async('@parts/a.md', base_path=self.root)
        self.assertTrue(runs)
        self.assertEqual({caller for _, _, caller in runs}, {'skills'})

    async def test_exactly_one_source(self):
        with self.assertRaises(TypeError):
            await self.kernel.kernel_collect_includes_async('@a.md', path='/x', base_path=self.root)
        with self.assertRaises(TypeError):
            await self.kernel.kernel_collect_includes_async()


class RootTest(RenderAsyncContractCase):
    """Опция «корень» (ТЗ 2.7 §4 К, решение владельца 29.10): включения только из папки-корня — путь после приведения
    (`..`, абсолютный, `@~/`) и символическая ссылка на пути внутри корня наружу не выводят; файл вне корня не
    читается вовсе."""

    def setUp(self):
        super().setUp()
        self.kernel = self.make_render_kernel()
        self.outer = self.make_dir()
        self.root = os.path.join(self.outer, 'skill')
        self.write(self.kernel, os.path.join(self.root, 'inside.md'), 'ВНУТРИ')
        self.write(self.kernel, os.path.join(self.root, 'sub', 'deep.md'), 'ГЛУБЖЕ @../inside.md')
        self.secret = self.write(self.kernel, os.path.join(self.outer, 'secret.md'), 'СЕКРЕТ')

    async def expand(self, text, **options):
        return await self.kernel.kernel_expand_includes_async(text, self.root, IncludeOptions(root=self.root,
                                                                                              **options))

    async def test_inside_the_root_works_as_before(self):
        self.assertEqual(await self.expand('@inside.md и @sub/deep.md'), 'ВНУТРИ и ГЛУБЖЕ ВНУТРИ')

    async def test_paths_out_of_the_root_are_refused_without_reading(self):
        runs = count_act_runs(self.kernel, 'fs.file', kinds=('sync', 'async'))
        for text in ('@../secret.md', f'@{self.secret}', '@sub/../../secret.md', '#Read before ../secret.md'):
            with self.subTest(text=text):
                with self.assertRaises(IncludeOutsideRootError) as caught:
                    await self.expand(text)
                self.assertIn('secret.md', str(caught.exception))
                self.assertIn('marker', await self.marked(text))
        self.assertFalse([run for run in runs if 'secret' in str(run[1])], 'файл вне корня не читался')

    async def marked(self, text):
        result = await self.expand(text, on_missing='marker')
        self.assertNotIn('СЕКРЕТ', result)
        self.assertIn('[файл вне корня:', result)
        return 'marker'

    async def test_home_directive_is_outside(self):
        home = self.make_dir()
        self.write(self.kernel, os.path.join(home, 'notes.md'), 'ДОМ')
        samples.HOME['path'] = home
        with as_module('environment'):
            self.kernel.acts.kernel_shadow_act_atomic('sys.env.get', samples.home_env)
        with self.assertRaises(IncludeOutsideRootError):
            await self.expand('@~/notes.md')

    async def test_symbolic_link_inside_the_root_is_refused(self):
        world.symlink(self.secret, os.path.join(self.root, 'link.md'))
        world.symlink(self.outer, os.path.join(self.root, 'away'))
        for text in ('@link.md', '@away/secret.md'):
            with self.subTest(text=text):
                with self.assertRaises(IncludeOutsideRootError):
                    await self.expand(text)
                self.assertNotIn('СЕКРЕТ', await self.expand(text, on_missing='marker'))

    async def test_root_is_a_string_or_none(self):
        self.assertIsNone(IncludeOptions().root)
        for bad in ('', 5):
            with self.assertRaises((TypeError, ValueError)):
                IncludeOptions(root=bad)
        with self.assertRaises(ValueError):
            await self.kernel.kernel_expand_includes_async('@inside.md', self.root, IncludeOptions(root='relative'))
