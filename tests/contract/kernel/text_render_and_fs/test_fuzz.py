# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.12 §4 п.17: fuzz шаблонов и деревьев включений — случайный ввод даёт текст (или `None` попытки) либо
диагностируемую ошибку рендера / включений, но никогда — падение чужим исключением и никогда — зависание.

Генераторы детерминированы (seed): шаблоны — смесь правдоподобных кусков грамматики (теги, блоки, группы
вариативности, литералы трёх скобок, деревья `{{#iif}}`) и мусора (непарные скобки, обрезанные теги); графы
включений — случайные файлы со ссылками друг на друга, в том числе на себя и на несуществующие.
"""
import dataclasses
import os

from kernel.includes import IncludeError, IncludeOptions
from kernel.render import DEFAULT, TextRenderError
from tests._support import world
from tests.contract.kernel.text_render_and_fs._support import RenderAsyncContractCase, RenderContractCase, render

_PIECES = ('текст ', '{{name}}', '{{user.name}}', '{{nope|дефолт}}', '{{#if flag}}', '{{else}}', '{{/if}}',
           '{{#each items}}', '{{this}}', '{{@index}}', '{{../name}}', '{{/each}}', '{{#lod}}', '{{#or}}', '{{/lod}}',
           '{{#raw}}', '{{/raw}}', '{', '}', '|', '{a|b}', '{3::x|1::y}', '{{{', '}}}', '{{', '}}', '{{#', '{{/',
           '{{global.x}}', '{{now.date}}', '\n', '{{ name ', '{{#unknown}}', '{{#if}}', '`code`', ' @a.md ',
           '{{#iif name\nassert = "str.contains"\nfragment = "a"\n}}', '{{/iif}}', '{{#iif\nбред\n}}', '{"json": 1}')
_DATA = {'name': 'имя', 'flag': True, 'user': {'name': 'Ада'}, 'items': [1, 'два', [3]]}


def _template(rng):
    return ''.join(rng.choice(_PIECES) for _ in range(rng.randint(0, 25)))


class RenderFuzzTest(RenderContractCase):
    def test_random_templates_fail_diagnosably(self):
        kernel = self.make_render_kernel()
        rng = world.seeded_random(20261006)
        options = (DEFAULT, dataclasses.replace(DEFAULT, seed=1, lod=0.0, missing_policy='empty'),
                   dataclasses.replace(DEFAULT, substitute_jinja=False), dataclasses.replace(DEFAULT, serotonin=500))
        started = world.monotonic()
        outcomes = {'text': 0, 'error': 0}
        for _ in range(1500):
            template = _template(rng)
            try:
                result = render(kernel, template, _DATA, rng.choice(options))
            except TextRenderError:
                outcomes['error'] += 1
            else:
                self.assertTrue(result is None or isinstance(result, str), repr(template))
                outcomes['text'] += 1
        self.assertLess(world.monotonic() - started, 60.0)
        self.assertGreater(outcomes['text'], 100)                  # генератор даёт и рабочие шаблоны
        self.assertGreater(outcomes['error'], 100)                 # и сломанные


class IncludesFuzzTest(RenderAsyncContractCase):
    async def test_random_include_graphs_fail_diagnosably(self):
        kernel = self.make_render_kernel()
        rng = world.seeded_random(61012026)
        names = [f'f{index}.md' for index in range(6)] + ['missing.md']
        options = (IncludeOptions(), IncludeOptions(on_cycle='marker', on_missing='marker'),
                   IncludeOptions(include_once=True, on_cycle='empty', on_missing='marker'),
                   IncludeOptions(max_depth=2, max_total_bytes=4096))
        outcomes = {'text': 0, 'error': 0}
        for round_ in range(40):
            root = self.make_dir()
            for name in names[:-1]:
                body = ' '.join(rng.choice(('текст', f'@{rng.choice(names)}', '`@f0.md`', '#Read before f1.md',
                                            '\n```\n@f2.md\n```\n', 'user@f3.md', '@"f4.md"'))
                                for _ in range(rng.randint(0, 6)))
                self.write(kernel, os.path.join(root, name), body)
            try:
                result = await kernel.kernel_expand_includes_async(f'@{rng.choice(names)}', root,
                                                                   rng.choice(options))
            except IncludeError:
                outcomes['error'] += 1
                continue
            self.assertIsInstance(result, str)
            outcomes['text'] += 1
        self.assertGreater(outcomes['text'], 5)
        self.assertGreater(outcomes['error'], 5)
