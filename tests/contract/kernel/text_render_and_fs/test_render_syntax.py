# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.12 §4 п.2: синтаксисы рендера — подстановка, вложенный доступ, дефолт, политика отсутствующего ключа,
резерв имён, литералы трёх скобок, сырой блок, `{` без `|` — текст, ошибки синтаксиса с позицией (арх 040 §6.4;
ТЗ §1, §2.2; записка §3)."""
import dataclasses

from kernel.render import (DEFAULT, STRICT, TEMPLATE_ONLY, VARIANTS_ONLY, RenderMissingKeyError,
                           RenderReservedNameError, TemplateSyntaxError)
from tests.contract.kernel.text_render_and_fs._support import RenderContractCase, render


class SubstitutionTest(RenderContractCase):
    def setUp(self):
        super().setUp()
        self.kernel = self.make_render_kernel()

    def r(self, template, data=None, options=None):
        return render(self.kernel, template, data, options)

    def test_plain_text_is_unchanged(self):
        self.assertEqual(self.r('просто текст'), 'просто текст')
        self.assertEqual(self.r(''), '')

    def test_key_and_nested_access(self):
        data = {'name': 'Ада', 'user': {'name': 'Боб', 'tags': ['a', 'b']}}
        self.assertEqual(self.r('{{name}}, {{user.name}}, {{user.tags.1}}', data), 'Ада, Боб, b')

    def test_spaces_inside_tag_are_allowed(self):
        self.assertEqual(self.r('{{ name }}', {'name': 'x'}), 'x')

    def test_default(self):
        self.assertEqual(self.r('{{who|никто}}'), 'никто')
        self.assertEqual(self.r('{{who|никто}}', {'who': 'Ада'}), 'Ада')

    def test_missing_policy(self):
        self.assertEqual(self.r('a {{nope}} b'), 'a {{nope}} b')                   # keep — по умолчанию
        empty = dataclasses.replace(DEFAULT, missing_policy='empty')
        self.assertEqual(self.r('a {{nope}} b', options=empty), 'a  b')
        with self.assertRaises(RenderMissingKeyError):
            self.r('a {{nope}} b', options=STRICT)
        with self.assertRaises(ValueError):
            dataclasses.replace(DEFAULT, missing_policy='skip')

    def test_values_are_inert(self):
        self.assertEqual(self.r('{{x}}', {'x': '{{y}} {a|b} {{{'}, ), '{{y}} {a|b} {{{')

    def test_reserved_root_names_in_data_are_refused(self):
        for key in ('jinja_data', 'global', 'Global_x', 'GLOBALS', 'now', 'Nowhere', 'this', '@index', '@x'):
            with self.assertRaises(RenderReservedNameError, msg=key):
                self.r('x', {key: 1})

    def test_triple_braces_are_literals(self):
        self.assertEqual(self.r('a {{{b}}} c'), 'a {b} c')
        self.assertEqual(self.r('{{{ {{x}} }}}', {'x': 1}), '{ 1 }')
        self.assertEqual(self.r('{{{{x}}}}', {'x': 1}), '{{x}}')             # строго: {{{ + {x + }}} + }

    def test_raw_block(self):
        self.assertEqual(self.r('{{#raw}}{{x}} {a|b} {{#if y}}{{/raw}}!', {'x': 1}), '{{x}} {a|b} {{#if y}}!')

    def test_single_brace_without_pipe_is_text(self):
        self.assertEqual(self.r('{"a": 1, "b": {"c": 2}}'), '{"a": 1, "b": {"c": 2}}')
        self.assertEqual(self.r('a } b { c'), 'a } b { c')
        self.assertEqual(self.r('x | y'), 'x | y')

    def test_flags_switch_worlds_off(self):
        self.assertEqual(self.r('{{name}} {a|a}', {'name': 'N'}, VARIANTS_ONLY), '{{name}} a')
        self.assertEqual(self.r('{{name}} {a|b}', {'name': 'N'}, TEMPLATE_ONLY), 'N {a|b}')

    def test_clear_space(self):
        options = dataclasses.replace(DEFAULT, clear_space=True)
        self.assertEqual(self.r('Привет , мир ! Как дела ?', options=options), 'Привет, мир! Как дела?')

    def test_syntax_errors_carry_the_position(self):
        for template, line in (('{{#if x}}без конца', 1), ('a\nb\n{{/each}}', 3), ('{{#each xs}}{{/if}}', 1),
                               ('{{#if}}x{{/if}}', 1), ('{{ name', 1), ('{{#lod}}a{{#or}}b', 1)):
            with self.assertRaises(TemplateSyntaxError, msg=template) as caught:
                self.r(template, {'x': 1, 'xs': []})
            self.assertEqual(caught.exception.line, line, template)
            self.assertIsInstance(caught.exception.column, int)

    def test_a_stray_brace_in_an_iif_tree_is_an_error_at_its_place(self):
        """ТЗ 1.15ж, пакет 4.14 (R-04): лишняя `}` в дереве `{{#iif}}` — ошибка синтаксиса с её позицией, не молчаливое
        прощение (раньше счётчик скобок просто не уходил ниже нуля)."""
        template = '{{#iif x\n[tree]\nkind = "any"\n}\n}}да{{/iif}}'
        with self.assertRaises(TemplateSyntaxError) as caught:
            self.r(template, {'x': 1})
        self.assertEqual(caught.exception.line, 4, 'строка лишней скобки')
        self.assertEqual(caught.exception.column, 1)

    def test_nesting_depth_is_bounded(self):
        template = '{{#if x}}' * 300 + 'y' + '{{/if}}' * 300
        with self.assertRaises(TemplateSyntaxError):
            self.r(template, {'x': True})
        # 200 уровней разбираются; рендер такой глубины стоит Σ⌈1.11^уровень⌉ ≈ 1.1·10¹⁰ — бюджет нужен больше.
        deep = dataclasses.replace(DEFAULT, serotonin=10 ** 12)
        self.assertEqual(self.r('{{#if x}}' * 200 + 'y' + '{{/if}}' * 200, {'x': True}, deep), 'y')

    def test_data_must_be_a_dict(self):
        with self.assertRaises(TypeError):
            self.r('x', ['не', 'словарь'])
