# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.12 §4 п.3: `{{#if}}`/`{{else}}`, `{{#each}}` как в Handlebars — `this`, `this.x`, `@index`, `@key`,
`../x`, `{{else}}` для пустого; порядок обхода словаря и множества (ТЗ §1 п.8–9; записка §5)."""
from kernel.render import RenderValueTypeError
from tests.contract.kernel.text_render_and_fs._support import RenderContractCase, render


class IfTest(RenderContractCase):
    def setUp(self):
        super().setUp()
        self.kernel = self.make_render_kernel()

    def r(self, template, data=None, options=None):
        return render(self.kernel, template, data, options)

    def test_truthiness_and_else(self):
        template = '{{#if x}}да{{else}}нет{{/if}}'
        for value, expected in ((True, 'да'), (1, 'да'), ('s', 'да'), ([0], 'да'), (False, 'нет'), (0, 'нет'),
                                ('', 'нет'), ([], 'нет'), ({}, 'нет'), (None, 'нет')):
            self.assertEqual(self.r(template, {'x': value}), expected, repr(value))

    def test_missing_is_false(self):
        self.assertEqual(self.r('{{#if nope}}да{{else}}нет{{/if}}'), 'нет')
        self.assertEqual(self.r('[{{#if nope}}да{{/if}}]'), '[]')

    def test_nested(self):
        template = '{{#if a}}A{{#if b}}B{{else}}b{{/if}}{{/if}}'
        self.assertEqual(self.r(template, {'a': 1, 'b': 0}), 'Ab')


class EachTest(RenderContractCase):
    def setUp(self):
        super().setUp()
        self.kernel = self.make_render_kernel()

    def r(self, template, data=None, options=None):
        return render(self.kernel, template, data, options)

    def test_list_with_this_and_index(self):
        self.assertEqual(self.r('{{#each xs}}{{@index}}={{this}};{{/each}}', {'xs': ['a', 'b']}), '0=a;1=b;')

    def test_fields_of_this(self):
        data = {'people': [{'name': 'Ада'}, {'name': 'Боб'}]}
        self.assertEqual(self.r('{{#each people}}{{this.name}} {{/each}}', data), 'Ада Боб ')

    def test_dict_with_key_in_insertion_order(self):
        self.assertEqual(self.r('{{#each d}}{{@key}}:{{this}},{{/each}}', {'d': {'b': 2, 'a': 1}}), 'b:2,a:1,')

    def test_parent_scope(self):
        data = {'sep': '-', 'rows': [['a', 'b'], ['c']]}
        template = '{{#each rows}}[{{#each this}}{{this}}{{../../sep}}{{/each}}]{{/each}}'
        self.assertEqual(self.r(template, data), '[a-b-][c-]')
        self.assertEqual(self.r('{{#each xs}}{{../sep}}{{this}}{{/each}}', {'xs': [1, 2], 'sep': '+'}), '+1+2')

    def test_empty_goes_to_else(self):
        template = '{{#each xs}}{{this}}{{else}}пусто{{/each}}'
        self.assertEqual(self.r(template, {'xs': []}), 'пусто')
        self.assertEqual(self.r(template), 'пусто')
        self.assertEqual(self.r(template, {'xs': [1]}), '1')

    def test_set_is_sorted_for_determinism(self):
        self.assertEqual(self.r('{{#each s}}{{this}}{{/each}}', {'s': {3, 1, 2}}), '123')
        mixed = self.r('{{#each s}}{{this}},{{/each}}', {'s': {1, 'a', 2.5}})
        self.assertEqual(mixed, '1,2.5,a,')                                     # несравнимые — по тексту
        self.assertEqual(self.r('{{#each s}}{{this}},{{/each}}', {'s': {1, 'a', 2.5}}), mixed)

    def test_tuple_and_frozenset(self):
        self.assertEqual(self.r('{{#each t}}{{this}}{{/each}}', {'t': ('x', 'y'), }), 'xy')
        self.assertEqual(self.r('{{#each t}}{{this}}{{/each}}', {'t': frozenset('ba')}), 'ab')

    def test_not_iterable_is_an_error(self):
        for value in (5, 'строка', b'bytes'):
            with self.assertRaises(RenderValueTypeError, msg=repr(value)):
                self.r('{{#each x}}{{this}}{{/each}}', {'x': value})

    def test_index_outside_each_is_missing_and_this_is_the_data(self):
        self.assertEqual(self.r('{{@index}}{{@key}}'), '{{@index}}{{@key}}')
        self.assertEqual(self.r('{{this.name}}', {'name': 'Ада'}), 'Ада')              # как в Handlebars

    def test_names_inside_each_resolve_on_the_item(self):
        data = {'title': 'корень', 'items': [{'title': 'элемент'}, {}]}
        self.assertEqual(self.r('{{#each items}}{{title}}|{{../title}};{{/each}}', data),
                         'элемент|корень;{{title}}|корень;')
