# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`chunk.each_asserts` (ТЗ `TZ_kernel_attachments_each` 02.11; решение владельца 02.11): аргумент-вложения тула
приходит в проверку одним чанком или кортежем чанков (распознаватель); одно утверждение проверяет обе формы — число
вложений от `min` до `max` и вложенное дерево над каждым, без двух веток с одинаковым деревом в каждом праве."""
from kernel.entities.chunks import TextChunk
from kernel.rules import CheckContext
from tests.contract.kernel.rules_engine._support import RulesContractCase

NAME = 'chunk.each_asserts'
SHORT = {'assert': 'chunk.is_text_with_length_in_range', 'min': 1, 'max': 5}


def spec(low, high, inner=SHORT):
    return {'assert': NAME, 'min': low, 'max': high, 'inner': inner}


class ChunkEachTest(RulesContractCase):
    def setUp(self):
        super().setUp()
        self.kernel = self.make_rules_kernel()

    def holds(self, tree_spec, value, language=None):
        return self.check(self.kernel, tree_spec, value, CheckContext(language=language))

    def test_one_chunk_is_one_attachment(self):
        self.assertIs(self.holds(spec(1, 16), TextChunk('abc')), True)
        reason = self.holds(spec(1, 16), TextChunk('too long text'))
        self.assertIsNot(reason, True)
        self.assertIsNot(self.holds(spec(2, 16), TextChunk('abc')), True, 'одно вложение — это одно, не два')

    def test_a_tuple_counts_and_checks_each(self):
        self.assertIs(self.holds(spec(1, 16), (TextChunk('a'), TextChunk('bb'))), True)
        self.assertIs(self.holds(spec(1, 16), tuple(TextChunk('a') for _ in range(16))), True)
        self.assertIsNot(self.holds(spec(1, 16), tuple(TextChunk('a') for _ in range(17))), True, 'больше max')
        self.assertIsNot(self.holds(spec(1, 16), (TextChunk('a'), TextChunk('too long text'))), True, 'второй не X')
        self.assertIs(self.holds(spec(1, 16), [TextChunk('a'), TextChunk('b')]), True, 'список — тоже набор')

    def test_an_empty_set_passes_only_when_zero_is_allowed(self):
        self.assertIs(self.holds(spec(0, 3), ()), True)
        self.assertIsNot(self.holds(spec(1, 3), ()), True)

    def test_not_a_chunk_is_a_failure_not_an_exception(self):
        reason = self.holds(spec(1, 16), (TextChunk('a'), 'b'))
        self.assertIsNot(reason, True)
        self.assertIn('2', str(reason), 'причина называет номер элемента')
        for value in ('abc', 1992, None, {'a': TextChunk('a')}):
            with self.subTest(value=value):
                self.assertIsNot(self.holds(spec(1, 16), value), True)

    def test_sync_when_the_inner_is_sync(self):
        tree = self.parse(self.kernel, spec(1, 16))
        self.assertTrue(tree.is_sync_allowed)

    def test_an_async_inner_is_carried_like_in_list_each(self):
        import asyncio
        png = self.kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(b'\x89PNG' + b'\x00' * 40)
        inner = {'assert': 'chunk.binary_asserts', 'inner': {'assert': 'bytes.starts_with', 'sequence': '89 50 4E 47'}}
        tree = self.parse(self.kernel, spec(1, 4, inner))
        self.assertTrue(tree.has_async_nodes, 'асинхронный узел внутри — дерево его несёт (как list.each)')
        self.assertIs(asyncio.run(tree.check_async((png, png), CheckContext())), True)
        self.assertIsNot(asyncio.run(tree.check_async((png, TextChunk('a')), CheckContext())), True)

    def test_parameters_are_required(self):
        from kernel.rules.errors import AssertionTreeError
        for broken in ({'assert': NAME, 'min': 1, 'inner': SHORT}, {'assert': NAME, 'max': 1, 'inner': SHORT},
                       {'assert': NAME, 'min': 1, 'max': 2}):
            with self.subTest(broken=broken), self.assertRaises(AssertionTreeError):
                self.kernel.rules.kernel_parse_assertion_tree_non_atomic(broken, 'structure', strict=True)

    def test_prose_in_both_languages(self):
        tree = self.parse(self.kernel, spec(1, 16))
        self.assertIn('16', tree.prose('ru'))
        self.assertIn('16', tree.prose('en'))
        self.assertIn('вложени', tree.prose('ru'))
        self.assertIn('attachment', tree.prose('en'))
