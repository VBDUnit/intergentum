# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Записки агентам о новой и снятой связи (решение владельца 03.11): одна записка каждому агенту-концу, один раз;
двусторонняя — инициатор `from_activity_id` начинает (будит), второй ждёт (вставка в скоупе `inference.disable`);
односторонняя — отправителю «можешь писать» (будит), получателю «может тебе писать» (не будит); снятие — обоим, не
будит; повтор — без записок; одно направление уже было, второе добавили — разговор с инициатором `from`; тул-конец
записки не получает; на записке `no_forward`."""
from kernel.activities.manager import MESSAGE_ADDED_EVENTS
from kernel.activities.model import added_messages
from kernel.entities.meta import AREA_GLOBAL
from tests._support.frames import as_module
from tests.stand.graphs._support import GraphsStandCase


class NotesTest(GraphsStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.a, self.b = self.agent(), self.agent()
        self.notes = []
        for event in MESSAGE_ADDED_EVENTS:
            self.subscribe(self.kernel, event, self._keep_note, module='stand-notes')

    def _keep_note(self, payload):
        for activity_id, message in added_messages(payload):
            if activity_id not in (self.a, self.b):
                continue
            text = ''.join(chunk.text for chunk in message.chunks_non_atomic() if hasattr(chunk, 'text'))
            if text.startswith(('Каналы связи:', 'Communication channels:')):
                continue
            agent = self.acts.kernel_find_activity_atomic(activity_id)
            with as_module('stand-notes'):
                asleep = agent.meta.is_in_scope(AREA_GLOBAL, 'inference.disable')
            found, no_forward = message.meta.try_get(AREA_GLOBAL, 'no_forward')
            self.notes.append((activity_id, text, asleep, found and no_forward is True))
        return None

    def take(self):
        notes, self.notes = self.notes, []
        return {activity_id: (text, asleep, marked) for activity_id, text, asleep, marked in notes}, len(notes)

    async def add(self, first, second, direction=None):
        arguments = [('from_activity_id', first.value), ('to_activity_id', second.value), ('description', 'пиши')]
        if direction:
            arguments.append(('direction', direction))
        outcome = await self.tool(self.root, 'graph_add_edge', arguments)
        self.assertEqual(outcome.outcome, 'void', outcome.error_text)
        return outcome

    async def remove(self, first, second, direction=None):
        arguments = [('from_activity_id', first.value), ('to_activity_id', second.value)]
        if direction:
            arguments.append(('direction', direction))
        outcome = await self.tool(self.root, 'graph_remove_edge', arguments)
        self.assertEqual(outcome.outcome, 'void', outcome.error_text)
        return outcome

    async def test_both_one_initiator(self):
        await self.add(self.a, self.b, 'both')
        notes, count = self.take()
        self.assertEqual(count, 2, notes)
        text, asleep, marked = notes[self.a]
        self.assertIn(self.b.value, text)
        self.assertIn('send_message', text)
        self.assertIn('first' if 'first' in text else 'первым', text)
        self.assertFalse(asleep)
        self.assertTrue(marked)
        text, asleep, marked = notes[self.b]
        self.assertIn(self.a.value, text)
        self.assertTrue(asleep, 'второй не должен просыпаться')
        self.assertTrue(marked)
        self.assertNotEqual(notes[self.a][0], notes[self.b][0])
        await self.add(self.a, self.b, 'both')
        self.assertEqual(self.take()[1], 0, 'повтор — без записок')

    async def test_one_way(self):
        await self.add(self.a, self.b)
        notes, count = self.take()
        self.assertEqual(count, 2, notes)
        self.assertIn(self.b.value, notes[self.a][0])
        self.assertFalse(notes[self.a][1])
        self.assertIn(self.a.value, notes[self.b][0])
        self.assertTrue(notes[self.b][1])
        self.assertNotIn('пиши', notes[self.a][0], 'описание связи в записке не повторяется')

    async def test_second_direction_makes_dialog_with_from_as_initiator(self):
        """Как зовёт gui: X→Y уже есть, человек тянет двустороннюю от X — тул с `from = X`, `backward`."""
        await self.add(self.a, self.b)
        self.take()
        await self.add(self.a, self.b, 'backward')
        notes, count = self.take()
        self.assertEqual(count, 2, notes)
        self.assertFalse(notes[self.a][1], 'инициатор — from, его будим')
        self.assertTrue(notes[self.b][1])
        self.assertNotEqual(notes[self.a][0], notes[self.b][0])

    async def test_removal_notes_do_not_wake(self):
        await self.add(self.a, self.b, 'both')
        self.take()
        await self.remove(self.a, self.b, 'forward')
        notes, count = self.take()
        self.assertEqual(count, 2, notes)
        self.assertIn(self.b.value, notes[self.a][0])
        self.assertIn(self.a.value, notes[self.b][0])
        self.assertTrue(all(asleep and marked for _text, asleep, marked in notes.values()))
        await self.remove(self.a, self.b)
        notes, count = self.take()
        self.assertEqual(count, 2, notes)
        self.assertTrue(all(asleep for _text, asleep, _marked in notes.values()))
        await self.remove(self.a, self.b)
        self.assertEqual(self.take()[1], 0, 'снимать нечего — без записок')

    async def test_tool_end_gets_no_note(self):
        self.fake_calculate()
        node = self.launch(self.kernel, self.root, 'script_node_python_simple', (('script', '{message}'),))
        await self.add(self.a, node, 'both')
        notes, count = self.take()
        self.assertEqual(count, 1, notes)
        self.assertFalse(notes[self.a][1])
