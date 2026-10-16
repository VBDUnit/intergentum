# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Гейты `Mailbox` (ТЗ 1.15е §2.3; арх 006 — примитив с двумя тропами побудки).

Контракт: `post` из любого потока; ждут **либо** из потока (`wait`), **либо** из цикла (`wait_async`) по предикату
над самим ящиком, квантами по Правилу 3: истёкший дедлайн — `False` (не исключение: дедлайн — штатный исход переписи),
`sanity` «нет» — `WaitExhaustedError`; `drain` отдаёт всё пришедшее по порядку; без цикла — только поточная тропа;
`wait` из потока цикла — `FloorViolationError`; состояние счёта — у владельца, ящик его не трогает.
"""
import asyncio

from sync.errors import FloorViolationError, WaitExhaustedError
from sync.mailbox import Mailbox
from sync.signals import ManualResetEvent
from sync.threads import spawn_thread
from tests.contract.sync._support import (DEADLINE, QUANTUM, SyncAsyncContractCase, SyncContractCase,
                                          deadline_sanity, expect_exhausted)

#: Дедлайн «не дождались» в тестах: четыре кванта — заметно больше одного, заметно меньше дедлайна теста.
SHORT = 4 * QUANTUM


def _at_least(count):
    return lambda box: box.size() >= count


class MailboxThreadTest(SyncContractCase):
    def test_requires_name(self):
        """Имя — обязательный параметр, как у всех примитивов слоя (навык §8)."""
        with self.assertRaises(TypeError):
            Mailbox()

    def test_post_wakes_thread_waiter(self):
        """`post` из чужого потока будит `wait` в потоке раньше дедлайна; предикат видит сам ящик."""
        box = Mailbox('test.box', quantum=QUANTUM)
        started = ManualResetEvent('started')

        def poster():
            started.wait(deadline_sanity(), QUANTUM)
            box.post('a')
            box.post('b')
        handle = spawn_thread(poster, sanity=deadline_sanity(), name='poster')
        started.set()
        self.assertTrue(box.wait(_at_least(2), deadline_sanity(), DEADLINE))
        self.assertEqual(box.drain(), ('a', 'b'))
        self.assertEqual(box.size(), 0)
        handle.join(deadline_sanity(), QUANTUM)

    def test_deadline_returns_false(self):
        """Дедлайн истёк, предикат ложен → `False`, без исключения; пришедшее остаётся в ящике."""
        box = Mailbox('test.box', quantum=QUANTUM)
        box.post('one')
        self.assertFalse(box.wait(_at_least(2), deadline_sanity(), SHORT))
        self.assertEqual(box.drain(), ('one',))

    def test_predicate_true_returns_immediately(self):
        """Предикат истинен сразу → `True` без ожидания, даже при нулевом дедлайне."""
        box = Mailbox('test.box', quantum=QUANTUM)
        box.post(1)
        self.assertTrue(box.wait(_at_least(1), deadline_sanity(), 0))

    def test_sanity_false_raises(self):
        """`sanity` «нет» → `WaitExhaustedError` не позже одного кванта, а не `False` и не вечное ожидание."""
        box = Mailbox('test.box', quantum=QUANTUM)
        expect_exhausted(self, lambda: box.wait(_at_least(1), lambda: False, DEADLINE))

    def test_wait_validates_arguments(self):
        box = Mailbox('test.box', quantum=QUANTUM)
        with self.assertRaises(TypeError):
            box.wait(_at_least(1), None, DEADLINE)
        with self.assertRaises(ValueError):
            box.wait(_at_least(1), deadline_sanity(), -1)
        with self.assertRaises(TypeError):
            box.wait('not callable', deadline_sanity(), DEADLINE)

    def test_drain_keeps_order_across_threads(self):
        """`drain` отдаёт всё по порядку постановки; пять потоков по сто единиц — ничего не потеряно."""
        box = Mailbox('test.box', quantum=QUANTUM)
        total = 5 * 100
        handles = [spawn_thread(lambda i=i: [box.post((i, n)) for n in range(100)], sanity=deadline_sanity(),
                                name=f'poster-{i}') for i in range(5)]
        self.assertTrue(box.wait(_at_least(total), deadline_sanity(), DEADLINE))
        items = box.drain()
        self.assertEqual(len(items), total)
        for i in range(5):
            self.assertEqual([n for who, n in items if who == i], list(range(100)))
        for handle in handles:
            handle.join(deadline_sanity(), QUANTUM)

    def test_repeated_waits_see_new_posts(self):
        """После `drain` второй `wait` с тем же предикатом ждёт новых единиц, а не прежнего сигнала."""
        box = Mailbox('test.box', quantum=QUANTUM)
        box.post('x')
        self.assertTrue(box.wait(_at_least(1), deadline_sanity(), DEADLINE))
        box.drain()
        self.assertFalse(box.wait(_at_least(1), deadline_sanity(), SHORT))
        box.post('y')
        self.assertTrue(box.wait(_at_least(1), deadline_sanity(), DEADLINE))

    def test_debug_snapshot(self):
        box = Mailbox('test.box', quantum=QUANTUM)
        box.post(1)
        snapshot = box.debug_snapshot()
        self.assertEqual(snapshot['name'], 'test.box')
        self.assertEqual(snapshot['pending'], 1)
        self.assertFalse(snapshot['loop_attached'])


class MailboxAsyncTest(SyncAsyncContractCase):
    async def test_post_from_thread_wakes_async_waiter(self):
        """`post` из чужого потока будит `wait_async` в цикле (`set_from_thread`): цикл дан при создании."""
        box = Mailbox('test.box', loop=asyncio.get_running_loop(), quantum=QUANTUM)
        handle = spawn_thread(lambda: box.post('from-thread'), sanity=deadline_sanity(), name='poster')
        self.assertTrue(await box.wait_async(_at_least(1), deadline_sanity(), DEADLINE))
        self.assertEqual(box.drain(), ('from-thread',))
        await handle.result_async(deadline_sanity(), QUANTUM)

    async def test_attach_loop_later(self):
        """Цикл, приклеенный после создания (`attach_loop`), будит так же; до него ящик копит и не падает."""
        box = Mailbox('test.box', quantum=QUANTUM)
        box.post('early')
        box.attach_loop(asyncio.get_running_loop())
        self.assertTrue(box.debug_snapshot()['loop_attached'])
        handle = spawn_thread(lambda: box.post('late'), sanity=deadline_sanity(), name='poster')
        self.assertTrue(await box.wait_async(_at_least(2), deadline_sanity(), DEADLINE))
        self.assertEqual(box.drain(), ('early', 'late'))
        await handle.result_async(deadline_sanity(), QUANTUM)

    async def test_post_from_loop_thread(self):
        """`post` из самого потока цикла (обработчик в цикле кладёт ответ) будит ожидание без перехода потоков."""
        box = Mailbox('test.box', loop=asyncio.get_running_loop(), quantum=QUANTUM)

        async def poster():
            box.post('same-loop')
        task = asyncio.get_running_loop().create_task(poster())
        self.assertTrue(await box.wait_async(_at_least(1), deadline_sanity(), DEADLINE))
        await task

    async def test_async_deadline_false_and_sanity_raises(self):
        box = Mailbox('test.box', loop=asyncio.get_running_loop(), quantum=QUANTUM)
        self.assertFalse(await box.wait_async(_at_least(1), deadline_sanity(), SHORT))
        with self.assertRaises(WaitExhaustedError):
            await box.wait_async(_at_least(1), lambda: False, DEADLINE)

    async def test_floor_check_off_allows_a_deliberate_wait_in_the_loop_thread(self):
        box = Mailbox('m')
        self.assertFalse(box.wait(lambda b: b.size() > 0, lambda: True, 0.05, floor_check=False),
                         'стоящий цикл — замысел вызывающего (синхронный акт); дедлайн — False')

    async def test_thread_wait_from_loop_is_floor_violation(self):
        """Поточный `wait` из потока цикла — нарушение этажей (арх 006 §3), в `verbose` — ошибка."""
        box = Mailbox('test.box', loop=asyncio.get_running_loop(), quantum=QUANTUM)
        with self.assertRaises(FloorViolationError):
            box.wait(_at_least(1), deadline_sanity(), SHORT)

    async def test_thread_waiter_and_loop_poster(self):
        """Поточная тропа при живом цикле: ждёт поток, кладёт цикл — как держатель замка и читатель канала."""
        box = Mailbox('test.box', loop=asyncio.get_running_loop(), quantum=QUANTUM)
        outcome = []

        def waiter():
            outcome.append(box.wait(_at_least(1), deadline_sanity(), DEADLINE))
        handle = spawn_thread(waiter, sanity=deadline_sanity(), name='waiter')
        box.post('from-loop')
        await handle.result_async(deadline_sanity(), QUANTUM)
        self.assertEqual(outcome, [True])


#: Квант «длинный»: побудка, а не опрос, должна разбудить ожидающего заметно раньше него.
LONG_QUANTUM = 5.0
#: Поставщиков и посылок у каждого — «много потоков × одна корутина» (ТЗ 1.15ж, пакет 4.11: X-24).
PRODUCERS = 9
POSTS = 1992 // 4


class MailboxQueueTest(SyncAsyncContractCase):
    """Ящик как очередь «из любых потоков — корутине» (ТЗ 1.15ж, пакет 4.11: X-24; вердикт 9.7 — готовое прежде
    нового): выдача по одному, побудка без элемента, цикл приклеивается первым асинхронным ожиданием."""

    async def test_try_take_gives_one_by_one_in_order(self):
        box = Mailbox('test.box', quantum=QUANTUM)
        self.assertEqual(box.try_take(), (False, None))
        for item in ('a', 'b', 'c'):
            box.post(item)
        self.assertEqual([box.try_take() for _ in range(4)], [(True, 'a'), (True, 'b'), (True, 'c'), (False, None)])
        self.assertEqual(box.snapshot(), ())

    async def test_first_async_wait_attaches_the_loop_and_a_thread_post_wakes_it(self):
        """Ящик рождён без цикла; первое `wait_async` приклеивает цикл ожидающего — пост из потока будит его
        переходом в цикл, а не очередным квантом."""
        box = Mailbox('test.box', quantum=LONG_QUANTUM)
        loop = asyncio.get_running_loop()
        waiter = loop.create_task(box.wait_async(_at_least(1), deadline_sanity(), DEADLINE))
        stop = loop.time() + DEADLINE
        while not box.debug_snapshot()['loop_attached']:
            self.assertLess(loop.time(), stop, 'первое асинхронное ожидание не приклеило цикл')
            await asyncio.sleep(QUANTUM)
        started = loop.time()
        handle = spawn_thread(lambda: box.post('x'), sanity=deadline_sanity(), name='poster')
        self.assertTrue(await waiter)
        self.assertLess(loop.time() - started, LONG_QUANTUM / 2, 'разбудил пост, не квант')
        await handle.result_async(deadline_sanity(), QUANTUM)

    async def test_wake_without_item_rechecks_the_predicate(self):
        """`wake` — побудка без элемента: условие ожидающего лежит вне ящика (канал закрыт)."""
        box = Mailbox('test.box', loop=asyncio.get_running_loop(), quantum=LONG_QUANTUM)
        closed = []
        loop = asyncio.get_running_loop()
        waiter = loop.create_task(box.wait_async(lambda b: bool(closed), deadline_sanity(), DEADLINE))
        await asyncio.sleep(0)
        started = loop.time()

        def close():
            closed.append(True)
            box.wake()
        handle = spawn_thread(close, sanity=deadline_sanity(), name='closer')
        self.assertTrue(await waiter)
        self.assertLess(loop.time() - started, LONG_QUANTUM / 2)
        self.assertEqual(box.size(), 0)
        await handle.result_async(deadline_sanity(), QUANTUM)

    async def test_many_threads_one_coroutine_lose_nothing_and_keep_each_order(self):
        box = Mailbox('test.box', quantum=QUANTUM)
        handles = [spawn_thread(lambda p=p: [box.post((p, i)) for i in range(POSTS)], sanity=deadline_sanity(),
                                name=f'poster-{p}') for p in range(PRODUCERS)]
        received = []
        while len(received) < PRODUCERS * POSTS:
            found, item = box.try_take()
            if found:
                received.append(item)
                continue
            self.assertTrue(await box.wait_async(_at_least(1), deadline_sanity(), DEADLINE), 'посылка потерялась')
        for handle in handles:
            await handle.result_async(deadline_sanity(), QUANTUM)
        self.assertEqual(box.try_take(), (False, None))
        for producer in range(PRODUCERS):
            self.assertEqual([i for p, i in received if p == producer], list(range(POSTS)))

    def test_post_bounded_absorbs_into_the_last_item_only(self):
        """ТЗ 1.15и (вердикт по стримингу): посылку поглощает последняя лежащая, если та о том же
        (`absorbed_by(последняя)`) — порядок не меняется, поглощать можно только хвост."""
        box = Mailbox('test.box', quantum=QUANTUM)
        same = lambda item: lambda last: last == item
        for item in ('a', 'a', 'b', 'a', 'a'):
            self.assertEqual(box.post_bounded(item, 92, evict_oldest=False, absorbed_by=same(item)), (True, None))
        self.assertEqual(box.snapshot(), ('a', 'b', 'a'))

    async def test_absorption_is_atomic_under_many_threads(self):
        """Проверка хвоста и постановка — одна операция: конкурентные одинаковые посылки оставляют одну."""
        box = Mailbox('test.box', quantum=QUANTUM)
        handles = [spawn_thread(lambda: [box.post_bounded('x', 1992, evict_oldest=False,
                                                          absorbed_by=lambda last: last == 'x') for _ in range(POSTS)],
                                sanity=deadline_sanity(), name=f'poster-{p}') for p in range(PRODUCERS)]
        for handle in handles:
            await handle.result_async(deadline_sanity(), QUANTUM)
        self.assertEqual(box.snapshot(), ('x',))

    async def test_post_bounded_evicts_or_refuses_atomically_under_many_threads(self):
        """Потолок держится и при конкурентных посылках: проверка размера и постановка — одна операция (ТЗ 1.15ж,
        пакет 4.12: очередь вывода проекции ленты)."""
        limit = 9
        for evict in (True, False):
            box = Mailbox('test.box', quantum=QUANTUM)
            outcomes = []
            handles = [spawn_thread(lambda p=p: outcomes.extend(box.post_bounded((p, i), limit, evict_oldest=evict)
                                                                for i in range(POSTS)),
                                    sanity=deadline_sanity(), name=f'poster-{p}') for p in range(PRODUCERS)]
            for handle in handles:
                await handle.result_async(deadline_sanity(), QUANTUM)
            self.assertEqual(box.size(), limit)
            accepted = sum(1 for ok, _ in outcomes if ok)
            evicted = sum(1 for _, old in outcomes if old is not None)
            if evict:
                self.assertEqual(accepted, PRODUCERS * POSTS, 'вытеснение — каждая посылка положена')
                self.assertEqual(evicted, PRODUCERS * POSTS - limit, 'и ровно столько вытеснено, сколько не влезло')
            else:
                self.assertEqual((accepted, evicted), (limit, 0), 'отказ — положено ровно до потолка')
