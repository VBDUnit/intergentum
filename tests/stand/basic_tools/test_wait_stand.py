# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд базовых тулов, часть «ожидание» (ТЗ 2.6 часть II §2.6, §5): последнее непустое; уже мертва; вид цели;
горизонт комнаты; два ждущих одной цели; предел ожидания `[wait].max_timeout_sec` — без таймаута и сверх предела
ждать предел и честно сказать «ещё идёт» (решение архитектора 26.10); отмена оператором только с меткой своего владельца; `cancel_wait` по id
ожидания и по id вызвавшего; таймаут; одно сообщение прогресса; пауза не съедает таймаут; продолжение после
загрузки снимка; выгрузка — индекс пуст."""
import asyncio

from kernel.entities.meta import AREA_SEMILOCAL
from tests.stand.basic_tools._support import MODULE, BasicToolsStandCase, as_module

WAIT_PROGRESS = ('basic_tools.wait_progress',)


class WaitTest(BasicToolsStandCase):
    async def test_returns_the_last_non_empty_message_of_the_finished_target(self):
        target = self.agent()
        from kernel.entities.message import Message
        self.add_text(target, 'first')
        self.add_text(target, 'the result')
        with as_module('tester'):
            self.acts.kernel_add_message_atomic(target, Message((), author=self.root))     # пустое — ноль чанков
        waiter = self.start(self.root, 'wait_agent', (('target_activity_id', target.value),))
        await self.wait_for(lambda: self.marks(waiter))
        self.delete(target)
        outcome = await self.finished(waiter)
        self.assertIn('finished', outcome.text)
        self.assertIn('the result', outcome.text)

    async def test_already_finished_and_wrong_kind_and_outside_the_room(self):
        gone = self.agent()
        self.delete(gone)
        self.assertIn('already finished', await self.ok(self.root, 'wait_agent', (('target_activity_id', gone.value),)))
        holder = self.start(self.root, 'waiting')
        self.assertIn('is not an agent', await self.ok(self.root, 'wait_agent', (('target_activity_id', holder.value),)))
        other = self.agent()
        self.assertIn('is not a tool', await self.ok(self.root, 'wait_tool', (('target_activity_id', other.value),)))
        _, other_root = self.room(self.kernel)
        self.assertIn('outside your room', await self.ok(self.root, 'wait_activity',
                                                         (('target_activity_id', other_root.value),)))
        self.open_gate()

    async def test_wait_tool_accepts_a_room_and_two_waiters_both_wake_up(self):
        from kernel.entities.activity import AgentActivityParams
        with as_module('tester'):
            room = self.acts.kernel_create_agent_room_atomic(self.root, AgentActivityParams())
        self.add_text(room, 'room says')
        first = self.start(self.root, 'wait_tool', (('target_activity_id', room.value),))
        second = self.start(self.root, 'wait_activity', (('target_activity_id', room.value),))
        await self.wait_for(lambda: self.marks(first) and self.marks(second))
        with as_module('tester'):
            self.acts.kernel_delete_room_long_atomic(room)
        for waiter in (first, second):
            outcome = await self.finished(waiter)
            self.assertIn('room says', outcome.text)

    async def test_timeout_is_honest_and_progress_is_one_message(self):
        target = self.agent()
        waiter = self.start(self.root, 'wait_agent', (('target_activity_id', target.value), ('timeout_sec', '1')))
        await self.wait_for(lambda: self.marks(waiter))
        self.assertEqual(len(self.marks(waiter)), 1)
        self.assertEqual(self.meta_owners(self.marks(waiter)[0])['tool_state'], (AREA_SEMILOCAL, MODULE))
        outcome = await self.finished(waiter)
        self.assertIn('timed out after 1', outcome.text)
        self.assertTrue(self.acts.kernel_activity_exists_atomic(target), 'цель не тронута')
        bad = await self.ok(self.root, 'wait_agent', (('target_activity_id', target.value), ('timeout_sec', '-5')))
        self.assertIn('timeout_sec', bad)

    async def test_no_timeout_or_a_big_one_waits_the_ceiling_and_says_it_is_still_running(self):
        from tests._support.fixtures import module_state
        settings = module_state(MODULE).SETTINGS.wait
        ceiling = settings.max_timeout_sec
        self.assertEqual(ceiling, 1992, 'умолчание предела — из settings.toml')
        settings.max_timeout_sec = 1
        try:
            target = self.agent()
            for timeout in (None, '1992'):
                with self.subTest(timeout=timeout):
                    arguments = (('target_activity_id', target.value),) + ((('timeout_sec', timeout),) if timeout else ())
                    outcome = await self.finished(self.start(self.root, 'wait_agent', arguments))
                    self.assertIn('still running after 1 s', outcome.text)
                    self.assertIn('wait again', outcome.text)
            self.assertTrue(self.acts.kernel_activity_exists_atomic(target), 'цель не тронута')
        finally:
            settings.max_timeout_sec = ceiling

    async def test_pause_does_not_eat_the_timeout(self):
        target = self.agent()
        waiter = self.start(self.root, 'wait_agent', (('target_activity_id', target.value), ('timeout_sec', '1')))
        await self.wait_for(lambda: self.marks(waiter))
        with as_module('tester'):
            self.kernel.globals.kernel_pause_world_atomic()
        try:
            await asyncio.sleep(1.5)
            self.assertTrue(self.acts.kernel_activity_exists_atomic(waiter), 'на паузе срок стоит')
        finally:
            with as_module('tester'):
                self.kernel.globals.kernel_resume_world_atomic()
        outcome = await self.finished(waiter)
        self.assertIn('timed out', outcome.text)


class CancelTest(BasicToolsStandCase):
    async def test_cancel_needs_the_operator_mark_of_this_module(self):
        target = self.agent()
        waiter = self.start(self.root, 'wait_agent', (('target_activity_id', target.value),))
        await self.wait_for(lambda: self.marks(waiter))
        self.add_text(waiter, '/cancel', author=self.root)
        self.add_text(waiter, '/cancel', author=self.root, meta=((AREA_SEMILOCAL, 'operator', True),), module='impostor')
        await asyncio.sleep(0.2)
        self.assertTrue(self.acts.kernel_activity_exists_atomic(waiter), 'без метки своего владельца — не отмена')
        text = await self.ok(self.root, 'cancel_wait', (('target_activity_id', waiter.value), ('reason', 'enough')))
        self.assertIn('cancellation delivered', text)
        outcome = await self.finished(waiter)
        self.assertIn('cancelled by the operator', outcome.text)
        self.assertIn('enough', outcome.text)

    async def test_cancel_by_the_id_of_the_caller_stops_all_its_waits(self):
        target = self.agent()
        caller = self.agent()
        first = self.start(caller, 'wait_agent', (('target_activity_id', target.value),))
        second = self.start(caller, 'wait_activity', (('target_activity_id', target.value),))
        await self.wait_for(lambda: self.marks(first) and self.marks(second))
        text = await self.ok(self.root, 'cancel_wait', (('target_activity_id', caller.value),))
        self.assertIn('cancellation delivered', text)
        for waiter in (first, second):
            self.assertIn('cancelled by the operator', (await self.finished(waiter)).text)

    async def test_not_a_wait_is_refused(self):
        holder = self.start(self.root, 'waiting')
        text = await self.ok(self.root, 'cancel_wait', (('target_activity_id', holder.value),))
        self.assertIn('is not a wait', text)
        self.assertTrue(self.acts.kernel_activity_exists_atomic(holder))
        self.open_gate()


class InterruptTest(BasicToolsStandCase):
    """Прерывание чужим сообщением под слотом (канон v26.100): у тулов ожидания мета `interrupt_on_newer_message`;
    сигнал — `/interrupt` с полулокальной меткой модуля распознавания `recognizer.interrupt` в своей ленте; без неё —
    не сигнал; сигнал, легший до того, как ждун встал в индекс, тело видит на старте."""

    INTERRUPTED = 'the wait was interrupted: a new message appeared in the feed'

    async def test_wait_tools_ask_to_be_interrupted(self):
        for name in ('wait_activity', 'wait_agent', 'wait_tool'):
            with self.subTest(tool=name):
                info = self.kernel.tools.kernel_find_tool_atomic(name, False)[0]
                self.assertIs(dict(info.meta).get('interrupt_on_newer_message'), True)

    async def test_recognizer_signal_interrupts_the_wait(self):
        target = self.agent()
        waiter = self.start(self.root, 'wait_agent', (('target_activity_id', target.value),))
        await self.wait_for(lambda: self.marks(waiter))
        self.add_text(waiter, '/interrupt', author=self.root)
        self.add_text(waiter, '/interrupt', author=self.root, meta=((AREA_SEMILOCAL, 'recognizer.interrupt', True),),
                      module='impostor')
        await asyncio.sleep(0.2)
        self.assertTrue(self.acts.kernel_activity_exists_atomic(waiter), 'без метки распознавателя — не сигнал')
        self.add_text(waiter, '/interrupt', author=self.root, meta=((AREA_SEMILOCAL, 'recognizer.interrupt', True),),
                      module='recognizer')
        self.assertEqual((await self.finished(waiter)).text, self.INTERRUPTED)

    async def test_signal_laid_before_the_body_registered_is_seen_at_start(self):
        target = self.agent()
        waiter = self.start(self.root, 'wait_agent', (('target_activity_id', target.value),))
        self.add_text(waiter, '/interrupt', author=self.root, meta=((AREA_SEMILOCAL, 'recognizer.interrupt', True),),
                      module='recognizer')                  # синхронно, до первого await: тело ещё не стартовало
        self.assertEqual((await self.finished(waiter)).text, self.INTERRUPTED)


class WaitSnapshotTest(BasicToolsStandCase):
    async def test_wait_continues_after_the_world_is_reloaded(self):
        target = self.agent()
        waiter = self.start(self.root, 'wait_agent', (('target_activity_id', target.value), ('timeout_sec', '30')))
        await self.wait_for(lambda: self.marks(waiter))
        frame = self.snapshot_i(self.kernel)
        outcome = await self.load_world(self.kernel, frame)
        self.assertEqual(outcome.bodies, 1, 'тело ожидания воскрешено')
        await self.wait_for(lambda: len([t for t in self.tools.kernel_get_running_tools_atomic()
                                         if t.activity_id == waiter]) == 1)
        # Без единого оборота цикла после вливания: цель умирает раньше первой строки воскрешённого тела — смерть
        # обязана быть поймана ждуном, зарегистрированным под замком вливания (гонка найдена этим тестом).
        self.add_text(target, 'after reload')
        self.delete(target)
        result = await self.finished(waiter)
        self.assertIn('after reload', result.text)

    async def test_unload_leaves_no_waiters_behind(self):
        target = self.agent()
        waiter = self.start(self.root, 'wait_agent', (('target_activity_id', target.value),))
        await self.wait_for(lambda: self.marks(waiter))
        await self.kernel.kernel_shutdown_async(0)
        from modules.basic_tools import state
        self.assertEqual(state.WAITS.snapshot(), ())
