# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15ж, пакет 4.12 (вердикт 2.2): проекция ленты на канал — одна сущность ядра для тела удалённой комнаты и
модуля старта. Контракт на поддельном канале: политики потолка (вытеснить, отказать, закрыть канал) и доклады «отстаёт»
по одному на долю; анти-эхо по построению (положенное входом проекции наружу не возвращается); обратное давление
сохраняет порядок; финиш выписывает накопленное; конец входа — вызов владельца."""
import asyncio

from kernel.channels.errors import ChannelOverflowError
from kernel.channels.projection import (OVERFLOW_CLOSE_CHANNEL, OVERFLOW_EVICT_OLDEST, OVERFLOW_REFUSE_NEW,
                                        FeedProjection, OutboxPolicy, ProjectionReports)
from kernel.serialization.errors import SerializationError
from kernel.transport import TransportClosedError
from tests._support.waiting import DEADLINE, deadline_sanity
from tests.base import FmaosAsyncTestCase

QUANTUM = 0.01
#: Сколько отказов очереди записи подряд имитирует канал при обратном давлении.
STALLS = 3


class _Channel:
    """Канал-подделка: записанное — в список; очередь записи может «быть полна» несколько раз подряд; входящие —
    из очереди теста; `close` — с причиной."""

    def __init__(self):
        self.sent = []
        self.stalls = 0
        self.poison = set()
        self.is_closed = False
        self.close_reason = None
        self.incoming = asyncio.Queue()

    async def send_message_async(self, message):
        if self.is_closed:
            raise TransportClosedError('closed', 'закрыт')
        if self.stalls:
            self.stalls -= 1
            raise ChannelOverflowError('очередь записи полна')
        if message in self.poison:
            raise SerializationError(None, f'{message} не укладывается')
        self.sent.append(message)

    async def pop_message_async(self):
        item = await self.incoming.get()
        if item is None:
            raise TransportClosedError('eof', 'конец потока')
        return item

    def close(self, reason='closed'):
        self.is_closed = True
        self.close_reason = reason


class FeedProjectionTest(FmaosAsyncTestCase):
    def _projection(self, policy, channel=None, **kwargs):
        self.reports = []
        reports = ProjectionReports(overflow=lambda limit, evicted: self.reports.append(('overflow', limit, evicted)),
                                    not_sent=lambda message, error: self.reports.append(('not_sent', message)),
                                    lagging=lambda size, limit: self.reports.append(('lagging', size, limit)))
        return FeedProjection('test', policy=policy, reports=reports, alive=deadline_sanity(), quantum=QUANTUM,
                              channel=channel, **kwargs)

    async def _writer_until(self, projection, predicate):
        task = asyncio.ensure_future(projection.writer_async())
        stop = asyncio.get_running_loop().time() + DEADLINE
        while not predicate():
            self.assertLess(asyncio.get_running_loop().time(), stop)
            await asyncio.sleep(QUANTUM)
        return task

    async def test_evict_oldest_keeps_the_newest_and_reports_each_loss(self):
        projection = self._projection(OutboxPolicy(3, OVERFLOW_EVICT_OLDEST))
        for index in range(5):
            projection.offer(f'm{index}')
        self.assertEqual(projection.outbox_snapshot(), ('m2', 'm3', 'm4'))
        self.assertEqual(self.reports, [('overflow', 3, True)] * 2)

    async def test_refuse_new_keeps_the_oldest_and_reports_each_refusal(self):
        projection = self._projection(OutboxPolicy(3, OVERFLOW_REFUSE_NEW))
        for index in range(5):
            projection.offer(f'm{index}')
        self.assertEqual(projection.outbox_snapshot(), ('m0', 'm1', 'm2'))
        self.assertEqual(self.reports, [('overflow', 3, False)] * 2)

    async def test_close_channel_reports_once_lagging_once_per_share_and_the_writer_closes(self):
        channel = _Channel()
        projection = self._projection(OutboxPolicy(8, OVERFLOW_CLOSE_CHANNEL, lagging_shares=(1 / 2, 3 / 4),
                                                   close_reason='backlog_overflow'), channel)
        for index in range(12):
            projection.offer(f'm{index}')
        self.assertEqual(self.reports, [('lagging', 4, 8), ('lagging', 6, 8), ('overflow', 8, False)])
        self.assertTrue(projection.overflowed)
        await asyncio.wait_for(projection.writer_async(), DEADLINE)
        self.assertTrue(channel.is_closed)
        self.assertEqual(channel.close_reason, 'backlog_overflow')

    async def test_input_is_not_echoed_back(self):
        channel = _Channel()
        delivered = []

        def deliver(message):
            delivered.append(message)
            projection.offer(message)                 # обработчик «добавлено» владельца сработал внутри записи входа
        projection = self._projection(OutboxPolicy(9, OVERFLOW_REFUSE_NEW), channel, deliver=deliver,
                                      on_input_end=lambda: delivered.append('конец'))
        await channel.incoming.put('от собеседника')
        await channel.incoming.put(None)
        await asyncio.wait_for(projection.reader_async(), DEADLINE)
        self.assertEqual(delivered, ['от собеседника', 'конец'])
        self.assertEqual(projection.outbox_snapshot(), (), 'положенное входом наружу не вернулось')
        projection.offer('своё')
        self.assertEqual(projection.outbox_snapshot(), ('своё',), 'вне записи входа — наружу')

    async def test_a_task_spawned_while_delivering_input_is_not_an_echo(self):
        """Ответ на вход, написанный задачей, которую породили во время записи входа, — не эхо: задача наследует копию
        контекста вместе с флагом проекции, но пишет уже не запись входа (находка bootstrap с нуля: имитация агента в
        стенде и, по построению, модуль инференса отвечают задачей)."""
        from sync.tasks import spawn_task
        channel = _Channel()
        replies = []

        async def reply(message):
            projection.offer(f'ответ на {message}')
        def deliver(message):
            projection.offer(message)                 # внутри записи входа — эхо, наружу не идёт
            replies.append(spawn_task(reply, message, name='reply-1992'))
        projection = self._projection(OutboxPolicy(9, OVERFLOW_REFUSE_NEW), channel, deliver=deliver)
        await channel.incoming.put('вопрос')
        await channel.incoming.put(None)
        await asyncio.wait_for(projection.reader_async(), DEADLINE)
        await replies[0].result_async(deadline_sanity())
        self.assertEqual(projection.outbox_snapshot(), ('ответ на вопрос',), 'ответ задачей уходит наружу, вход — нет')

    async def test_an_async_deliver_is_awaited_under_the_flag_and_keeps_the_input_order(self):
        """Вход владельца может быть асинхронным (затенение входа модулем, записка `design_bootstrap_and_run.md` §3.3):
        читатель ждёт его под флагом проекции — положенное им наружу не возвращается, — и следующее сообщение
        собеседника не читается, пока прежнее не доставлено."""
        channel = _Channel()
        log = []

        async def deliver(message):
            log.append(f'начало {message}')
            await asyncio.sleep(QUANTUM)
            projection.offer(message)                 # всё ещё запись входа: эхо, наружу не идёт
            log.append(f'конец {message}')
        projection = self._projection(OutboxPolicy(9, OVERFLOW_REFUSE_NEW), channel, deliver=deliver)
        for item in ('m1', 'm2', None):
            await channel.incoming.put(item)
        await asyncio.wait_for(projection.reader_async(), DEADLINE)
        self.assertEqual(log, ['начало m1', 'конец m1', 'начало m2', 'конец m2'])
        self.assertEqual(projection.outbox_snapshot(), (), 'положенное асинхронным входом наружу не вернулось')

    async def test_backpressure_keeps_order_and_a_failed_message_does_not_stop_the_writer(self):
        channel = _Channel()
        channel.stalls = STALLS
        channel.poison = {'m2'}
        projection = self._projection(OutboxPolicy(19, OVERFLOW_REFUSE_NEW), channel)
        for index in range(5):
            projection.offer(f'm{index}')
        task = await self._writer_until(projection, lambda: len(channel.sent) == 4)
        self.assertEqual(channel.sent, ['m0', 'm1', 'm3', 'm4'])
        self.assertEqual(self.reports, [('not_sent', 'm2')])
        projection.finish()
        await asyncio.wait_for(task, DEADLINE)

    async def test_finish_writes_everything_queued_then_the_writer_leaves(self):
        channel = _Channel()
        projection = self._projection(OutboxPolicy(9, OVERFLOW_REFUSE_NEW), channel)
        for index in range(5):
            projection.offer(f'm{index}')
        projection.finish()
        await asyncio.wait_for(projection.writer_async(), DEADLINE)
        self.assertEqual(channel.sent, [f'm{index}' for index in range(5)])

    async def test_policy_is_checked_at_birth(self):
        for bad in (dict(limit=0, overflow=OVERFLOW_REFUSE_NEW), dict(limit=9, overflow='drop'),
                    dict(limit=9, overflow=OVERFLOW_CLOSE_CHANNEL),
                    dict(limit=9, overflow=OVERFLOW_REFUSE_NEW, lagging_shares=(3 / 4, 1 / 2))):
            with self.assertRaises(ValueError, msg=str(bad)):
                OutboxPolicy(**bad)
