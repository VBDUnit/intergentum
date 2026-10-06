# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.12 §4 п.8–9, п.12: блок детализации `{{#lod}}` (сортировка веток по токенам при разборе, выбор с
округлением половины вверх, рендерится только выбранная), вариативность (веса, вложенность, свой бросок на
итерацию, детерминизм по `seed`), разобранный шаблон как объект вызывающего (ТЗ §1 п.10, §2.2 п.9–10;
записка §3, §6; `design_agent_harness_lod.md`)."""
import dataclasses

from kernel.render import DEFAULT, STRICT, TextTemplate
from tests.contract.kernel.text_render_and_fs._support import RenderContractCase, render

LOD = ('{{#lod}}это самая длинная и подробная ветка с примерами и пояснениями{{#or}}кратко'
       '{{#or}}средняя ветка с пояснением{{/lod}}')


def at(lod, **extra):
    return dataclasses.replace(DEFAULT, lod=lod, **extra)


class LodTest(RenderContractCase):
    def setUp(self):
        super().setUp()
        self.kernel = self.make_render_kernel()

    def r(self, template, data=None, options=None):
        return render(self.kernel, template, data, options)

    def test_branches_are_sorted_by_tokens(self):
        self.assertEqual(self.r(LOD, options=at(0.0)), 'кратко')
        self.assertEqual(self.r(LOD, options=at(0.5)), 'средняя ветка с пояснением')
        self.assertEqual(self.r(LOD, options=at(1.0)), 'это самая длинная и подробная ветка с примерами и пояснениями')
        self.assertEqual(self.r(LOD), self.r(LOD, options=at(1.0)))                  # умолчание — 1.0

    def test_half_rounds_up(self):
        two = '{{#lod}}длинный длинный длинный вариант{{#or}}коротко{{/lod}}'
        self.assertEqual(self.r(two, options=at(0.5)), 'длинный длинный длинный вариант')
        self.assertEqual(self.r(two, options=at(0.49)), 'коротко')

    def test_equal_branches_keep_the_author_order(self):
        self.assertEqual(self.r('{{#lod}}аа{{#or}}бб{{/lod}}', options=at(0.0)), 'аа')
        self.assertEqual(self.r('{{#lod}}аа{{#or}}бб{{/lod}}', options=at(1.0)), 'бб')

    def test_single_branch_is_constant(self):
        self.assertEqual(self.r('{{#lod}}одна{{/lod}}', options=at(0.0)), 'одна')

    def test_lod_out_of_range_is_refused(self):
        for bad in (-0.01, 1.01, float('nan')):
            with self.assertRaises(ValueError):
                at(bad)

    def test_only_the_chosen_branch_is_rendered(self):
        template = '{{#lod}}длинная ветка с {{missing}} ключом внутри{{#or}}кратко{{/lod}}'
        self.assertEqual(self.r(template, options=at(0.0, missing_policy='error')), 'кратко')

    def test_branches_render_data(self):
        self.assertEqual(self.r('{{#lod}}привет, {{name}}, как дела?{{#or}}{{name}}{{/lod}}', {'name': 'Ада'},
                                at(0.0)), 'Ада')


class VariantsTest(RenderContractCase):
    def setUp(self):
        super().setUp()
        self.kernel = self.make_render_kernel()

    def r(self, template, data=None, options=None):
        return render(self.kernel, template, data, options)

    def test_seed_is_deterministic(self):
        options = dataclasses.replace(DEFAULT, seed=42)
        template = '{a|b|c|d} {e|f|g|h} {i|j|k|l}'
        self.assertEqual(self.r(template, options=options), self.r(template, options=options))

    def test_all_options_appear(self):
        seen = {self.r('{a|b|c}', options=dataclasses.replace(DEFAULT, seed=seed)) for seed in range(200)}
        self.assertEqual(seen, {'a', 'b', 'c'})

    def test_weights(self):
        seen = {self.r('{1::a|0::b}', options=dataclasses.replace(DEFAULT, seed=seed)) for seed in range(100)}
        self.assertEqual(seen, {'a'})
        heavy = [self.r('{9::a|1::b}', options=dataclasses.replace(DEFAULT, seed=seed)) for seed in range(400)]
        self.assertGreater(heavy.count('a'), heavy.count('b') * 3)

    def test_nesting_and_data_inside(self):
        seen = {self.r('{x|{y|{{name}}}}', {'name': 'N'}, dataclasses.replace(DEFAULT, seed=seed))
                for seed in range(200)}
        self.assertEqual(seen, {'x', 'y', 'N'})

    def test_own_roll_per_iteration(self):
        template = '{{#each xs}}{a|b}{{/each}}'
        text = self.r(template, {'xs': list(range(40))}, dataclasses.replace(DEFAULT, seed=7))
        self.assertEqual(set(text), {'a', 'b'})

    def test_unchosen_branch_is_not_processed(self):
        self.assertEqual(self.r('{1::ok|0::{{nope}}}', options=dataclasses.replace(STRICT, seed=1)), 'ok')

    def test_empty_option(self):
        seen = {self.r('[{a|}]', options=dataclasses.replace(DEFAULT, seed=seed)) for seed in range(100)}
        self.assertEqual(seen, {'[a]', '[]'})


class TemplateObjectTest(RenderContractCase):
    def test_parsed_template_renders_like_text(self):
        kernel = self.make_render_kernel()
        template = kernel.kernel_parse_text_template_non_atomic(LOD + ' {{name}}')
        self.assertIsInstance(template, TextTemplate)
        for lod in (0.0, 0.5, 1.0):
            self.assertEqual(render(kernel, template, {'name': 'N'}, at(lod)),
                             render(kernel, LOD + ' {{name}}', {'name': 'N'}, at(lod)))
