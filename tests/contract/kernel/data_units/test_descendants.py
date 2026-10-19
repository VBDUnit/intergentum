# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Потомки по родословной в комнате (заход К-5 ТЗ 2.6; вердикт В4 (б)): индекс детей знает только прямых живых
детей и теряет внуков, рождённых через умерший тул-посредник (`create_agent`); дверь ядра находит всех живых потомков
по карточкам родословной в пределах комнаты — один проход по реестру под замком вместо прохода в каждом модуле.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
from kernel.activities.errors import ActivityNotFoundError
from kernel.entities.activity import AgentActivityParams, ToolLaunchParams
from tests._support.frames import as_activity, as_module
from tests.contract.kernel.data_units._support import UnitsContractCase


class DescendantsTest(UnitsContractCase):
    def setUp(self):
        super().setUp()
        self.kernel = self.make_units_kernel()
        self.acts = self.kernel.activities
        self.room_id, self.root = self.room(self.kernel)

    def _agent_via(self, emitter_id, room_id):
        with as_activity('tester', emitter_id, room_id):
            return self.acts.kernel_create_agent_activity_atomic(room_id, AgentActivityParams())

    def test_descendants_survive_a_dead_intermediary_and_the_children_index_does_not(self):
        tool_id = self.tool(self.kernel, self.root, 'create_agent')
        grandchild = self._agent_via(tool_id, self.room_id)
        great = self._agent_via(grandchild, self.room_id)
        with as_module('tester'):
            self.acts.kernel_delete_activity_atomic(tool_id)
        self.assertEqual(self.acts.kernel_get_child_activities_atomic(self.root), (), 'индекс детей: посредник умер')
        self.assertEqual(set(self.acts.kernel_get_descendants_atomic(self.root)), {grandchild, great})
        self.assertEqual(self.acts.kernel_get_descendants_atomic(grandchild), (great,))
        self.assertEqual(self.acts.kernel_get_descendants_atomic(great), ())

    def test_only_live_activities_are_returned(self):
        child = self._agent_via(self.root, self.room_id)
        grandchild = self._agent_via(child, self.room_id)
        with as_module('tester'):
            self.acts.kernel_delete_activity_atomic(grandchild)
        self.assertEqual(self.acts.kernel_get_descendants_atomic(self.root), (child,))

    def test_horizon_is_the_room_nested_room_is_a_leaf(self):
        child = self._agent_via(self.root, self.room_id)
        with as_activity('tester', child, self.room_id):
            inner_room = self.acts.kernel_create_agent_room_atomic(child, AgentActivityParams())
        inner_root = self.acts.kernel_get_activity_info_atomic(inner_room).root_activity_id
        inner_agent = self._agent_via(inner_root, inner_room)
        found = set(self.acts.kernel_get_descendants_atomic(self.root))
        self.assertIn(child, found)
        self.assertIn(inner_room, found, 'вложенная комната — лист дерева потомков')
        self.assertNotIn(inner_root, found, 'внутрь комнаты дверь не заходит')
        self.assertNotIn(inner_agent, found)
        self.assertEqual(set(self.acts.kernel_get_descendants_atomic(inner_room)), {inner_root, inner_agent},
                         'у комнаты потомки — все её живые жильцы')

    def test_siblings_and_ancestors_are_not_descendants(self):
        child = self._agent_via(self.root, self.room_id)
        sibling = self._agent_via(self.root, self.room_id)
        grandchild = self._agent_via(child, self.room_id)
        self.assertEqual(self.acts.kernel_get_descendants_atomic(child), (grandchild,))
        self.assertNotIn(sibling, self.acts.kernel_get_descendants_atomic(child))
        self.assertNotIn(self.root, self.acts.kernel_get_descendants_atomic(child))
        self.assertNotIn(child, self.acts.kernel_get_descendants_atomic(child), 'сам себе не потомок')

    def test_tool_activities_count_as_descendants(self):
        child = self._agent_via(self.root, self.room_id)
        tool_id = self.tool(self.kernel, child, 'dummy_tool')
        self.assertEqual(set(self.acts.kernel_get_descendants_atomic(self.root)), {child, tool_id})

    def test_unknown_activity_is_an_error(self):
        from kernel.entities.identifiers import AgentActivityId
        with self.assertRaises(ActivityNotFoundError):
            self.acts.kernel_get_descendants_atomic(AgentActivityId.generate())
