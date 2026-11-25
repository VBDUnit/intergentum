# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд TyphonLight: утверждения, эффекторы, публичные функции (ТЗ §13 п.6, 7; арх §8, §9, §11)."""
import unittest

from kernel.entities.chunks import TextChunk
from kernel.rules import CheckContext
from kernel.rules.errors import AsyncAssertionInSyncCheckError
from tests._support.frames import as_module
from tests.stand.typhon_light._support import MODULE, TyphonStandCase


class AssertionsTest(TyphonStandCase):
    def tree(self, spec):
        return self.kernel.rules.kernel_parse_assertion_tree_non_atomic(spec, format='structure', strict=True)

    async def check(self, spec, argument):
        return await self.tree(spec).check_async(argument, CheckContext(reason_depth=-1, language='en'))

    async def test_true_reason_and_exception_outcomes(self):
        spec = {'assert': 'typhon.regex_fullmatch', 'pattern': r'\d{4}-\d\d'}
        self.assertIs(await self.check(spec, '2024-05'), True)
        reason = await self.check(spec, '2024-5')
        self.assertIsNot(reason, True)
        self.assertIn('does not match', str(reason))
        with self.assertRaises(Exception) as caught:
            await self.check({'assert': 'typhon.regex_search', 'pattern': '('}, 'x')
        self.assertEqual(getattr(caught.exception, 'kind', None) or caught.exception.__cause__.kind, 'syntax')
        self.assertEqual(len(self.notifications(self.kernel, code='typhon_light.assertion_failed_by_error')), 1)

    async def test_expressions_code_and_global_vars_copies(self):
        with as_module('tester'):
            self.kernel.globals.kernel_global_set_atomic('allowed_prefix', 'ab')
        expression = {'assert': 'typhon.expression_is_true', 'expression': 'value.startswith(global_vars["allowed_prefix"])'}
        self.assertIs(await self.check(expression, 'abc'), True)
        self.assertIsNot(await self.check(expression, 'xbc'), True)
        code = {'assert': 'typhon.code_is_true', 'code': 'n = len(value)\nall([c in "abc" for c in value]) and n < 5'}
        self.assertIs(await self.check(code, 'cab'), True)
        self.assertIsNot(await self.check(code, 'cabd'), True)
        with self.assertRaises(Exception):
            await self.check({'assert': 'typhon.expression_is_true', 'expression': '1 / 0'}, 'x')

    async def test_composites_check_nested_tree(self):
        transformed = {'assert': 'typhon.regex_transformed_asserts', 'pattern': r'\D', 'replacement': '',
                       'inner': {'assert': 'any.value_in', 'values': ['123']}}
        self.assertIs(await self.check(transformed, '1-2-3'), True)
        self.assertIsNot(await self.check(transformed, '1-2-4'), True)
        group = {'assert': 'typhon.regex_named_group_asserts', 'pattern': r'(?P<n>\d+)', 'group': 'n',
                 'inner': {'assert': 'any.value_in', 'values': ['42']}}
        self.assertIs(await self.check(group, 'x 42 y'), True)
        mapped = {'assert': 'typhon.list_mapped_by_expression_asserts', 'expression': 'value * 2',
                  'inner': {'assert': 'list.size_in_range', 'min': 3, 'max': 3}}
        self.assertIs(await self.check(mapped, [1, 2, 3]), True)
        by_code = {'assert': 'typhon.set_mapped_by_code_asserts', 'code': 'value % 2',
                   'inner': {'assert': 'list.size_in_range', 'min': 2, 'max': 2}}
        self.assertIsNot(await self.check(by_code, {1, 2, 3}), True, 'множество {1, 0} — не список')

    async def test_getattr_in_expression_and_code_assertions(self):
        expression = {'assert': 'typhon.expression_is_true',
                      'expression': 'getattr(tre.search("a", value), "string", "") == value'}
        self.assertIs(await self.check(expression, 'abc'), True)
        self.assertIsNot(await self.check(expression, 'xyz'), True)
        code = {'assert': 'typhon.code_is_true', 'code': 'field = "p" + "i"\ngetattr(math, field) > value'}
        self.assertIs(await self.check(code, 3), True)
        self.assertIsNot(await self.check(code, 4), True)

    async def test_sync_check_refuses_typhon_node(self):
        tree = self.tree({'assert': 'typhon.regex_search', 'pattern': 'a'})
        self.assertFalse(tree.is_sync_allowed)
        with self.assertRaises(AsyncAssertionInSyncCheckError):
            tree.check('abc')

    async def test_completes_and_bytes_search(self):
        completes = {'assert': 'typhon.regex_completes', 'pattern': '(a+)+$'}
        self.assertIs(await self.check(completes, 'aaa'), True)
        self.assertIsNot(await self.check(completes, 'a' * 60 + 'b'), True)
        found = {'assert': 'typhon.regex_bytes_search', 'pattern': b'\x00\xff'.hex()}
        self.assertIs(await self.check(found, b'ab\x00\xffcd'), True)
        self.assertIsNot(await self.check(found, b'abcd'), True)


