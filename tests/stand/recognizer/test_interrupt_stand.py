# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Прерывание тула чужим сообщением под слотом (канон v26.100, решение архитектора 26.10: концепт модуля «Вызов тула»,
арх модуля справочный блок §5 п.6, §15, §16): у тула в мете `interrupt_on_newer_message=true` → распознаватель
запоминает слот; чужое сообщение ниже слота (автор — не вызвавшая активность, не сообщение-ответ) → в ленту
инструментальной активности ложится `/interrupt` с метой `recognizer.interrupt=true` — один раз на слот; тул без
метки не прерывается; удаление тула вычёркивает запись; после снимка записи пересобираются."""
from kernel.entities.meta import AREA_SEMILOCAL
from sync.async_floor import AsyncManualResetEvent
from tests.stand.recognizer._support import RecognizerStandCase, TESTER, A, as_module
from tests._support.waiting import wait_until_async

CALL = '<tool_call>{{"name": "{name}", "arguments": {args}}}</tool_call>'
INTERRUPT_KEY = 'interrupt_on_newer_message'


def call(name, args='{"path": "a.txt"}'):
    return CALL.format(name=name, args=args)


class InterruptCase(RecognizerStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.kernel.kernel_attach_event_loop_non_atomic()
        self.gate = AsyncManualResetEvent(name='interrupt-stand-gate')
        self.addCleanup(self.gate.set)

        async def hold(**kwargs):
            await self.gate.try_wait_for(9)
            return 'done'
        self.register_tool('long_wait', hold, meta=((INTERRUPT_KEY, True),))
        self.register_tool('long_plain', hold)
        self.register_tool('read_file', hold)
        self.agent_id = self.agent()
        self.other = self.agent()
        for tool in ('long_wait', 'long_plain', 'read_file'):
            self.right(self.agent_id, tool)

    def tool_of(self, name):
        for child in self.acts.kernel_find_activity_atomic(self.agent_id).children_atomic():
            activity = self.acts.kernel_find_activity_atomic(child)
            if getattr(activity, 'tool_name', None) == name:
                return child
        return None

    def interrupts(self, tool_id):
        return [m for m in self.feed(tool_id) if self.meta_of(m).get('recognizer.interrupt') is True]

    async def quiet(self):
        await wait_until_async(lambda: False, 0.3)


class InterruptTest(InterruptCase):
    async def test_foreign_message_below_the_slot_interrupts_once(self):
        self.say(self.agent_id, call('long_wait'))
        tool_id = self.tool_of('long_wait')
        self.assertIsNotNone(tool_id)
        self.say(self.agent_id, 'от другого агента', author=self.other)
        self.assertTrue(await wait_until_async(lambda: self.interrupts(tool_id), 5))
        [message] = self.interrupts(tool_id)
        self.assertEqual(self.text_of(message), '/interrupt')
        meta = {(key.name, key.area, key.owner): value for key, value in message.meta}
        self.assertIs(meta[('recognizer.interrupt', AREA_SEMILOCAL, 'recognizer')], True)
        self.assertIs(self.meta_of(message).get('recognizer.scanned'), True, 'своё служебное не сканируется')
        self.say(self.agent_id, 'ещё одно чужое', author=self.other)
        await self.quiet()
        self.assertEqual(len(self.interrupts(tool_id)), 1, 'один раз на слот')

    async def test_own_message_and_neighbour_answer_do_not_interrupt(self):
        self.say(self.agent_id, call('long_wait') + '\n' + call('read_file'))
        tool_id = self.tool_of('long_wait')
        self.say(self.agent_id, 'моё собственное')
        await self.quiet()
        self.assertEqual(self.interrupts(tool_id), [], 'ответ соседнего вызова и своё сообщение — не чужое')

    async def test_tool_without_the_mark_is_not_interrupted(self):
        self.say(self.agent_id, call('long_plain'))
        tool_id = self.tool_of('long_plain')
        self.say(self.agent_id, 'чужое', author=self.other)
        await self.quiet()
        self.assertEqual(self.interrupts(tool_id), [])

    async def test_message_above_the_slot_does_not_count(self):
        first = self.say(self.agent_id, 'давнее')
        self.say(self.agent_id, call('long_wait'))
        tool_id = self.tool_of('long_wait')
        from kernel.entities.chunks import TextChunk
        from kernel.entities.message import Message
        with as_module(TESTER):
            self.acts.kernel_insert_message_after_atomic(self.agent_id, first,
                                                         Message((TextChunk('вставка выше'),), author=self.other))
        await self.quiet()
        self.assertEqual(self.interrupts(tool_id), [])

    async def test_deleted_tool_leaves_no_record(self):
        self.say(self.agent_id, call('long_wait'))
        tool_id = self.tool_of('long_wait')
        records = self.code('state').INTERRUPTS
        self.assertTrue(records.try_get(self.agent_id)[0])
        await self.acts.kernel_delete_activity_async(tool_id)
        self.assertFalse(records.try_get(self.agent_id)[0])
        self.say(self.agent_id, 'чужое', author=self.other)
        await self.quiet()


class RebuildTest(InterruptCase):
    async def test_records_are_rebuilt_from_live_tool_activities(self):
        """После снимка записи пересобираются: живые инструментальные активности тулов с ключом → их незаполненный слот
        в ленте вызвавшей (подписка на рождение с `restored`, разбор по «снимок загружен»)."""
        self.say(self.agent_id, call('long_wait'))
        tool_id = self.tool_of('long_wait')
        interrupt = self.code('launch.interrupt')
        records = self.code('state').INTERRUPTS
        records.clear()
        interrupt.rebuild(self.code('state').CTX, (tool_id,))
        self.assertTrue(records.try_get(self.agent_id)[0])
        self.say(self.agent_id, 'чужое', author=self.other)
        self.assertTrue(await wait_until_async(lambda: self.interrupts(tool_id), 5))
