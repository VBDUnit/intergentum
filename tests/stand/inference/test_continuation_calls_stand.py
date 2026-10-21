# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`continuation`, шаг 2 — полуответ с напечатанным вызовом тула (вердикт 10 к отчёту 2.2 «в том числе там, где агент
вызывал тулы»; арх инференса §17а, §7.1 п.4 — правило пар). Распознанный вызов в полуответе доделывается циклом тула:
под полуответом — слот, тул отвечает, генерация идёт обычная, по ленте с парой «вызов ↔ результат»; продолжения того
же сообщения, пока тул работает, нет. Вызов, оборванный на середине, не распознан — это шаг 1: продолжение дописывает
его в то же сообщение, и тогда распознаватель его видит.

Распознаватель на стенде — заглушка синхронной подпиской на изменение ленты (как его поставит модуль распознавания:
по перещёлкиванию `inference.token_receiving` в `false`, слот сразу под сообщением-вызовом). Вызов текстом — строка
`CALL <тул> END`; нативный — чанк `tool_calls`."""
from kernel.activities import FEED_EDITED, MESSAGE_CHANGED_EVENTS, feed_changes
from kernel.entities.meta import AREA_GLOBAL, AREA_SEMILOCAL
from kernel.notifications import SEVERITY_ERROR
from tests.stand.inference._support import InferenceStandCase, RECOGNIZER, TESTER, as_module

POLICY = {('generation', 'retry_backoff_sec'): 0.01, ('generation', 'retry_policy'): 'continuation',
          ('generation', 'chunk_tokens'): 1}
CARD = '\n[models.dummy-model]\ncontinuation_style = "autoprefill"\n'


class CallsStandCase(InferenceStandCase):
    OVERRIDES = POLICY
    SETTINGS_TAIL = CARD

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.slots = []                                   # (агент, id слота, id сообщения-вызова)
        self.gate = []

        async def waiting(**kwargs):
            await self.wait_for(lambda: self.gate, 5.0)
            return 'tool result'
        self.register_tool('t', waiting)
        for event in MESSAGE_CHANGED_EVENTS:
            self.subscribe(self.kernel, event, self._recognize, module=RECOGNIZER)

    def _recognize(self, payload):
        """Заглушка распознавателя: ответ агента перестал «принимать» и несёт законченный вызов — слот под ним."""
        for agent, change in feed_changes(payload):
            message = change.message
            if change.kind != FEED_EDITED or message is None or message.author != agent:
                continue
            found, receiving = message.meta.find_visible('inference.token_receiving')
            if not found or receiving is not False or any(slot[2] == message.id for slot in self.slots):
                continue
            native = [c for c in message.chunks_non_atomic() if self.field_of(c) == 'tool_calls']
            text = ''.join(c.text for c in message.chunks_non_atomic() if self.field_of(c) == 'content')
            if native:
                call_id = self.chunk_meta(native[0], 'inference.call_id')
                slot = self.put_slot_after(agent, message.id, tool='t', call_id=call_id)
            elif 'CALL t END' in text:
                slot = self.put_slot_after(agent, message.id, tool='t')
            else:
                continue
            self.slots.append((agent, slot, message.id))
        return None

    def put_slot_after(self, agent, message_id, *, tool, call_id=None):
        """Слот от имени активности тула (её результат ядро и положит в слот) — сразу под сообщением-вызовом."""
        from kernel.entities.message import Message
        slot = Message((), author=self.launch(agent, tool))
        with as_module(RECOGNIZER):
            slot.meta.set(AREA_SEMILOCAL, 'answer', True)
            slot.meta.set(AREA_GLOBAL, 'inference.author_override', 'tool')
            slot.meta.set(AREA_SEMILOCAL, 'recognizer.tool', tool)
            slot.meta.set(AREA_SEMILOCAL, 'recognizer.call_index', 0)
            if call_id is not None:
                slot.meta.set(AREA_SEMILOCAL, 'recognizer.call_id', call_id)
            return self.acts.kernel_insert_message_after_atomic(agent, message_id, slot)

    def fill(self, agent, slot_id):
        self.gate.append(True)                            # тул отвечает — ядро кладёт результат в слот

    def errors(self):
        return [n for n in self.notifications(self.kernel) if n.severity == SEVERITY_ERROR]


class TextCallThenCutTest(CallsStandCase):
    """Вызов напечатан целиком, поток оборвался дальше: тул работает — продолжения нет; тул ответил — обычный ход."""
    SCRIPT = ([{'content': 'let me look CALL t END and then'}, {'fail': 'reset', 'attempts': 1}],
              [{'content': 'found it'}])

    async def test_the_tool_cycle_finishes_it(self):
        agent = self.agent()
        self.add(agent, 'hi')
        ok = await self.wait_for(lambda: self.slots, 5.0)
        self.assertTrue(ok, self.dump(agent))
        await self.quiet(0.5)
        self.assertEqual(len(self.requests), 1, 'пока тул работает — ни продолжения, ни повтора')
        self.assertEqual(self.notifications(self.kernel, 'inference.continuation_unavailable'), ())
        _agent, slot, call = self.slots[0]
        self.fill(agent, slot)
        ok = await self.wait_for(lambda: len(self.requests) == 2 and len(self.answers(agent)) == 2
                                 and self.meta_of(self.answers(agent)[1]).get('inference.token_receiving') is False,
                                 5.0)
        self.assertTrue(ok, self.dump(agent))
        self.assertNotIn('continuation', self.request(), 'обычный ход по ленте с результатом тула')
        self.assertEqual(self.text_of(self.answers(agent)[1]), 'found it')
        self.assertEqual(self.text_of(self.answers(agent)[0]), 'let me look CALL t END and then',
                         'полуответ с вызовом остался как есть')
        self.assertEqual(self.errors(), [])


class TextCallCutInsideTest(CallsStandCase):
    """Вызов оборван посередине — не распознан: продолжение дописывает его в то же сообщение, дальше — цикл тула."""
    SCRIPT = ([{'content': 'let me look CALL '}, {'fail': 'reset', 'attempts': 1}],
              [{'content': 't END'}])

    async def test_continuation_completes_the_call(self):
        agent = self.agent()
        self.add(agent, 'hi')
        ok = await self.wait_for(lambda: self.slots, 5.0)
        self.assertTrue(ok, self.dump(agent))
        self.assertEqual(self.text_of(self.answers(agent)[0]), 'let me look CALL t END')
        self.assertEqual(self.requests[1][4]['continuation'], 'autoprefill')
        _agent, slot, _call = self.slots[0]
        self.fill(agent, slot)
        ok = await self.wait_for(lambda: len(self.requests) == 3 and len(self.answers(agent)) == 2, 5.0)
        self.assertTrue(ok, self.dump(agent))
        self.assertNotIn('continuation', self.request(), 'после результата тула — обычный ход')
        self.assertIn('tool result', self.request()['messages'][-1]['content'])
        self.assertEqual(self.errors(), [])


class NativeCallThenCutTest(CallsStandCase):
    """Нативный вызов, затем обрыв: пара «вызов ↔ результат» уходит структурой, когда тул ответил."""
    SCRIPT = ([{'content': 'checking'}, {'tool_call': {'id': 'call_1992', 'name': 't', 'arguments': {}}},
               {'fail': 'reset', 'attempts': 1}],
              [{'content': 'found it'}])

    async def test_the_native_pair_goes_on(self):
        agent = self.agent()
        self.add(agent, 'hi')
        ok = await self.wait_for(lambda: self.slots, 5.0)
        self.assertTrue(ok, self.dump(agent))
        await self.quiet(0.5)
        self.assertEqual(len(self.requests), 1)
        _agent, slot, _call = self.slots[0]
        self.fill(agent, slot)
        ok = await self.wait_for(lambda: len(self.answers(agent)) == 2
                                 and self.text_of(self.answers(agent)[1]) == 'found it', 5.0)
        self.assertTrue(ok, self.dump(agent))
        roles = [m['role'] for m in self.request()['messages']]
        self.assertEqual(roles[-2:], ['assistant', 'tool'], 'нативная пара — правило пар §7.1 п.4')
        self.assertEqual(self.request()['messages'][-2]['tool_calls'][0]['id'], 'call_1992')
        self.assertEqual(self.errors(), [])