class EffectorsTest(TyphonStandCase):
    def effector(self, name):
        return self.kernel.multimodal.kernel_get_effector_atomic(name)

    async def test_analyzer_gives_number_and_processor_gives_content(self):
        chunk = TextChunk('a1b22c333', type_hint='text/plain')
        with as_module('tester'):
            count = await self.effector('analyzer_text_regex_count').invoke_async(chunk, {'pattern': r'\d+'})
            sub = await self.effector('processor_text_regex_sub').invoke_async(chunk, {'pattern': r'\d', 'replacement': '#'})
            length = await self.effector('analyzer_any_typhon_expression').invoke_async(chunk, {'expression': 'len(value)'})
            doubled = await self.effector('processor_any_typhon_code').invoke_async(chunk, {'code': 'value.encode() * 2'})
        self.assertEqual(count, {'value': 3})
        self.assertEqual(sub.text, 'a#b##c###')
        self.assertEqual(length, {'value': 9})
        self.assertEqual(doubled.size, 18, 'байты результатом — бинарный чанк')
        self.assert_no_warnings(self.kernel)

    async def test_getattr_in_expression_effector(self):
        chunk = TextChunk('abc', type_hint='text/plain')
        with as_module('tester'):
            result = await self.effector('analyzer_any_typhon_expression').invoke_async(
                chunk, {'expression': 'len(getattr(tre.search("b", value), "string", ""))'})
        self.assertEqual(result, {'value': 3})
        self.assert_no_warnings(self.kernel)


class PublicFunctionsTest(TyphonStandCase):
    async def call(self, function, *args, **kwargs):
        with as_module('caller'):
            return await self.kernel.modules.kernel_call_module_function_async(MODULE, function, *args, **kwargs)

    async def test_regex_family_by_the_mandatory_procedure(self):
        self.assertTrue(self.kernel.modules.kernel_module_exists_atomic(MODULE))
        snapshot = await self.call('typhon_regex_search', r'(?P<y>\d{4})', 'in 2024', flags='IGNORECASE')
        self.assertEqual(snapshot['groupdict'], {'y': '2024'})
        self.assertEqual(await self.call('typhon_regex_subn', 'a', 'b', 'aaa'), ('bbb', 3))
        self.assertEqual(await self.call('typhon_regex_escape', 'a.b'), 'a\\.b')
        with self.assertRaises(Exception) as caught:
            await self.call('typhon_regex_search', '(', 'x')
        self.assertEqual(caught.exception.kind, 'syntax')
        names = {f.name for f in self.kernel.modules.kernel_get_module_public_functions_atomic(MODULE)}
        self.assertFalse(any('run' in name or 'code' in name for name in names), 'функции исполнения кода нет')


if __name__ == '__main__':
    unittest.main()
