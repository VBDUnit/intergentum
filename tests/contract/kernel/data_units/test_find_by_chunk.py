# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Восходящий поиск сообщения по чанку (решение владельца 03.11; арх 040 §3.2): видимое имя чанка целиком и строка его
идентификатора (начинается / оканчивается / содержит) — декларативными полями `MessagePredicate`; ближайший — свежие
раньше старых, нижняя лента раньше верхней; `matching_chunk` отдаёт сам чанк."""
from kernel.activities.model import BinaryChunkLookup
from kernel.entities.chunks import TextChunk
from kernel.entities.identifiers import ChunkId, new_identifier_with_custom_tail
from kernel.entities.message import Message
from kernel.entities.predicates import (ID_CONTAINS, ID_ENDS_WITH, ID_STARTS_WITH, MessagePredicate, PredicateError,
                                        SearchOptions)
from kernel.modules.context import ModuleContext
from tests.contract.kernel.data_units._support import UnitsContractCase, as_activity, as_module


class FindByChunkTest(UnitsContractCase):
    def _put(self, kernel, activity_id, name, data):
        acts = kernel.activities
        chunk = acts.kernel_create_binary_chunk_from_bytes_atomic(
            data, extension='pdf', identifier=new_identifier_with_custom_tail('chunk', name))
        with as_module('a'):
            acts.kernel_add_message_atomic(activity_id, Message((chunk,)))
        return chunk

    def _tree(self, kernel):
        acts = kernel.activities
        room_id, root = self.room(kernel)
        tool_id = self.tool(kernel, root)
        from kernel.entities.activity import AgentActivityParams
        with as_activity('tester', tool_id, room_id):
            grandchild = acts.kernel_create_agent_activity_atomic(room_id, AgentActivityParams())
        return root, tool_id, grandchild

    def test_visible_name_found_nearest_up_the_lineage(self):
        kernel = self.make_units_kernel()
        acts = kernel.activities
        root, tool_id, grandchild = self._tree(kernel)
        old = self._put(kernel, root, 'отчёт', b'old')
        self._put(kernel, root, 'другое', b'x')
        near = self._put(kernel, tool_id, 'отчёт', b'near')
        predicate = MessagePredicate(chunk_name='отчёт.pdf')
        with as_module('a'):
            activity_id, message = acts.kernel_find_message_ascending_atomic(grandchild, predicate, SearchOptions())
            self.assertEqual(activity_id, tool_id)
            self.assertIs(predicate.matching_chunk(message), near)
            everywhere = acts.kernel_collect_messages_ascending_atomic(grandchild, predicate, SearchOptions())
        self.assertEqual([predicate.matching_chunk(m) for _, m in everywhere], [near, old])
        with as_module('a'):
            self.assertIsNone(acts.kernel_find_message_ascending_atomic(
                grandchild, MessagePredicate(chunk_name='нет.pdf'), SearchOptions()))

    def test_identifier_starts_ends_contains(self):
        kernel = self.make_units_kernel()
        acts = kernel.activities
        root, _tool_id, _grandchild = self._tree(kernel)
        chunk = self._put(kernel, root, 'отчёт', b'body')
        value = chunk.id.value
        with as_module('a'):
            for condition, part in ((ID_STARTS_WITH, value[:6]), (ID_ENDS_WITH, value[-6:]),
                                    (ID_CONTAINS, value[3:9])):
                with self.subTest(condition=condition):
                    predicate = MessagePredicate(chunk_id_condition=condition, chunk_id_value=part)
                    found = acts.kernel_find_message_ascending_atomic(root, predicate, SearchOptions())
                    self.assertIsNotNone(found)
                    self.assertIs(predicate.matching_chunk(found[1]), chunk)
            self.assertIsNone(acts.kernel_find_message_ascending_atomic(
                root, MessagePredicate(chunk_id_condition=ID_STARTS_WITH, chunk_id_value=value[-6:] + 'zz'),
                SearchOptions()))
            # оба чанковых условия — про один и тот же чанк
            both = MessagePredicate(chunk_name='отчёт.pdf', chunk_id_condition=ID_ENDS_WITH, chunk_id_value='nomatch')
            self.assertIsNone(acts.kernel_find_message_ascending_atomic(root, both, SearchOptions()))

    def test_bad_chunk_conditions_are_refused(self):
        for arguments in ({'chunk_name': ''}, {'chunk_id_value': ''}, {'chunk_id_condition': 'regex',
                                                                         'chunk_id_value': 'a'}):
            with self.subTest(arguments=arguments):
                with self.assertRaises(PredicateError):
                    MessagePredicate(**arguments)
        self.assertIsNone(MessagePredicate(meta_key='k').matching_chunk(None))

    def test_full_binary_reference_selects_bytes_from_the_right_feed(self):
        kernel = self.make_units_kernel()
        root, parent, child = self._tree(kernel)
        lookup = ModuleContext(kernel, kernel.modules, 'tester').kernel_resolve_binary_chunk_atomic
        versions = [(self._put(kernel, location, 'scene', data), data)
                    for location, data in ((root, b'first'), (parent, b'second'), (child, b'third'))]
        for chunk, data in versions:
            self.assertEqual(chunk.visible_name, 'scene.pdf')
            reference = f'{chunk.id.value}.pdf'
            self.assertEqual(lookup(child, reference.swapcase()), BinaryChunkLookup(chunk))
            self.assertEqual(bytes(lookup(child, reference).chunk.try_read_all()), data)
            for missing in (chunk.id.value, chunk.visible_name, reference + 'x'):
                self.assertEqual(lookup(child, missing), BinaryChunkLookup(None))

        text = TextChunk('only text')
        with as_module('tester'):
            kernel.activities.kernel_add_message_atomic(child, Message((text,)))
        self.assertEqual(lookup(child, f'{text.id.value}.{text.extension}'), BinaryChunkLookup(None))

    def test_binary_reference_identity_and_case_collisions(self):
        kernel = self.make_units_kernel()
        root, parent, child = self._tree(kernel)
        acts = kernel.activities
        lookup = ModuleContext(kernel, kernel.modules, 'tester').kernel_resolve_binary_chunk_atomic
        # These two valid base64url tails decode to different filenames (AAA and AA[).
        head = ChunkId.generate().value
        a = acts.kernel_create_binary_chunk_from_bytes_atomic(
            b'a', extension='bin', identifier=ChunkId(head + '__QUFB'))
        b = acts.kernel_create_binary_chunk_from_bytes_atomic(
            b'b', extension='bin', identifier=ChunkId(head + '__QUFb'))
        reference = f'{a.id.value}.bin'
        with as_module('tester'):
            acts.kernel_add_message_atomic(root, Message((a,)))
            acts.kernel_add_message_atomic(parent, Message((a,)))
            sibling = self.tool(kernel, root)
            acts.kernel_add_message_atomic(sibling, Message((b,)))
            _, inner = self.room(kernel, emitter=parent)
            acts.kernel_add_message_atomic(inner, Message((b,)))
            self.assertEqual(lookup(child, reference), BinaryChunkLookup(a))
            self.assertEqual(lookup(inner, reference), BinaryChunkLookup(b))
            acts.kernel_add_message_atomic(child, Message((b,)))
            self.assertEqual(lookup(child, reference), BinaryChunkLookup(None, ambiguous=True))
            self.assertEqual(lookup(child, f'{b.id.value}.bin'), BinaryChunkLookup(None, ambiguous=True))

        _, separate = self.room(kernel)
        with as_module('tester'):
            acts.kernel_add_message_atomic(separate, Message((a, b)))
        self.assertEqual(lookup(separate, reference), BinaryChunkLookup(None, ambiguous=True))

    def test_binary_reference_visibility_ends_at_branch_and_room(self):
        kernel = self.make_units_kernel()
        root, parent, child = self._tree(kernel)
        sibling = self.tool(kernel, root)
        _, inner = self.room(kernel, emitter=parent)
        chunk = self._put(kernel, sibling, 'map', b'sibling')
        reference = f'{chunk.id.value}.pdf'
        lookup = ModuleContext(kernel, kernel.modules, 'tester').kernel_resolve_binary_chunk_atomic
        self.assertEqual(lookup(child, reference), BinaryChunkLookup(None))
        self.assertEqual(lookup(inner, reference), BinaryChunkLookup(None))
        with as_module('tester'):
            kernel.activities.kernel_add_message_atomic(root, Message((chunk,)))
        self.assertEqual(lookup(inner, reference), BinaryChunkLookup(None))
        self.assertEqual(lookup(child, reference), BinaryChunkLookup(chunk))
