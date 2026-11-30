# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.11б §4.6: приёмопередатчик на паре каналов в памяти — две очереди, Правило 3, закрытие, ошибки протокола,
способности, одновременные отправки без перемешивания, оповещения о потерях."""
import asyncio

from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.notifications import SEVERITY_INFO, SEVERITY_WARNING
from kernel.serialization.structural import BODY_FILE_REF
from kernel.transport import (CLOSE_CLOSED, CLOSE_EOF, CLOSE_PEER_DEAD, CLOSE_PROTOCOL_ERROR, CLOSE_READER_FAILED,
                              TransportCapabilityError, TransportClosedError, TransportProtocolError)
from tests._support import world
from tests.contract.kernel.transport_075._support import (LINK_SIZE, QUANTUM, MemoryChannel, TransportAsyncContractCase,
                                                          memory_channel_pair, payload, text_only)
from tests._support.waiting import within


class TransceiverQueuesTest(TransportAsyncContractCase):
    async def _pair(self, kernel, native=True):
        left, right = memory_channel_pair()
        make = (lambda: self.native_protocol(kernel)) if native else (lambda: self.text_protocol(kernel))
        a = self.transceiver(left, make(), kernel=kernel, name='a')
        b = self.transceiver(right, make(), kernel=kernel, name='b')
        return a, b

    async def test_messages_and_objects_arrive_in_order_each_to_its_queue(self):
        kernel = self.make_transport_kernel()
        a, b = await self._pair(kernel)
        await a.send_message_async(text_only('m1'))
        await a.send_object_async({'o': 1})
        await a.send_message_async(text_only('m2'))
        await a.send_object_async({'o': 2})
        self.assertEqual((await within(b.pop_object_async()))['o'], 1)
        self.assertEqual((await within(b.pop_message_async())).chunks_non_atomic()[0].text, 'm1')
        self.assertEqual((await within(b.pop_message_async())).chunks_non_atomic()[0].text, 'm2')
        self.assertEqual((await within(b.pop_object_async()))['o'], 2)
        # Обратное направление — та же пара.
        await b.send_message_async(text_only('back'))
        self.assertEqual((await within(a.pop_message_async())).chunks_non_atomic()[0].text, 'back')
        self.assertFalse(a.is_closed)
        self.assertIs(a.capabilities, a.protocol.capabilities)

    async def test_peer_closing_its_input_before_eof_is_a_transport_error(self):
        class ClosedInput(MemoryChannel):
            async def push_bytes_async(self, data):
                raise BrokenPipeError()

        kernel = self.make_transport_kernel()
        link = self.transceiver(ClosedInput('closed-input'), self.native_protocol(kernel), kernel=kernel)
        with self.assertRaises(TransportClosedError) as failed:
            await link.send_object_async(17)
        self.assertEqual(failed.exception.reason, CLOSE_CLOSED)
        self.assertIsInstance(failed.exception.__cause__, BrokenPipeError)

    async def test_pop_waits_by_quanta_and_wakes_on_unit(self):
        kernel = self.make_transport_kernel()
        a, b = await self._pair(kernel)
        waiter = asyncio.ensure_future(b.pop_message_async())
        await asyncio.sleep(QUANTUM * 3)
        self.assertFalse(waiter.done(), 'без единицы ожидание продолжается')
        await a.send_message_async(text_only('late'))
        self.assertEqual((await within(waiter)).chunks_non_atomic()[0].text, 'late')

    async def test_dead_peer_with_empty_queue_ends_the_wait(self):
        kernel = self.make_transport_kernel()
        left, right = memory_channel_pair()
        alive = [True]
        b = self.transceiver(right, self.native_protocol(kernel), kernel=kernel, alive=lambda: alive[0], name='b')
        waiter = asyncio.ensure_future(b.pop_object_async())
        await asyncio.sleep(QUANTUM)
        alive[0] = False
        with self.assertRaises(TransportClosedError):
            await within(waiter)
        # Но единицы, уже лежащие в очереди, отдаются и после смерти собеседника.
        a = self.transceiver(left, self.native_protocol(kernel), kernel=kernel, name='a')
        alive2 = [True]
        c = self.transceiver(right, self.native_protocol(kernel), kernel=kernel, alive=lambda: alive2[0], name='c')
        await a.send_object_async(7)
        await asyncio.sleep(QUANTUM * 3)
        alive2[0] = False
        self.assertEqual(await within(c.pop_object_async()), 7)

    async def test_close_wakes_waiters_and_is_idempotent(self):
        kernel = self.make_transport_kernel()
        a, b = await self._pair(kernel)
        waiter = asyncio.ensure_future(b.pop_message_async())
        await asyncio.sleep(QUANTUM)
        await b.close_async()
        with self.assertRaises(TransportClosedError) as caught:
            await within(waiter)
        self.assertEqual(caught.exception.reason, CLOSE_CLOSED)
        self.assertEqual(b.close_reason, CLOSE_CLOSED)
        await b.close_async()
        with self.assertRaises(TransportClosedError):
            await b.send_object_async(1)
        with self.assertRaises(TransportClosedError):
            await b.pop_object_async()

    async def test_peer_eof_delivers_queued_units_then_closes(self):
        kernel = self.make_transport_kernel()
        a, b = await self._pair(kernel)
        await a.send_object_async('last')
        await a.close_async()
        self.assertEqual(await within(b.pop_object_async()), 'last')
        with self.assertRaises(TransportClosedError) as caught:
            await within(b.pop_object_async())
        self.assertEqual(caught.exception.reason, CLOSE_EOF)
        self.assertTrue(self.notifications(kernel, 'transport.closed_by_peer', SEVERITY_INFO))

    async def test_protocol_error_closes_with_notification(self):
        kernel = self.make_transport_kernel()
        left, right = memory_channel_pair()
        b = self.transceiver(right, self.native_protocol(kernel), kernel=kernel, name='b')
        waiter = asyncio.ensure_future(b.pop_message_async())
        await left.push_bytes_async(b'not a block at all\r\n')
        with self.assertRaises(TransportProtocolError):
            await within(waiter)
        self.assertEqual(b.close_reason, CLOSE_PROTOCOL_ERROR)
        with self.assertRaises(TransportProtocolError):
            await b.pop_object_async()
        notes = self.notifications(kernel, 'transport.protocol_error', SEVERITY_WARNING)
        self.assertEqual(len(notes), 1)

    async def test_concurrent_sends_do_not_interleave(self):
        kernel = self.make_transport_kernel()
        left, right = memory_channel_pair()
        a = self.transceiver(left, self.native_protocol(kernel), kernel=kernel, name='a')
        b = self.transceiver(right, self.native_protocol(kernel), kernel=kernel, name='b')
        big = [self.hot_chunk(kernel, payload(200_000, i)) for i in range(4)]
        await asyncio.gather(*(a.send_object_async({'i': i, 'c': big[i]}) for i in range(4)))
        seen = sorted([(await within(b.pop_object_async()))['i'] for _ in range(4)])
        self.assertEqual(seen, [0, 1, 2, 3])
        self.assertEqual(len(left.written), 4, 'каждая единица — одна запись канала целиком')

    async def test_capability_refusal_and_lossy_notification(self):
        kernel = self.make_transport_kernel()
        left, right = memory_channel_pair()
        a = self.transceiver(left, self.text_protocol(kernel), kernel=kernel, name='a')
        b = self.transceiver(right, self.text_protocol(kernel), kernel=kernel, name='b')
        with self.assertRaises(TransportCapabilityError):
            await a.send_object_async({'x': 1})
        self.assertEqual(left.written, [], 'канала не коснулись')
        chunk = self.hot_chunk(kernel, payload(10, 1), extension='png')
        await a.send_message_async(Message((TextChunk('see'), chunk)))
        text = (await within(b.pop_message_async())).chunks_non_atomic()[0].text
        self.assertIn(chunk.visible_name, text)
        self.assertTrue(self.notifications(kernel, 'transport.lossy_encoding', SEVERITY_INFO))


class SendFailureHoldsTest(TransportAsyncContractCase):
    """ТЗ 1.15ж, пакет 1.3 (TRN-03): отправка в закрытый приёмопередатчик не оставляет открытых скоупов тел —
    укладка состоялась, запись нет, значит скоупы закрывает сам приёмопередатчик, а не сборщик мусора."""

    async def test_send_into_a_closed_transceiver_releases_the_holds(self):
        from kernel.serialization.structural import BODY_FILE_REF
        kernel = self.make_transport_kernel()
        cold = await self.cold_chunk(kernel, seed=7)
        left, _right = memory_channel_pair()
        protocol = self.native_protocol(kernel, detached=True, own_file_body=BODY_FILE_REF, file_ref_threshold=0)
        link = self.transceiver(left, protocol, kernel=kernel, name='closed')
        await link.close_async()
        with self.assertRaises(TransportClosedError):
            await link.send_object_async({'c': cold})
        self.assertEqual(self.swap_state(kernel).held, 0, 'ни одного скоупа после отказа записи')


class _FailingChannel(MemoryChannel):
    """Сторона пары, чьё чтение по команде падает ошибкой канала (дескриптор закрыт чужими руками и подобное)."""

    def __init__(self, name):
        super().__init__(name)
        self.fail_with = None

    async def pop_bytes_async(self):
        if self.fail_with is not None:
            raise self.fail_with
        return await super().pop_bytes_async()


class _GatedChannel(MemoryChannel):
    """Сторона пары, чья запись стоит, пока ворота закрыты: отправка держит замок записи сколько нужно тесту."""

    def __init__(self, name):
        super().__init__(name)
        self.gate_open = False

    async def push_bytes_async(self, data):
        while not self.gate_open:
            await asyncio.sleep(QUANTUM)
        await super().push_bytes_async(data)


class ReaderFailureTest(TransportAsyncContractCase):
    """ТЗ 1.15ж, пакет 1.4 (TRN-02, TRN-11): падение задачи чтения — не вечный сон ожидающих. Ошибка канала →
    закрытие с причиной `reader_failed`, WARNING, `TransportClosedError` всем ожидающим в ближайший квант (с ядром
    и без). Ошибка дочитывания одной единицы (чужой файл подменён между укладкой и приёмом) — единица выброшена с
    WARNING, приёмопередатчик жив, следующая единица доходит (арх 075 §2)."""

    def _failing_pair(self, kernel, *, detached=False):
        left, right = MemoryChannel('left'), _FailingChannel('right')
        left._bind(right)
        right._bind(left)
        make = lambda: self.native_protocol(kernel, detached=detached)
        a = self.transceiver(left, make(), kernel=kernel, name='a')
        b = self.transceiver(right, make(), kernel=kernel, name='b')
        return right, a, b

    async def _assert_reader_failure(self, right, a, b):
        waiter = asyncio.ensure_future(b.pop_object_async())
        await asyncio.sleep(QUANTUM)
        self.assertFalse(waiter.done())
        right.fail_with = OSError(9, 'дескриптор закрыт чужими руками')
        with self.assertRaises(TransportClosedError) as caught:
            await within(waiter, QUANTUM * 50)
        self.assertEqual(caught.exception.reason, CLOSE_READER_FAILED)
        self.assertIsInstance(caught.exception.__cause__, OSError, 'причина падения — в ошибке ожидающему')
        self.assertTrue(b.is_closed)
        self.assertEqual(b.close_reason, CLOSE_READER_FAILED)
        with self.assertRaises(TransportClosedError) as later:
            await b.pop_message_async()
        self.assertEqual(later.exception.reason, CLOSE_READER_FAILED)
        with self.assertRaises(TransportClosedError):
            await b.send_object_async(1)

    async def test_channel_error_closes_with_reader_failed_and_wakes_the_waiter_within_a_quantum(self):
        kernel = self.make_transport_kernel()
        right, a, b = self._failing_pair(kernel)
        await self._assert_reader_failure(right, a, b)
        notes = self.notifications(kernel, 'transport.reader_failed', SEVERITY_WARNING)
        self.assertEqual(len(notes), 1)
        self.assertIn('чужими руками', str(notes[0].payload))
        self.assertFalse((self.notifications(kernel, 'kernel.task_failed') + self.notifications(kernel, 'errors.reported')), 'падение разобрано самим приёмопередатчиком')

    async def test_the_same_without_a_kernel(self):
        right, a, b = self._failing_pair(None, detached=True)
        await self._assert_reader_failure(right, a, b)

    async def test_a_unit_whose_foreign_file_changed_is_dropped_and_the_next_one_arrives(self):
        kernel = self.make_transport_kernel()
        left, right = memory_channel_pair()
        make = lambda: self.native_protocol(kernel, foreign_file_body=BODY_FILE_REF, file_ref_threshold=0)
        a = self.transceiver(left, make(), kernel=kernel, name='a')
        b = self.transceiver(right, make(), kernel=kernel, name='b')
        first = self.link_file('first.bin', seed=1, size=LINK_SIZE)
        chunk = await self.link_chunk(kernel, first)
        data, holds = await a.protocol.encode_object_async({'c': chunk, 'n': 1})
        self.addCleanup(lambda: [hold.release() for hold in holds])
        world.append_bytes(first, b'\x19\x92')  # файл подменён между укладкой и приёмом
        await left.push_bytes_async(data)
        second = await self.link_chunk(kernel, self.link_file('second.bin', seed=2, size=LINK_SIZE))
        holds2 = await a.send_object_async({'c': second, 'n': 2})
        self.addCleanup(lambda: [hold.release() for hold in holds2])
        received = await within(b.pop_object_async())
        self.assertEqual(received['n'], 2, 'единица с подменённым файлом выброшена, следующая дошла')
        self.assertEqual(bytes(await received['c'].read_all_async()), payload(LINK_SIZE, 2))
        self.assertFalse(b.is_closed)
        notes = self.notifications(kernel, 'transport.unit_dropped', SEVERITY_WARNING)
        self.assertEqual(len(notes), 1)
        self.assertIn('изменён между укладкой и приёмом', str(notes[0].payload))

    async def test_a_send_waiting_for_the_write_lock_gets_closed_error_when_closed_meanwhile(self):
        """TRN-04: ожидание замка записи, прерванное закрытием, — `TransportClosedError`, не ошибка слоя `sync/`."""
        kernel = self.make_transport_kernel()
        left, right = _GatedChannel('left'), MemoryChannel('right')
        left._bind(right)
        right._bind(left)
        a = self.transceiver(left, self.native_protocol(kernel), kernel=kernel, name='a')
        holder = asyncio.ensure_future(a.send_object_async(1))
        await asyncio.sleep(QUANTUM)
        waiter = asyncio.ensure_future(a.send_object_async(2))
        await asyncio.sleep(QUANTUM)
        self.assertFalse(waiter.done(), 'вторая отправка ждёт замок записи')
        await a.close_async()
        with self.assertRaises(TransportClosedError) as caught:
            await within(waiter, QUANTUM * 50)
        self.assertEqual(caught.exception.reason, CLOSE_CLOSED)
        left.gate_open = True
        with self.assertRaises(TransportClosedError):
            await within(holder, QUANTUM * 50)


def _frames_of(error):
    """Имена функций всех кадров трассы исключения и цепочки его причин."""
    names, seen = [], set()
    while error is not None and id(error) not in seen:
        seen.add(id(error))
        tb = error.__traceback__
        while tb is not None:
            names.append(tb.tb_frame.f_code.co_name)
            tb = tb.tb_next
        error = error.__cause__ or error.__context__
    return names


class SharedErrorTest(TransportAsyncContractCase):
    """Ошибка приёмопередатчика каждому вызывающему — свой экземпляр, без кадра задачи чтения в трассе (находка
    гейта 1.16). Один объект исключения на всех ждущих склеивал их трассы, а трасса держала кадр живой задачи чтения:
    `assertRaises` (и любой разбор с `traceback.clear_frames`) у вызывающего очищал этот кадр и тем закрывал
    корутину чтения посреди закрытия — в чужом контексте."""

    async def _two_errors(self, b, expected):
        caught = []
        for pop in (b.pop_message_async, b.pop_object_async):
            try:
                await within(pop())
            except expected as error:
                caught.append(error)
        self.assertEqual(len(caught), 2)
        return caught

    async def test_protocol_error_is_a_fresh_instance_per_caller_without_the_reader_frame(self):
        kernel = self.make_transport_kernel()
        left, right = memory_channel_pair()
        b = self.transceiver(right, self.native_protocol(kernel), kernel=kernel, name='b')
        await left.push_bytes_async(b'not a block at all\r\n')
        first, second = await self._two_errors(b, TransportProtocolError)
        self.assertIsNot(first, second, 'один объект исключения на двух вызывающих')
        self.assertEqual((str(first), first.position, first.tail), (str(second), second.position, second.tail))
        for error in (first, second):
            self.assertNotIn('_read_loop', _frames_of(error), 'в трассе вызывающего — кадр задачи чтения')

    async def test_reader_failure_is_a_fresh_instance_per_caller_without_the_reader_frame(self):
        kernel = self.make_transport_kernel()
        left, right = MemoryChannel('left'), _FailingChannel('right')
        left._bind(right)
        right._bind(left)
        b = self.transceiver(right, self.native_protocol(kernel), kernel=kernel, name='b')
        right.fail_with = OSError(9, 'дескриптор закрыт чужими руками')
        await left.push_bytes_async(b'x')
        first, second = await self._two_errors(b, TransportClosedError)
        self.assertIsNot(first, second, 'один объект исключения на двух вызывающих')
        self.assertEqual((first.reason, str(first)), (second.reason, str(second)))
        self.assertIsInstance(first.__cause__, OSError, 'причина падения — в ошибке вызывающему')
        for error in (first, second):
            self.assertNotIn('_read_loop', _frames_of(error), 'в трассе вызывающего — кадр задачи чтения')


class _HeldReadChannel(MemoryChannel):
    """Сторона пары, чьё чтение стоит у ворот: задача чтения приёмопередатчика «ещё не дошла» до байтов в трубе."""

    def __init__(self, name):
        super().__init__(name)
        self.gate_open = False

    async def pop_bytes_async(self):
        while not self.gate_open:
            await asyncio.sleep(QUANTUM)
        return await super().pop_bytes_async()


class PeerDeathAfterLastWordsTest(TransportAsyncContractCase):
    """ТЗ 1.15и §2.2: смерть собеседника — не причина закрыть приём, пока его поток не дочитан. «Собеседник мёртв»
    объявляется, только когда читатель стоит в ожидании байтов и не получает ни одного дольше срока
    `transport_peer_dead_grace` (внук держит трубу — конца потока не будет); конец потока, пришедший раньше, —
    закрытие `eof` после выдачи всего прочитанного."""

    GRACE = 0.5

    def _held_pair(self, kernel, alive):
        left, right = MemoryChannel('left'), _HeldReadChannel('right')
        left._bind(right)
        right._bind(left)
        a = self.transceiver(left, self.native_protocol(kernel), kernel=kernel, name='a')
        b = self.transceiver(right, self.native_protocol(kernel), kernel=kernel, alive=alive, name='b')
        return left, right, a, b

    async def test_last_words_written_before_death_arrive_even_if_the_reader_was_late(self):
        """Ворота: собеседник пишет прощальное сообщение и конец потока и умирает; задача чтения придержана, пока
        `alive()` уже ложь, — сообщение доходит, затем закрытие `eof`, а не `peer_dead`."""
        kernel = self.make_transport_kernel(transport_peer_dead_grace=self.GRACE)
        alive = [True]
        left, right, a, b = self._held_pair(kernel, lambda: alive[0])
        waiter = asyncio.ensure_future(b.pop_message_async())
        await a.send_message_async(text_only('последние слова'))
        await left.close_write_async()
        alive[0] = False
        await asyncio.sleep(QUANTUM * 5)                 # тест: несколько квантов ожидания при мёртвом собеседнике
        self.assertFalse(waiter.done(), 'приём не закрыт, пока читатель не дочитал поток')
        right.gate_open = True
        self.assertEqual((await within(waiter)).chunks_non_atomic()[0].text, 'последние слова')
        with self.assertRaises(TransportClosedError) as caught:
            await within(b.pop_message_async())
        self.assertEqual(caught.exception.reason, CLOSE_EOF)

    async def test_dead_peer_whose_pipe_stays_open_is_declared_dead_after_the_quiet_grace(self):
        """Внук держит трубу: собеседник мёртв, конца потока нет, байтов нет — `peer_dead` через срок тишины, не
        раньше."""
        kernel = self.make_transport_kernel(transport_peer_dead_grace=self.GRACE)
        left, right = memory_channel_pair()
        alive = [True]
        b = self.transceiver(right, self.native_protocol(kernel), kernel=kernel, alive=lambda: alive[0], name='b')
        waiter = asyncio.ensure_future(b.pop_object_async())
        await asyncio.sleep(QUANTUM)
        alive[0] = False
        await asyncio.sleep(self.GRACE / 2)
        self.assertFalse(waiter.done(), 'срок тишины после смерти собеседника ещё не вышел')
        with self.assertRaises(TransportClosedError) as caught:
            await within(waiter)
        self.assertEqual(caught.exception.reason, CLOSE_PEER_DEAD)
        self.assertTrue(b.is_closed)

    async def test_bytes_arriving_after_death_restart_the_quiet_grace(self):
        """Дочитывание после смерти идёт, пока идут байты: каждая порция — новый отсчёт тишины."""
        kernel = self.make_transport_kernel(transport_peer_dead_grace=self.GRACE)
        left, right = memory_channel_pair()
        alive = [False]
        a = self.transceiver(left, self.native_protocol(kernel), kernel=kernel, name='a')
        b = self.transceiver(right, self.native_protocol(kernel), kernel=kernel, alive=lambda: alive[0], name='b')
        for index in range(4):
            await asyncio.sleep(self.GRACE / 2)
            await a.send_object_async(1992 + index)
            self.assertEqual(await within(b.pop_object_async()), 1992 + index)
        self.assertFalse(b.is_closed)
