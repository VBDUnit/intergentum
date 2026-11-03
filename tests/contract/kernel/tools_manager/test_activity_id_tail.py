# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Хвост идентификатора создаваемой активности (решение владельца 03.11): поле `id_tail` у `AgentActivityParams` и
`ToolLaunchParams` — хвост автора доезжает до id агента, тула и корня комнаты (`custom_tail` отдаёт его обратно);
без хвоста — обычный id; битый хвост — `ValueError` при сборке параметров, мир не тронут; запись параметров с хвостом и
без — круговая, без хвоста байты прежние."""
from kernel.entities.activity import AgentActivityParams, ToolLaunchParams
from kernel.entities.identifiers import custom_tail
from kernel.serialization.structural import KernelUnpackContext, PackContext
from tests.contract.kernel.structural_serialization._support import modes
from tests.contract.kernel.tools_manager._support import ToolsAsyncContractCase, as_module


class ActivityIdTailTest(ToolsAsyncContractCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.kernel = self.make_tools_kernel()
        self.room_id, self.root = self.room(self.kernel)
        self.register(self.kernel, 'tail_probe')

    def test_agent_gets_the_tail(self):
        with as_module('tester'):
            agent = self.kernel.activities.kernel_create_agent_activity_atomic(
                self.room_id, AgentActivityParams(id_tail='writer'))
        self.assertTrue(agent.value.startswith('agent_'))
        self.assertEqual(custom_tail(agent), 'writer')
        self.assertTrue(self.kernel.activities.kernel_activity_exists_atomic(agent))

    def test_tool_gets_the_tail_and_plain_stays_plain(self):
        tailed = self.launch(self.kernel, self.root, 'tail_probe', id_tail='лимит длины')
        plain = self.launch(self.kernel, self.root, 'tail_probe')
        self.assertTrue(tailed.value.startswith('tool_'))
        self.assertEqual(custom_tail(tailed), 'лимит длины')
        self.assertIsNone(custom_tail(plain))
        self.assertNotIn('__', plain.value)

    def test_room_root_gets_the_tail_of_root_params(self):
        with as_module('tester'):
            room = self.kernel.activities.kernel_create_tool_room_atomic(
                self.root, ToolLaunchParams('tail_probe', id_tail='self'))
            agent_room = self.kernel.activities.kernel_create_agent_room_atomic(
                self.root, AgentActivityParams(id_tail='boss'))
        root = self.kernel.activities.kernel_find_activity_atomic(room).root_id
        agent_root = self.kernel.activities.kernel_find_activity_atomic(agent_room).root_id
        self.assertEqual(custom_tail(root), 'self')
        self.assertEqual(custom_tail(agent_root), 'boss')
        self.assertIsNone(custom_tail(room), 'хвост — у корня, не у комнаты')

    def test_bad_tail_is_refused_before_anything_is_born(self):
        before = len(self.kernel.activities.kernel_get_descendants_atomic(self.room_id))
        for bad in ('', 'a__b', '..', 'a/b', 'x' * 1000, 5):
            with self.subTest(tail=bad):
                with self.assertRaises((ValueError, TypeError)):
                    AgentActivityParams(id_tail=bad)
                with self.assertRaises((ValueError, TypeError)):
                    ToolLaunchParams('tail_probe', id_tail=bad)
        self.assertEqual(len(self.kernel.activities.kernel_get_descendants_atomic(self.room_id)), before)

    async def test_params_round_trip_with_and_without_tail(self):
        cases = (ToolLaunchParams('tail_probe', (('a', 'b'),), id_tail='node'), ToolLaunchParams('tail_probe'),
                 AgentActivityParams(id_tail='writer'), AgentActivityParams())
        for params in cases:
            with self.subTest(params=params):
                context = PackContext(modes(), kernel=self.kernel)
                record = await context.pack_value_async(params)
                restored = KernelUnpackContext(self.kernel).unpack_non_atomic(record)
                self.assertEqual(restored, params)
                self.assertEqual(restored.id_tail, params.id_tail)
                expected = (6 if isinstance(params, ToolLaunchParams) else 4) if params.id_tail else \
                    (5 if isinstance(params, ToolLaunchParams) else 3)
                self.assertEqual(len(record.fields), expected, 'без хвоста — прежняя запись')
