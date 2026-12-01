# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля gui, этап Э2 (ТЗ gui §8, §17; `protocol.md` §3): трансляция — `hello`, контекст захвата по первой сессии
и освобождение по последней, P в кольцо и всем, пульс, I при потере базы, докат с позиции и `RESYNC`, пара «хвостовой
P + I» для новичка, тела по знаку, трансляция на паузе мира, давление; поломка одного запроса — 500 и доклад, сервер
живёт (ответ архитектора на В14)."""
from kernel import __version__
from kernel.entities.activity import AgentActivityParams
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.serialization import kernel_deserialize_non_atomic
from kernel.serialization.record import Record
from tests.stand.gui._support import GuiStandCase, as_module

FRAME, NOTICE, RESYNC, SNAPSHOT, PULSE_FRAME = 0x10010, 0x10011, 0x10012, 0x10013, 0x10014
PULSE = 'pulse'


def blocks(data):
    """Поток → записи по порядку: `Record` либо `PULSE` (пульс: запись с номером пустого кадра или голый блок)."""
    out, offset = [], 0
    while offset < len(data):
        values, offset = kernel_deserialize_non_atomic(data, offset)
        quiet = not values or (isinstance(values[0], Record) and values[0].label == PULSE_FRAME)
        out.append(PULSE if quiet else values[0])
    return out


def pulse_numbers(data):
    """Номера пустых кадров из пульсов потока по порядку."""
    out, offset = [], 0
    while offset < len(data):
        values, offset = kernel_deserialize_non_atomic(data, offset)
        if values and isinstance(values[0], Record) and values[0].label == PULSE_FRAME:
            out.append(values[0].fields[1])
    return out


def records(data, label=None):
    return [item for item in blocks(data) if isinstance(item, Record) and (label is None or item.label == label)]


class StreamCase(GuiStandCase):
    #: Поднять GUI корнем своей комнаты (агенты стенда — в ней).
    GUI_ROOT = False

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.activity_id, _ = await self.gui_up(('open_browser', 'false'), root=self.GUI_ROOT)
        if self.GUI_ROOT:
            self.room_id = self.gui_room
        self.token = self.token_of(self.activity_id)
        self.server = self.state.SERVERS.try_get(self.activity_id)[1]
        self.broadcaster = self.server.broadcaster

    def headers(self):
        return {'X-Token': self.token}

    async def open_stream(self, query=''):
        exchange = self.send('GET', f'/api/stream{query}', self.headers())
        self.assertTrue(await self.wait_for(lambda: exchange.status is not None and records(bytes(exchange.body))
                                            or exchange.finished.is_set()))
        return exchange

    async def frames(self, exchange, count=1):
        ok = await self.wait_for(lambda: len(records(bytes(exchange.body), FRAME)) >= count)
        self.assertTrue(ok, f'кадров нет: {blocks(bytes(exchange.body))}')
        return records(bytes(exchange.body), FRAME)

    def agent(self):
        with as_module('tester'):
            return self.kernel.activities.kernel_create_agent_activity_atomic(self.room_id, AgentActivityParams())

    def say(self, activity_id, text, *chunks):
        with as_module('tester'):
            return self.kernel.activities.kernel_add_message_atomic(activity_id, Message((TextChunk(text),) + chunks))

    def hello_of(self, exchange):
        first = blocks(bytes(exchange.body))[0]
        self.assertEqual((first.label, first.fields[1], first.fields[2]), (NOTICE, None, 'hello'))
        return first.fields[3]


class HelloAndFramesTest(StreamCase):
    async def test_new_stream_says_hello_then_frames(self):
        exchange = await self.open_stream()
        self.assertEqual((exchange.status, exchange.response_headers['content-type']), (200, 'application/octet-stream'))
        hello = self.hello_of(exchange)
        self.assertEqual((hello['gui'], hello['room'], hello['user']), (self.activity_id.value, self.room_id.value, None))
        self.assertEqual(hello['kernel_version'], __version__)
        self.assertTrue(self.broadcaster.sessions.contains(hello['session']))
        self.assertEqual(hello['look'], {'agent_size': [336, 485], 'tool_size': [220, 293],
                                         'nav_hint': True, 'link_len_mul': 1.2,
                                         'clock': {'header': True, 'plate': False, 'format': 'auto', 'flash': True}})
        self.assertEqual((hello['lan_urls'], hello['qr']), ([], None))
        frames = await self.frames(exchange)
        self.assertGreater(frames[0].fields[1], hello['position'], 'кадры — после приветствия')
        positions = [r.fields[1] for r in blocks(bytes(exchange.body)) if r.label in (FRAME, NOTICE)
                     and r.fields[1] is not None]
        self.assertEqual(positions, list(range(hello['position'] + 1, hello['position'] + 1 + len(positions))),
                         'позиции кольца после приветствия — подряд, без дыр (уведомления вроде «права изменились» — '
                         'тоже записи кольца)')
        self.assertEqual(len(self.notifications(self.kernel, code='gui.session_connected')), 1)

    async def test_changes_go_as_frames_and_quiet_as_pulses(self):
        exchange = await self.open_stream()
        await self.frames(exchange)
        before = len(records(bytes(exchange.body), FRAME))
        self.say(self.agent(), 'hello world')
        await self.broadcaster.tick()
        self.assertTrue(await self.wait_for(lambda: len(records(bytes(exchange.body), FRAME)) == before + 1))
        await self.broadcaster.tick()
        self.assertTrue(await self.wait_for(lambda: blocks(bytes(exchange.body))[-1] == PULSE),
                        'мир не изменился — пульс, позиция не растёт')
        # пульс несёт номер пустого кадра: ядро сдвигает номер кадра контекста и на пустом P, и база следующего P —
        # этот номер (письмо рекордера 30.10: без номера окно видело разрыв цепочки после каждого тихого такта)
        last = records(bytes(exchange.body), FRAME)[-1]
        header = kernel_deserialize_non_atomic(bytes(last.fields[2]))[0][0]
        self.assertEqual(pulse_numbers(bytes(exchange.body))[-1], header.fields[3] + 1, 'номер пульса — следующий за кадром')
        self.say(self.agent(), 'again')
        await self.broadcaster.tick()
        self.assertTrue(await self.wait_for(lambda: len(records(bytes(exchange.body), FRAME)) == before + 2))
        after = kernel_deserialize_non_atomic(bytes(records(bytes(exchange.body), FRAME)[-1].fields[2]))[0][0]
        self.assertEqual(after.fields[4], pulse_numbers(bytes(exchange.body))[-1], 'база следующего P — номер пульса')
        positions = [record.fields[1] for record in records(bytes(exchange.body), FRAME)]
        self.assertEqual(positions, sorted(set(positions)), 'позиции растут без повторов')

    async def test_context_lives_only_with_streams(self):
        self.assertIsNone(self.broadcaster._context, 'без сессий контекста нет')
        exchange = await self.open_stream()
        await self.frames(exchange)
        self.assertIsNotNone(self.broadcaster._context)
        exchange.disconnect()
        self.say(self.agent(), 'wake the sender')
        await self.broadcaster.tick()
        self.assertTrue(await self.wait_for(lambda: self.notifications(self.kernel, code='gui.session_dropped')))
        await self.broadcaster.tick()
        self.assertIsNone(self.broadcaster._context, 'последний поток ушёл — контекст освобождён')

    async def test_frames_flow_on_world_pause(self):
        exchange = await self.open_stream()
        await self.frames(exchange)
        before = len(blocks(bytes(exchange.body)))
        self.kernel.globals.kernel_pause_world_atomic()
        try:
            await self.broadcaster.tick()
            self.assertTrue(await self.wait_for(lambda: len(blocks(bytes(exchange.body))) > before),
                            'на паузе трансляция идёт')
        finally:
            self.kernel.globals.kernel_resume_world_atomic()


class ResumeTest(StreamCase):
    async def test_reconnect_from_position_replays_ring_without_hello(self):
        exchange = await self.open_stream()
        session = self.hello_of(exchange)['session']
        first = (await self.frames(exchange))[-1].fields[1]
        exchange.disconnect()
        for index in range(3):
            await self.broadcaster.publish_notice('test', {'n': index})
        again = await self.open_stream(f'?session={session}&from={first}')
        got = await self.wait_for(lambda: len(records(bytes(again.body), NOTICE)) >= 3)
        self.assertTrue(got)
        notices = records(bytes(again.body), NOTICE)
        self.assertEqual([record.fields[3] for record in notices[:3]], [{'n': 0}, {'n': 1}, {'n': 2}])
        self.assertNotIn('hello', [record.fields[2] for record in notices])
        self.assertEqual([record.fields[1] for record in notices[:3]], [first + 1, first + 2, first + 3])

    async def test_too_old_position_gets_resync(self):
        exchange = await self.open_stream()
        session = self.hello_of(exchange)['session']
        exchange.disconnect()
        for index in range(self.state.SETTINGS.stream.ring_size + 5):
            await self.broadcaster.publish_notice('test', {'n': index})
        published = self.broadcaster.position
        again = await self.open_stream(f'?session={session}&from=0')
        first = blocks(bytes(again.body))[0]
        # Позиция `RESYNC` — та, что была в миг подключения; живой пульс окна идёт своим ходом и мог дописать в кольцо
        # ещё записи до проверки, поэтому сверка — «не раньше опубликованного, не позже нынешней», а не равенство.
        self.assertEqual(first.label, RESYNC)
        self.assertGreaterEqual(first.fields[1], published)
        self.assertLessEqual(first.fields[1], self.broadcaster.position)

    async def test_unknown_session_is_a_new_one(self):
        exchange = await self.open_stream('?session=nope&from=5')
        self.assertNotEqual(self.hello_of(exchange)['session'], 'nope')

    async def test_same_window_reconnect_ends_previous_stream(self):
        exchange = await self.open_stream()
        session = self.hello_of(exchange)['session']
        again = await self.open_stream(f'?session={session}&from={self.broadcaster.position}')
        self.assertTrue(await self.wait_for(lambda: exchange.finished.is_set()), 'прежний поток окна закончен')
        self.assertFalse(again.finished.is_set())


class SnapshotTest(StreamCase):
    async def test_newcomer_gets_i_and_old_streams_get_the_tail(self):
        exchange = await self.open_stream()
        await self.frames(exchange)
        self.say(self.agent(), 'between ticks')
        response = await self.request('GET', '/api/snapshot', self.headers())
        record = records(response.body)[0]
        self.assertEqual(record.label, SNAPSHOT)
        position = record.fields[1]
        self.assertIsInstance(record.fields[2], bytes)
        positions = [item.fields[1] for item in records(bytes(exchange.body), FRAME)]
        self.assertIn(position, positions, 'линия старой сессии добита ровно до момента I')

    async def test_snapshot_needs_token(self):
        self.assertEqual((await self.request('GET', '/api/snapshot')).status, 401)


class BodiesTest(StreamCase):
    def binary(self, data, hint):
        with as_module('tester'):
            return self.kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(data, type_hint=hint)

    async def test_body_by_token_from_own_frames(self):
        exchange = await self.open_stream()
        await self.frames(exchange)
        data = b'\x89PNG' + bytes(200000)
        chunk = self.binary(data, 'image/png')
        self.say(self.agent(), 'picture', chunk)
        await self.broadcaster.tick()
        token = str(chunk.body_token[1])
        response = await self.request('GET', f'/api/body/{token}', self.headers())
        self.assertEqual((response.status, response.body), (200, data))
        self.assertEqual(response.headers['content-type'], 'image/png')
        self.assertIn('immutable', response.headers['cache-control'])
        self.assertGreater(response.exchange.portions, 1, 'окнами, порциями')
        # запуск ядра в адресе — ключ кеша браузера (Б-32), бекенд его не читает
        with_run = await self.request('GET', f'/api/body/{token}?run=seg.1.2.3', self.headers())
        self.assertEqual((with_run.status, with_run.body), (200, data))
        download = await self.request('GET', f'/api/body/{token}?download=1', self.headers())
        self.assertEqual((download.headers['content-type'], download.headers['content-disposition']),
                         ('application/octet-stream', 'attachment'))

    async def test_html_is_never_served_as_a_page(self):
        exchange = await self.open_stream()
        await self.frames(exchange)
        chunk = self.binary(b'<script>alert(1)</script>', 'text/html')
        self.say(self.agent(), 'page', chunk)
        await self.broadcaster.tick()
        token = str(chunk.body_token[1])
        response = await self.request('GET', f'/api/body/{token}', self.headers())
        self.assertEqual(response.headers['content-type'], 'text/plain; charset=utf-8')
        self.assertEqual(response.headers['content-security-policy'], 'sandbox')

    async def test_unknown_token_is_not_found(self):
        response = await self.request('GET', '/api/body/123456', self.headers())
        self.assertEqual(response.status, 404)


class PressureTest(StreamCase):
    async def test_slow_window_is_dropped_others_live(self):
        slow = await self.open_stream()
        fast = await self.open_stream()
        await self.frames(slow)
        await self.frames(fast)
        slow.stall = True
        self.say(self.agent(), 'push')
        await self.broadcaster.tick()
        ok = await self.wait_for(lambda: any(n.payload.get('reason') in ('closed', 'write_timeout')
                                             for n in self.notifications(self.kernel, code='gui.session_dropped')))
        self.assertTrue(ok)
        self.assertFalse(fast.finished.is_set())

    async def test_full_buffer_is_dropped(self):
        exchange = await self.open_stream()
        await self.frames(exchange)
        exchange.pending = self.state.SETTINGS.stream.session_buffer_max + 1
        self.say(self.agent(), 'push')
        await self.broadcaster.tick()
        ok = await self.wait_for(lambda: any(n.payload.get('reason') == 'backpressure'
                                             for n in self.notifications(self.kernel, code='gui.session_dropped')))
        self.assertTrue(ok)


class RequestFailureTest(StreamCase):
    async def test_broken_request_answers_500_and_server_lives(self):
        async def broken(request, user, body):
            raise KeyError('bug in a route')
        self.server.routes.api[('GET', '/api/broken')] = broken
        response = await self.request('GET', '/api/broken', self.headers())
        self.assertEqual((response.status, response.body), (500, b'internal error'))
        reports = [n for n in self.notifications(self.kernel) if n.code == 'errors.reported']
        self.assertTrue(reports, 'доклад ядру')
        self.assertEqual((await self.request('GET', '/')).status, 200, 'сервер живёт')
        self.assertTrue(self.kernel.activities.kernel_activity_exists_atomic(self.activity_id))
