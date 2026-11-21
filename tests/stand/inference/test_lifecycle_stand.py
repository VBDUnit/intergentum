# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Жизненный цикл генерации на стенде (арх инференса §6.4, §8б, §4; ТЗ 2.2 §2.9–§2.10, §7.2): сторож оборванного
стрима и политика ретрая после него; пауза мира — гейт молчит, порции копятся, вставка ждёт снятия, потолок очереди,
сторож паузу не считает; снимок посреди генерации — прошлая жизнь в новую ленту не пишет, сторож доводит влитый стрим,
переоценка ставит генерацию; выгрузка посреди потока — М-5, без ошибок."""
from kernel.entities.meta import AREA_GLOBAL
from kernel.notifications import SEVERITY_ERROR, SEVERITY_WARNING
from tests.stand.inference._support import InferenceStandCase, MODULE, TESTER, as_module

FAST = {('generation', 'retry_backoff_sec'): 0.01, ('generation', 'watchdog_timeout_sec'): 0.3,
        ('generation', 'watchdog_period_sec'): 0.1, ('generation', 'watchdog_pause_grace_sec'): 0.3}


class LifecycleStandCase(InferenceStandCase):
    OVERRIDES = FAST

    def pause(self):
        with as_module(TESTER):
            self.kernel.globals.kernel_pause_world_atomic()

    def resume(self):
        with as_module(TESTER):
            self.kernel.globals.kernel_resume_world_atomic()

    def errors(self):
        return [n for n in self.notifications(self.kernel) if n.severity == SEVERITY_ERROR]


class WatchdogLeaveTest(LifecycleStandCase):
    SCRIPT = ([{'content': 'half'}, {'stall': 5}, {'content': ' rest'}],)
    OVERRIDES = {**FAST, ('generation', 'retry_policy'): 'leave'}

    async def test_a_silent_stream_is_cut_by_the_watchdog(self):
        agent = self.agent()
        self.add(agent, 'hi')
        await self.settle(agent, seconds=5.0)
        meta = self.meta_of(self.answers(agent)[0])
        self.assertIs(meta.get('inference.interrupted'), True)
        self.assertEqual(meta['inference.usage']['interrupted_by'], 'watchdog')
        cut = self.notifications(self.kernel, 'inference.watchdog_interrupted')
        self.assertEqual([n.severity for n in cut], [SEVERITY_WARNING])
        self.assertEqual(self.errors(), [])


class WatchdogRetryTest(LifecycleStandCase):
    SCRIPT = ([{'content': 'half'}, {'stall': 5, 'attempts': 1}, {'content': ' rest'}],)

    async def test_after_the_watchdog_the_retry_policy_answers_whole(self):
        agent = self.agent()
        self.add(agent, 'hi')
        ok = await self.wait_for(lambda: [self.text_of(m) for m in self.answers(agent)] == ['half rest'], 5.0)
        self.assertTrue(ok, self.dump(agent))
        self.assertEqual(len(self.requests), 2)


class PauseGateTest(LifecycleStandCase):
    async def test_the_gate_is_silent_on_pause_and_rechecks_after(self):
        agent = self.agent()
        self.pause()
        self.add(agent, 'hi')
        await self.quiet(0.5)
        self.assertEqual(self.requests, [], 'пауза мира: новых генераций нет')
        self.resume()
        await self.settle(agent)
        self.assertEqual([self.text_of(m) for m in self.answers(agent)], ['ok'])


class PauseStreamTest(LifecycleStandCase):
    SCRIPT = ([{'content': 'one two three four five six seven eight'}],)
    EXTRA = {'portion_delay_sec': 0.05}
    OVERRIDES = {**FAST, ('generation', 'chunk_tokens'): 1}

    async def test_portions_are_queued_on_pause_and_poured_after(self):
        agent = self.agent()
        self.add(agent, 'hi')
        await self.wait_for(lambda: self.answers(agent))
        self.pause()
        answer = self.answers(agent)[0]
        live = self.acts.kernel_get_message_atomic(agent, answer.id)
        self.assertTrue(live.meta.is_in_scope(AREA_GLOBAL, 'compress.disable'))
        frozen = self.text_of(answer)
        await self.quiet(0.6)
        self.assertEqual(self.text_of(self.answers(agent)[0]), frozen, 'пауза: мир не меняется')
        self.resume()
        await self.settle(agent)
        self.assertEqual(self.text_of(self.answers(agent)[0]), 'one two three four five six seven eight')
        self.assertFalse(live.meta.is_in_scope(AREA_GLOBAL, 'compress.disable'))
        self.assertEqual(self.errors(), [])


class PauseCapTest(LifecycleStandCase):
    SCRIPT = ([{'content': 'one two three four five six seven eight'}],)
    EXTRA = {'portion_delay_sec': 0.05}
    OVERRIDES = {**FAST, ('generation', 'chunk_tokens'): 1, ('generation', 'pause_queue_cap_mb'): 0.000005}

    async def test_an_overflowing_queue_aborts_and_marks_after_resume(self):
        agent = self.agent()
        self.add(agent, 'hi')
        await self.wait_for(lambda: self.answers(agent))
        self.pause()
        await self.wait_for(lambda: self.notifications(self.kernel, 'inference.pause_queue_overflow'), 3.0)
        self.assertNotIn('inference.interrupted', self.meta_of(self.answers(agent)[0]), 'на паузе мир не меняется')
        self.resume()
        await self.settle(agent)
        self.assertIs(self.meta_of(self.answers(agent)[0]).get('inference.interrupted'), True)


class PauseWatchdogTest(LifecycleStandCase):
    SCRIPT = ([{'content': 'half'}, {'stall': 1.0}, {'content': ' rest'}],)
    OVERRIDES = {**FAST, ('generation', 'watchdog_pause_grace_sec'): 5}

    async def test_the_watchdog_does_not_count_the_pause(self):
        agent = self.agent()
        self.add(agent, 'hi')
        await self.wait_for(lambda: self.answers(agent))
        self.pause()
        await self.quiet(0.8)
        self.assertFalse(self.notifications(self.kernel, 'inference.watchdog_interrupted'))
        self.resume()
        await self.settle(agent, seconds=5.0)
        self.assertEqual(self.text_of(self.answers(agent)[0]), 'half rest', 'фора после снятия')
        self.assertFalse(self.notifications(self.kernel, 'inference.watchdog_interrupted'))


class PauseGraceSilentTest(LifecycleStandCase):
    """Вердикт 12 к отчёту 2.2: фору после снятия паузы получают все открытые потоки — по событию ядра «сняли паузу»,
    а не только те, к которым на паузе пришла порция: поток, молчавший всю паузу, сторож после снятия не режет."""
    SCRIPT = ([{'content': 'half'}, {'stall': 1.5}, {'content': ' rest'}],)
    OVERRIDES = {**FAST, ('generation', 'watchdog_pause_grace_sec'): 5}

    async def test_a_stream_silent_through_the_pause_gets_the_grace(self):
        agent = self.agent()
        self.add(agent, 'hi')
        await self.wait_for(lambda: self.answers(agent) and self.answers(agent)[0].chunks)   # первая порция пришла
        self.pause()
        await self.quiet(0.4)                                   # поток молчит, порций на паузе нет
        self.resume()
        await self.settle(agent, seconds=5.0)
        self.assertEqual(self.text_of(self.answers(agent)[0]), 'half rest', 'молчание после снятия — в пределах форы')
        self.assertFalse(self.notifications(self.kernel, 'inference.watchdog_interrupted'))


class SnapshotMidStreamTest(LifecycleStandCase):
    SCRIPT = ([{'content': 'one two three four five six seven eight'}],)
    EXTRA = {'portion_delay_sec': 0.05}
    OVERRIDES = {**FAST, ('generation', 'chunk_tokens'): 1}

    async def test_a_world_loaded_mid_stream_is_finished_by_the_watchdog_and_answered(self):
        agent = self.agent()
        self.add(agent, 'hi')
        await self.wait_for(lambda: self.answers(agent))
        frame = self.snapshot_i(self.kernel)
        await self.load_world(self.kernel, frame)
        ok = await self.wait_for(
            lambda: [self.text_of(m) for m in self.answers(agent)] == ['one two three four five six seven eight']
            and all(self.meta_of(m).get('inference.token_receiving') is False for m in self.answers(agent)), 5.0)
        self.assertTrue(ok, self.dump(agent))
        self.assertEqual(self.errors(), [], 'прошлая жизнь в новую ленту не пишет')


class SnapshotReassessTest(LifecycleStandCase):
    SCRIPT = ([{'stall': 0.2}, {'content': 'ok'}],)

    async def test_a_loaded_feed_waiting_for_an_answer_gets_one(self):
        agent = self.agent()
        self.add(agent, 'hi')
        await self.wait_for(lambda: self.requests)
        frame = self.snapshot_i(self.kernel)                 # поток открыт, первой порции нет: ответ в ленте пустой
        await self.load_world(self.kernel, frame)
        ok = await self.wait_for(lambda: len(self.requests) >= 2 and [self.text_of(m) for m in self.answers(agent)]
                                 == ['ok'], 5.0)
        self.assertTrue(ok, f'после загрузки лента ждёт ответа — переоценка ставит генерацию: {self.dump(agent)}')
        self.assertEqual(self.errors(), [])


class UnloadMidStreamTest(LifecycleStandCase):
    SCRIPT = ([{'content': 'one two three four five six seven eight'}],)
    EXTRA = {'portion_delay_sec': 0.1}
    OVERRIDES = {**FAST, ('generation', 'chunk_tokens'): 1}

    async def test_unload_closes_the_stream_with_m5(self):
        agent = self.agent()
        self.add(agent, 'hi')
        await self.wait_for(lambda: self.answers(agent) and self.answers(agent)[0].chunks)   # первая порция пришла
        await self.kernel.kernel_shutdown_async(0)
        meta = self.meta_of(self.answers(agent)[0])            # снимок ленты — после выгрузки
        self.assertIs(meta.get('inference.token_receiving'), False, 'М-5 и при выгрузке')
        self.assertIs(meta.get('inference.interrupted'), True)
        self.assertEqual([mode for _talon, mode in self.finishes], ['abort'],
                         'открытый поток закрыт завершающим актом до выгрузки (навык acts §3)')
        self.assertEqual(self.errors(), [])


class UnloadBeforeFirstPortionTest(LifecycleStandCase):
    SCRIPT = ([{'stall': 5}, {'content': 'ok'}],)
    OVERRIDES = {**FAST, ('generation', 'watchdog_timeout_sec'): 30}

    async def test_unload_removes_the_empty_answer(self):
        agent = self.agent()
        self.add(agent, 'hi')
        await self.wait_for(lambda: self.answers(agent))
        await self.kernel.kernel_shutdown_async(0)
        self.assertEqual(self.answers(agent), [], 'ни одной порции — пустой ответ удаляется и при выгрузке')
        self.assertEqual(len(self.finishes), 1, 'поток без порций тоже закрыт завершающим актом')
        self.assertEqual(self.errors(), [])


class SnapshotFinishTaskTest(LifecycleStandCase):
    """После загрузки снимка завершение агента опознаётся по метке слота `finish_task` (решение владельца 04.11,
    вариант (а)): метку ставит инференс в той же операции, что решение «тело отработало — завершить». Заполненный слот
    `finish_task` без метки — отказ проверки перед запуском или ошибка тела — не завершение."""

    def slot(self, agent, finished):
        from kernel.entities.chunks import TextChunk
        from kernel.entities.meta import AREA_LOCAL
        slot_id = self.put_slot(agent, self.root, tool='finish_task', chunks=(TextChunk('итог'),))
        if finished:
            with as_module(MODULE):
                message = self.acts.kernel_get_message_atomic(agent, slot_id)
                message.meta.set(AREA_LOCAL, 'inference.finished', True)

    async def reload(self):
        frame = self.snapshot_i(self.kernel)
        await self.load_world(self.kernel, frame)

    async def test_an_unmarked_finish_task_slot_keeps_the_agent(self):
        agent = self.agent()
        self.slot(agent, finished=False)
        await self.reload()
        await self.wait_for(lambda: len(self.requests) >= 1, 2.0)
        self.assertTrue(self.acts.kernel_activity_exists_atomic(agent), 'отказ в слоте finish_task — не финал')

    async def test_a_marked_finish_task_slot_finishes_the_agent(self):
        agent = self.agent()
        self.slot(agent, finished=True)
        await self.reload()
        exists = self.acts.kernel_activity_exists_atomic
        self.assertTrue(await self.wait_for(lambda: not exists(agent), 5.0), 'метка слота — агент завершён')
