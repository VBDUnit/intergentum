# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.12 §1 «golden-шаблоны»: эталонные шаблоны `tests/golden/text_render/<имя>.tmpl` и ожидания
`<имя>.expect.toml` — данные мира, опции (`lod`, `seed`) и ожидаемые тексты. Ожидания написаны руками по
семантике ТЗ, а не сняты с кода; расхождение кода с эталоном — в отчёт захода, не правка эталона."""
import dataclasses
import tomllib

from kernel.render import DEFAULT
from tests.contract.kernel.text_render_and_fs._support import RenderContractCase, render

TEMPLATES = ('role_prompt', 'weighted_variants')


class GoldenTemplatesTest(RenderContractCase):
    def test_golden_templates(self):
        kernel = self.make_render_kernel()
        for name in TEMPLATES:
            with open(self.golden_path(f'text_render/{name}.tmpl'), encoding='utf-8') as handle:
                template = handle.read()
            with open(self.golden_path(f'text_render/{name}.expect.toml'), 'rb') as handle:
                expect = tomllib.load(handle)
            for index, case in enumerate(expect['cases']):
                with self.subTest(template=name, case=index):
                    options = dataclasses.replace(DEFAULT, lod=case.get('lod', 1.0), seed=case.get('seed'))
                    self.assertEqual(render(kernel, template, case.get('data', expect['data']), options),
                                     case['text'])
