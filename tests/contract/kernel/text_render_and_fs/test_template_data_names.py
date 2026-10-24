# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Имена данных шаблона (ТЗ 2.5, микрозаход ядра К-3; арх 040 §6.4): какие значения мира данных `{{…}}` шаблон
спросит у вызывающего — чтобы собрать данные заранее одной пачкой (модуль ролей: ключи описаний тулов → резолвер
владельца). Порядок — по месту в тексте, без повторов; ключи внутри условий и их веток — да; относительные имена тела
`{{#each}}`, `this`, `@index`, `../`, `global.*`, `now.*` — нет (их вызывающий не даёт)."""
from kernel.render import TEMPLATE_ONLY, VARIANTS_ONLY
from tests.contract.kernel.text_render_and_fs._support import RenderContractCase

IIF = '''{{#iif path
assert = "str.starts_with"
prefix = "/home"
}}{{inside}}{{else}}{{outside}}{{/iif}}'''


class TemplateDataNamesTest(RenderContractCase):
    def setUp(self):
        super().setUp()
        self.kernel = self.make_render_kernel()

    def names(self, template, options=None):
        return self.kernel.kernel_get_template_data_names_non_atomic(template, options)

    def test_plain_keys_in_order_without_repeats(self):
        self.assertEqual(self.names('Hi {{b.c}} and {{a}}, again {{b.c}}.'), ('b.c', 'a'))

    def test_default_does_not_change_the_name(self):
        self.assertEqual(self.names('{{x|nothing}}'), ('x',))

    def test_blocks_and_their_branches(self):
        self.assertEqual(self.names('{{#if f}}{{y}}{{else}}{{z}}{{/if}}'), ('f', 'y', 'z'))

    def test_each_body_is_relative(self):
        template = '{{#each items}}{{name}} {{this}} {{@index}} {{../top}}{{else}}{{empty}}{{/each}}'
        self.assertEqual(self.names(template), ('items', 'empty'))

    def test_iif_subject_and_branches(self):
        self.assertEqual(self.names(IIF), ('path', 'inside', 'outside'))

    def test_lod_branches_by_place_in_text(self):
        self.assertEqual(self.names('{{#lod}}long {{a}} text here{{#or}}{{b}}{{/lod}}'), ('a', 'b'))

    def test_variants(self):
        self.assertEqual(self.names('{one {{a}}|two {{b}}}'), ('a', 'b'))
        self.assertEqual(self.names('{one {{a}}|two}', TEMPLATE_ONLY), ('a',))

    def test_globals_and_now_are_not_data(self):
        self.assertEqual(self.names('{{global.wd}} {{now.date}} {{k}}'), ('k',))

    def test_no_data_world(self):
        self.assertEqual(self.names('{{a}} {x|y}', VARIANTS_ONLY), ())

    def test_parsed_template_is_accepted(self):
        template = self.kernel.kernel_parse_text_template_non_atomic('{{q}} {{r}}', TEMPLATE_ONLY)
        self.assertEqual(self.names(template), ('q', 'r'))

    def test_not_a_template(self):
        with self.assertRaises(TypeError):
            self.names(7)
