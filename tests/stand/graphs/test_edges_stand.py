# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Связи (ТЗ graphs §2, §10 п.1–2): после `graph_add_edge` отправитель пишет адресату, посторонний — нет; `both` —
оба; снятие — больше нельзя; повтор — «уже было»; чужая комната без `_interroom` — отказ; проекция у агента."""
from kernel.entities.meta import AREA_GLOBAL
from tests.stand.graphs._support import GraphsStandCase


class EdgesTest(GraphsStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.a, self.b, self.c = self.agent(), self.agent(), self.agent()

    async def add(self, first, second, description='пиши, когда готово', direction=None, tool='graph_add_edge'):
        arguments = [('from_activity_id', first.value), ('to_activity_id', second.value),
                     ('description', description)]
        if direction:
            arguments.append(('direction', direction))
        return await self.tool(self.root, tool, arguments)

    async def remove(self, first, second, direction=None, tool='graph_remove_edge'):
        arguments = [('from_activity_id', first.value), ('to_activity_id', second.value)]
        if direction:
            arguments.append(('direction', direction))
        return await self.tool(self.root, tool, arguments)

    async def test_forward_link_gives_right_to_sender_only(self):
        self.assertFalse(self.can_write(self.a, self.b))
        outcome = await self.add(self.a, self.b)
        self.assertEqual(outcome.outcome, 'void', outcome.error_text)
        self.assertTrue(self.can_write(self.a, self.b), outcome.text)
        self.assertFalse(self.can_write(self.b, self.a))
        self.assertFalse(self.can_write(self.a, self.c))
        self.assertIn(self.b.value, self.channels(self.a))
        self.assertIsNone(self.channels(self.b))

    async def test_both_and_removal(self):
        await self.add(self.a, self.b, direction='both')
        self.assertTrue(self.can_write(self.a, self.b))
        self.assertTrue(self.can_write(self.b, self.a))
        outcome = await self.remove(self.a, self.b)
        self.assertEqual(outcome.outcome, 'void', outcome.error_text)
        self.assertFalse(self.can_write(self.a, self.b), outcome.text)
        self.assertFalse(self.can_write(self.b, self.a))
        self.assertIsNone(self.channels(self.a))

    async def test_two_targets_one_projection_and_partial_removal(self):
        await self.add(self.a, self.b, 'про факты')
        await self.add(self.a, self.c, 'про выводы')
        self.assertTrue(self.can_write(self.a, self.b))
        self.assertTrue(self.can_write(self.a, self.c))
        text = self.channels(self.a)
        self.assertIn('про факты', text)
        self.assertIn('про выводы', text)
        await self.remove(self.a, self.b, direction='forward')
        self.assertFalse(self.can_write(self.a, self.b))
        self.assertTrue(self.can_write(self.a, self.c))
        text = self.channels(self.a)
        self.assertNotIn('про факты', text)
        self.assertIn('про выводы', text)

    async def test_repeat_is_noop_and_new_description_replaces_line(self):
        await self.add(self.a, self.b, 'первое')
        first = await self.add(self.a, self.c, 'другое')
        self.assertFalse(first.message.meta.has(AREA_GLOBAL, 'tool_noop'))
        again = await self.add(self.a, self.b, 'первое')
        self.assertTrue(again.message.meta.get(AREA_GLOBAL, 'tool_noop'), again.text)
        await self.add(self.a, self.b, 'второе')
        text = self.channels(self.a)
        self.assertNotIn('первое', text)
        self.assertEqual(text.count(self.b.value), 1)

    async def test_other_room_needs_interroom(self):
        other_room, other_root = self.room(self.kernel)
        stranger = self.agent(other_room)
        outcome = await self.add(self.a, stranger)
        self.assertIn('graph_add_edge_interroom', outcome.text)
        self.assertFalse(self.allowed(self.a, 'send_message_interroom', {'target_activity_id': stranger.value}))
        outcome = await self.add(self.a, stranger, tool='graph_add_edge_interroom')
        self.assertEqual(outcome.outcome, 'void', outcome.error_text)
        self.assertTrue(self.allowed(self.a, 'send_message_interroom', {'target_activity_id': stranger.value}),
                        outcome.text)
        self.assertIn('send_message_interroom', self.channels(self.a))

    async def test_refusals(self):
        outcome = await self.add(self.a, self.a)
        self.assertIn('самой собой' if 'отказ' in outcome.text else 'itself', outcome.text)
        outcome = await self.add(self.a, self.b, '   ')
        self.assertFalse(self.can_write(self.a, self.b))
        outcome = await self.add(self.a, self.b, direction='sideways')
        self.assertIn('sideways', outcome.text)


class GuiRightsFileTest(GraphsStandCase):
    async def test_gui_rights_parse_and_admit_real_calls(self):
        """`.gui/rights/graphs.yaml`: строгий YAML ядра, деревья грузятся строго, настоящий вызов окна проходит,
        мусор в id — нет."""
        import os
        from tests.stand.graphs._support import module_set
        path = os.path.join(module_set(), 'graphs', '.gui', 'rights', 'graphs.yaml')
        with open(path, encoding='utf-8') as handle:
            rights = self.kernel.kernel_parse_strict_yaml_non_atomic(handle.read())[0]
        self.assertEqual({right['tool'] for right in rights}, {'graph_add_edge', 'graph_add_edge_interroom',
                                                               'graph_remove_edge', 'graph_remove_edge_interroom'})
        a, b = self.agent(), self.agent()
        values = {'from_activity_id': a.value, 'to_activity_id': b.value, 'description': 'пиши', 'direction': 'both'}
        for right in rights:
            for name, rule in right['arguments'].items():
                tree = self.kernel.rules.kernel_parse_assertion_tree_non_atomic(rule['constraint'], 'yaml', strict=True)
                self.assertIs(tree.check(values[name]), True, (right['tool'], name))
            self.assertIsNot(self.kernel.rules.kernel_parse_assertion_tree_non_atomic(
                right['arguments']['from_activity_id']['constraint'], 'yaml', strict=True).check('room_x; rm'), True)
