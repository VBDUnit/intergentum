# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Число веток блоков детализации шаблона (решение архитектора 23.10, В2; арх 040 §6.4): сколько вариантов у каждого
блока `{{#lod}}` — и вложенного — по месту в тексте. Клиент — подбор детализации модулем ролей: шаг спуска уровня =
1 / наибольшее число веток. Блоков нет — пустой кортеж; шаблон — текст или разобранный `TextTemplate`."""
from kernel.render import TEMPLATE_ONLY
from tests.contract.kernel.text_render_and_fs._support import RenderContractCase


class TemplateLodBranchCountsTest(RenderContractCase):
    def setUp(self):
        super().setUp()
        self.kernel = self.make_render_kernel()

    def counts(self, template, options=None):
        return self.kernel.kernel_get_template_lod_branch_counts_non_atomic(template, options)

    def test_no_blocks(self):
        self.assertEqual(self.counts('plain {{x}} text'), ())

    def test_blocks_by_place_in_text(self):
        template = 'a {{#lod}}x{{#or}}y{{/lod}} b {{#lod}}p{{#or}}q{{#or}}r{{/lod}}'
        self.assertEqual(self.counts(template), (2, 3))

    def test_one_branch_block(self):
        self.assertEqual(self.counts('{{#lod}}only{{/lod}}'), (1,))

    def test_nested_inside_branches_and_blocks(self):
        template = ('{{#if f}}{{#lod}}long {{#lod}}a{{#or}}b{{#or}}c{{#or}}d{{/lod}}{{#or}}short{{/lod}}{{/if}}'
                    '{{#each items}}{{#lod}}1{{#or}}2{{/lod}}{{/each}}')
        self.assertEqual(self.counts(template), (2, 4, 2))

    def test_parsed_template(self):
        parsed = self.kernel.kernel_parse_text_template_non_atomic('{{#lod}}x{{#or}}y{{/lod}}', TEMPLATE_ONLY)
        self.assertEqual(self.counts(parsed), (2,))

    def test_context_door(self):
        from kernel.modules import CONTEXT_SHAPED_DOORS, KERNEL_ONLY_DOORS, ModuleContext
        self.assertTrue(hasattr(ModuleContext, 'kernel_get_template_lod_branch_counts_non_atomic'))
        self.assertNotIn('kernel_get_template_lod_branch_counts_non_atomic', KERNEL_ONLY_DOORS)
