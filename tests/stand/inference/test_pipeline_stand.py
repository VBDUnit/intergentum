# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Конвейер генерации на стенде (ТЗ 2.2 §2.3–§2.8, §7.2; канон 110 §1–§3, §6; концепт инференса «Единый внутренний вид
ответа»): гейт, слот, хвост-ассистент, стрим и М-5, поля ответа чанками, нативный вызов — эталонным синтаксисом ядра,
замок с перепроверкой, `finish_task`, удаление агента посреди стрима, агент со стартовыми сообщениями."""
from kernel.activities import MESSAGE_ADDED_EVENTS, MESSAGE_CHANGED_EVENTS, added_messages, feed_changes
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL, AREA_SEMILOCAL
from tests.stand.inference._support import A, InferenceStandCase, TESTER, as_module


class GateTest(InferenceStandCase):
    async def test_a_message_of_the_world_wakes_the_agent_once(self):
        agent = self.agent()
        self.add(agent, 'hi')
        await self.settle(agent)
        await self.quiet()
        self.assertEqual(len(self.requests), 1)
        self.assertEqual([self.text_of(m) for m in self.answers(agent)], ['ok'])
        self.assert_no_warnings(self.kernel)

    async def test_tool_feeds_and_disabled_agents_and_own_messages_are_not_generated(self):
        self.register_tool('instant')
        agent = self.agent()
        with as_module(TESTER):
            self.acts.kernel_get_activity_atomic(agent).meta.set(AREA_GLOBAL, 'inference.disable', 1)
        self.add(agent, 'hi')
        other = self.agent()
        self.add(other, 'mine', author=other)
        await self.quiet()
        self.assertEqual(self.requests, [])

    async def test_author_override_shadows_the_author(self):
        # Автор для инференса — `inference.author_override`, если он есть, иначе поле автора (вердикт Р26 20.10):
        # замечание распознавателя от имени агента с `user` будит агента и уходит модели репликой пользователя.
        agent = self.agent()
        await self.quiet()                               # рождение отыграло: пустая лента, запроса нет
        self.assertEqual(self.requests, [])
        self.add(agent, 'поправь вызов', author=agent, module='recognizer',
                 meta=((AREA_GLOBAL, 'inference.author_override', 'user'),))
        await self.settle(agent)
        self.assertEqual(self.request()['messages'][-1], {'role': 'user', 'content': 'поправь вызов'})

    async def test_inserted_reply_with_author_override_wakes_the_agent(self):
        # Распознаватель ставит ответ на вызов под самим вызовом — дверью «вставить после», не добавлением в конец:
        # заполненный отказ (автор — агент, пометка — маркер результата тула) будит агента так же, как добавленный.
        agent = self.agent()
        await self.quiet()
        call_id = self.add(agent, 'tool: secret_op', author=agent)
        refusal = Message((TextChunk('нет права на secret_op'),), author=agent)
        with as_module('recognizer'):
            refusal.meta.set(AREA_GLOBAL, 'inference.author_override', 'tool')
            refusal.meta.set(AREA_SEMILOCAL, 'answer', True)
            self.acts.kernel_insert_message_after_atomic(agent, call_id, refusal)
        await self.settle(agent)
        self.assertEqual(len(self.requests), 1)

    async def test_author_override_naming_the_agent_is_the_agent(self):
        # Второй слой — тот же, что без пометки: автор (затенённый) — сам агент → не будит.
        agent = self.agent()
        await self.quiet()
        self.add(agent, 'от мира, но от имени агента', module='recognizer',
                 meta=((AREA_GLOBAL, 'inference.author_override', agent.value),))
        await self.quiet()
        self.assertEqual(self.requests, [])

    async def test_a_slot_holds_the_feed_and_its_filling_wakes_with_the_queue(self):
        gate = []

        async def waiting(**kwargs):
            await self.wait_for(lambda: gate, 5.0)
            return 'tool result'
        self.register_tool('waiting', waiting)
        agent = self.agent()
        self.add(agent, 'call it')
        await self.settle(agent)
        tool = self.launch(agent, 'waiting')
        self.put_slot(agent, tool, tool='waiting')
        self.add(agent, 'queued')
        await self.quiet()
        self.assertEqual(len(self.requests), 1, 'лента стоит на слоте: генерации нет')
        gate.append(True)
        await self.settle(agent, 2)
        last = self.request()['messages']
        self.assertEqual([m['content'] for m in last[-2:]], ['[result of tool waiting]\ntool result', 'queued'],
                         'результат тула и очередь — одним махом, в порядке ленты')

    async def test_a_feed_ending_with_the_assistant_is_not_sent(self):
        agent = self.agent()
        self.add(agent, 'rule', meta=((AREA_GLOBAL, 'type', 'system'),))
        await self.quiet()
        self.assertEqual(self.requests, [], 'хвост запроса — не реплика собеседника: отвечать не на что')
        self.add(agent, 'now')
        await self.settle(agent)
        self.assertEqual(len(self.requests), 1)

    async def test_an_agent_born_with_start_messages_is_woken(self):
        # Автор стартового сообщения без явного — сама активность (ядро, приложение к ТЗ 1.10 §4): задача — от создателя.
        agent = self.agent(start_messages=(Message((TextChunk('task'),), author=self.root),))
        await self.settle(agent)
        self.assertEqual(self.request()['messages'][-1]['content'], f'From: {self.root.value}\ntask',
                         'задача от создателя — с подписью отправителя (ТЗ контракта вызова §3.1)')


class StreamTest(InferenceStandCase):
    SCRIPT = ([{'thinking': 'hmm'}, {'signature': 'sig-1'},
               {'content': 'one two three four five six seven eight nine ten eleven twelve'},
               {'usage': {'input': 5, 'output': 12}}],)

    async def test_fields_become_chunks_and_portions_glue(self):
        agent = self.agent()
        self.add(agent, 'hi')
        await self.settle(agent)
        answer = self.answers(agent)[0]
        chunks = answer.chunks
        self.assertEqual([self.field_of(c) for c in chunks], ['thinking', 'content'], 'поле — чанк; порции склеены')
        self.assertEqual(chunks[0].text, 'hmm')
        self.assertEqual(chunks[1].text, 'one two three four five six seven eight nine ten eleven twelve')
        self.assertEqual(self.chunk_meta(chunks[0], 'inference.signature'), 'sig-1')
        self.assertEqual(self.chunk_meta(chunks[0], 'inference.provider_stamp'), 'dummy/dummy-model')

    async def test_m5_the_flip_is_the_last_change_and_carries_the_usage(self):
        seen = []

        def keep(payload):
            for activity_id, message in added_messages(payload):
                seen.append(('added', activity_id, message.id, {k.name: v for k, v in message.meta.pairs()}))
            return None

        def keep_change(payload):
            for activity_id, change in feed_changes(payload):
                if change.message is not None:
                    seen.append(('changed', activity_id, change.message_id,
                             {k.name: v for k, v in change.message.meta.pairs()}))
            return None
        for event in MESSAGE_ADDED_EVENTS:
            self.subscribe(self.kernel, event, keep, module='m5-watch')
        for event in MESSAGE_CHANGED_EVENTS:
            self.subscribe(self.kernel, event, keep_change, module='m5-watch-change')
        agent = self.agent()
        self.add(agent, 'hi')
        await self.settle(agent)
        await self.quiet()
        answer_id = self.answers(agent)[0].id
        mine = [entry[3] for entry in seen if entry[1] == agent and entry[2] == answer_id]
        self.assertTrue(mine[0].get('inference.token_receiving') is True, 'сообщение рождается в стриме')
        self.assertTrue(all(meta.get('inference.token_receiving') is True for meta in mine[:-1]))
        self.assertIs(mine[-1].get('inference.token_receiving'), False, 'перещёлкивание — последнее изменение')
        self.assertIn('inference.usage', mine[-1], 'паспорт и перещёлкивание — одной операцией меты')
        self.assertNotIn('inference.usage', mine[-2])


class BornAtSendTest(InferenceStandCase):
    """Вердикт 1 к отчёту 2.2: ответ рождается пустым в момент отправки, дописывается порциями; всё, что пришло в ленту
    во время потока, ложится ниже ответа и после конца потока будит агента (триггер «после EOS ниже ответа — чужое»)."""
    SCRIPT = ([{'stall': 0.4}, {'content': 'ok'}],)

    async def test_the_answer_is_born_empty_at_send_and_late_replies_lie_below(self):
        agent = self.agent()
        self.add(agent, 'hi')
        ok = await self.wait_for(lambda: self.answers(agent), 5.0)
        self.assertTrue(ok, 'ответ рождается до первой порции')
        answer = self.answers(agent)[0]
        self.assertEqual(answer.chunks, (), 'рождается пустым')
        self.assertIs(self.meta_of(answer).get('inference.token_receiving'), True)
        self.assertEqual(self.feed(agent)[-1].id, answer.id, 'ложится в конец ленты')
        self.add(agent, 'late')
        await self.settle(agent, answers=2)
        texts = [self.text_of(m) for m in self.feed(agent)]
        self.assertEqual(texts, ['hi', 'ok', 'late', 'ok'], 'реплика во время потока — ниже ответа и с ответом')
        self.assertEqual(self.request()['messages'][-1]['content'], 'late')


class EmptyAnswerTest(InferenceStandCase):
    SCRIPT = ([],)

    async def test_a_stream_without_a_single_portion_leaves_no_message(self):
        agent = self.agent()
        self.add(agent, 'hi')
        ok = await self.wait_for(lambda: self.requests, 5.0)
        self.assertTrue(ok)
        await self.quiet(0.5)
        self.assertEqual(self.answers(agent), [], 'пустой ответ следов в ленте не оставляет')
        self.assertEqual(len(self.requests), 1)


class UnifiedViewTest(InferenceStandCase):
    SCRIPT = ([{'content': 'Calling.'},
               {'tool_call': {'id': 'call_1', 'name': 'read_file', 'arguments': {'path': '/a'}}},
               {'tool_call_raw': {'name': 'read_file', 'arguments_text': '{"path": "/b"'}},
               {'content': 'tool: read_file\npath: /c'}],)

    async def test_native_call_is_printed_by_the_kernel_and_text_calls_are_kept(self):
        agent = self.agent()
        self.add(agent, 'hi')
        await self.settle(agent)
        chunks = self.answers(agent)[0].chunks
        self.assertEqual([self.field_of(c) for c in chunks], ['content', 'tool_calls', 'content'])
        self.assertEqual(chunks[0].text, 'Calling.')
        self.assertEqual(chunks[1].text, self.kernel.kernel_generate_tool_call_text_atomic('read_file', {'path': '/a'}))
        self.assertEqual(self.chunk_meta(chunks[1], 'inference.call_id'), 'call_1')
        self.assertEqual(self.chunk_meta(chunks[1], 'inference.provider_stamp'), 'dummy/dummy-model')
        self.assertIn('read_file', chunks[2].text, 'битые аргументы нативного вызова — текстом в content')
        self.assertIn('{"path": "/b"', chunks[2].text)
        self.assertTrue(chunks[2].text.endswith('tool: read_file\npath: /c'), 'текстовый вызов модели не переписан')
        self.assertTrue(self.notifications(self.kernel, 'inference.native_call_unparsed'))


class LockTest(InferenceStandCase):
    async def test_two_slots_wake_once_when_the_last_is_filled(self):
        gates = {'first': [], 'second': []}

        def body_for(key):
            async def body(**kwargs):
                await self.wait_for(lambda: gates[key], 5.0)
                return f'{key} result'
            return body
        self.register_tool('first', body_for('first'))
        self.register_tool('second', body_for('second'))
        agent = self.agent()
        self.add(agent, 'go')
        await self.settle(agent)
        first, second = self.launch(agent, 'first'), self.launch(agent, 'second')
        self.put_slot(agent, first, tool='first', index=0)
        self.put_slot(agent, second, tool='second', index=1)
        gates['first'].append(True)
        await self.quiet()
        self.assertEqual(len(self.requests), 1, 'один слот ещё пуст — генерации нет')
        gates['second'].append(True)
        await self.settle(agent, 2)
        await self.quiet()
        self.assertEqual(len(self.requests), 2)
        self.assertEqual([m['content'] for m in self.request()['messages'][-2:]],
                         ['[result of tool first]\nfirst result', '[result of tool second]\nsecond result'],
                         'вызовов в нативном поле не было — результаты текстом с префиксом')

    EXTRA = {'portion_delay_sec': 0.05}

    async def test_a_burst_during_generation_is_one_catch_up(self):
        agent = self.agent()
        self.add(agent, 'one')
        await self.wait_for(lambda: self.requests, 5.0)
        for text in ('two', 'three', 'four'):
            self.add(agent, text)
        await self.settle(agent, 2)
        await self.quiet(0.5)
        self.assertEqual(len(self.requests), 2, 'пачка во время генерации — одна догоняющая')
        self.assertEqual(self.request()['messages'][-1]['content'], 'four')


class FinishTaskTest(InferenceStandCase):
    async def test_finish_task_with_an_answer_ends_the_agent(self):
        agent = self.agent()
        self.add(agent, 'work')
        await self.settle(agent)
        tool = self.launch(agent, 'finish_task', (('answer', 'final words'),))
        self.put_slot(agent, tool, tool='finish_task')
        ok = await self.wait_for(lambda: not self.acts.kernel_activity_exists_atomic(agent), 5.0)
        self.assertTrue(ok, 'агент удалён после заполнения слота finish_task')
        self.assertEqual(len(self.requests), 1, 'генерации после finish_task нет')

    async def test_finish_task_without_an_answer_returns_the_last_answer(self):
        results = []

        def keep(payload):
            if payload.tool_name == 'finish_task':
                results.append(payload)
            return None
        self.subscribe(self.kernel, 'tool_activity_finished_atomic', keep, module='finish-watch')
        agent = self.agent()
        self.add(agent, 'work')
        await self.settle(agent)
        tool = self.launch(agent, 'finish_task')
        self.put_slot(agent, tool, tool='finish_task')
        await self.wait_for(lambda: not self.acts.kernel_activity_exists_atomic(agent), 5.0)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].outcome, 'result')

    async def test_finish_task_of_a_room_root_deletes_the_room(self):
        self.add(self.root, 'work')
        await self.settle(self.root)
        tool = self.launch(self.root, 'finish_task', (('answer', 'done'),))
        self.put_slot(self.root, tool, tool='finish_task')
        ok = await self.wait_for(lambda: not self.acts.kernel_activity_exists_atomic(self.room_id), 5.0)
        self.assertTrue(ok, 'корневой агент завершается сносом своей комнаты')


class DeleteMidStreamTest(InferenceStandCase):
    SCRIPT = ([{'content': ' '.join(f'w{i}' for i in range(60))}],)
    EXTRA = {'portion_delay_sec': 0.05}

    async def test_deleting_the_agent_mid_stream_is_quiet(self):
        agent = self.agent()
        self.add(agent, 'hi')
        ok = await self.wait_for(lambda: self.answers(agent), 5.0)
        self.assertTrue(ok)
        with as_module(TESTER):
            self.acts.kernel_delete_activity_atomic(agent)
        await self.quiet(0.5)
        self.assert_no_warnings(self.kernel)
