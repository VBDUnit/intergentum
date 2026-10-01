# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Поиск по ключу меты — тот же декларативный предикат и та же траектория, что у восходящего поиска (ревизия
1.1–1.10, этап 5, F-03; арх 040 §3.2; навык `data-units` §12 п.6)."""
from kernel.entities.meta import AREA_GLOBAL
from kernel.entities.predicates import COND_EQUALS, COND_EXISTS, MessagePredicate, SearchOptions
from tests.contract.kernel.data_units._support import UnitsContractCase, as_activity, as_module, text_message


class FindByPredicateTest(UnitsContractCase):
    def _mark(self, kernel, activity_id, text, **meta):
        message = text_message(text)
        with as_module('a'):
            for key, value in meta.items():
                message.meta.set(AREA_GLOBAL, key, value)
            return kernel.activities.kernel_add_message_atomic(activity_id, message)

    def _tree(self, kernel):
        """Корневая → тул → внук; на каждой ленте по сообщению с `kind` в разном регистре и одно без ключа."""
        acts = kernel.activities
        room_id, root = self.room(kernel)
        self._mark(kernel, root, 'root-note', kind='Note')
        self._mark(kernel, root, 'root-plain')
        tool_id = self.tool(kernel, root)
        self._mark(kernel, tool_id, 'tool-note', kind='NOTE')
        self._mark(kernel, tool_id, 'tool-other', kind='other')
        from kernel.entities.activity import AgentActivityParams
        with as_activity('tester', tool_id, room_id):
            grandchild = acts.kernel_create_agent_activity_atomic(room_id, AgentActivityParams())
        self._mark(kernel, grandchild, 'gc-note', kind='note')
        self._mark(kernel, grandchild, 'gc-plain')
        return root, tool_id, grandchild

    @staticmethod
    def _texts(pairs):
        return [message.chunks_non_atomic()[0].text for _, message in pairs]

    def test_find_messages_equals_collect_on_own_feed(self):
        kernel = self.make_units_kernel()
        acts = kernel.activities
        root, tool_id, grandchild = self._tree(kernel)
        with as_module('a'):
            for backwards in (True, False):
                for value in ('note', 'NOTE', 'Note'):
                    found = acts.kernel_find_messages_atomic(tool_id, 'kind', value, backwards=backwards)
                    expected = acts.kernel_collect_messages_ascending_atomic(
                        tool_id, MessagePredicate(meta_key='kind', meta_condition=COND_EQUALS, meta_value=value),
                        SearchOptions(stop_at_start=True, backwards=backwards))
                    self.assertEqual(self._texts(found), self._texts(expected), (backwards, value))
                    self.assertEqual(self._texts(found), ['tool-note'])
                    self.assertEqual([message_id for message_id, m in found], [m.id for _, m in found])
                # `value=None` — «ключ существует».
                found = acts.kernel_find_messages_atomic(tool_id, 'kind', backwards=backwards)
                expected = acts.kernel_collect_messages_ascending_atomic(
                    tool_id, MessagePredicate(meta_key='kind', meta_condition=COND_EXISTS),
                    SearchOptions(stop_at_start=True, backwards=backwards))
                self.assertEqual(self._texts(found), self._texts(expected))
                self.assertEqual(sorted(self._texts(found)), ['tool-note', 'tool-other'])

    def test_find_in_lineage_equals_collect_ascending(self):
        kernel = self.make_units_kernel()
        acts = kernel.activities
        root, tool_id, grandchild = self._tree(kernel)
        with as_module('a'):
            found = acts.kernel_find_in_lineage_atomic(grandchild, 'kind', 'note')
            expected = acts.kernel_collect_messages_ascending_atomic(
                grandchild, MessagePredicate(meta_key='kind', meta_condition=COND_EQUALS, meta_value='note'),
                SearchOptions())
            self.assertEqual(self._texts(found), self._texts(expected))
            self.assertEqual(self._texts(found), ['gc-note', 'tool-note', 'root-note'])
            first = acts.kernel_find_in_lineage_atomic(grandchild, 'kind', 'note', first_only=True)
            self.assertEqual(self._texts(first), ['gc-note'])
            exists = acts.kernel_find_in_lineage_atomic(grandchild, 'kind')
            expected = acts.kernel_collect_messages_ascending_atomic(
                grandchild, MessagePredicate(meta_key='kind'), SearchOptions())
            self.assertEqual(self._texts(exists), self._texts(expected))
            self.assertEqual(len(exists), 4)

    def test_stop_at_start_limits_the_trajectory_to_the_start_feed(self):
        kernel = self.make_units_kernel()
        acts = kernel.activities
        root, tool_id, grandchild = self._tree(kernel)
        with as_module('a'):
            own = acts.kernel_collect_messages_ascending_atomic(grandchild, MessagePredicate(meta_key='kind'),
                                                                SearchOptions(stop_at_start=True))
            self.assertEqual(self._texts(own), ['gc-note'])
            self.assertEqual({activity_id for activity_id, _ in own}, {grandchild})
