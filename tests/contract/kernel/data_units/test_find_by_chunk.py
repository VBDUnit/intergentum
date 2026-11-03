# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Восходящий поиск сообщения по чанку (решение владельца 03.11; арх 040 §3.2): видимое имя чанка целиком и строка его
идентификатора (начинается / оканчивается / содержит) — декларативными полями `MessagePredicate`; ближайший — свежие
раньше старых, нижняя лента раньше верхней; `matching_chunk` отдаёт сам чанк."""
from kernel.entities.identifiers import new_identifier_with_custom_tail
from kernel.entities.message import Message
from kernel.entities.predicates import (ID_CONTAINS, ID_ENDS_WITH, ID_STARTS_WITH, MessagePredicate, PredicateError,
                                        SearchOptions)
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
