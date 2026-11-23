# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля gui, этап Э3 (ТЗ gui §9.1, §17; `protocol.md` §2, §4, §7): записи канала — круг «запись → байты →
запись» по каждой метке; `POST /api/command` — `bad_command`, `no_session`, `unknown_intent`, `unavailable`, ответы
функции и команды-тула, отказ по делу, потолок тела."""
import importlib
from datetime import datetime, timezone

from kernel.acts.builtin.sys import LocalTime
from kernel.acts.names import LOCAL_TIME_ACT_NAME
from kernel.serialization import kernel_deserialize_non_atomic, kernel_serialize_non_atomic
from kernel.serialization.record import Record
from tests.stand.gui._support import as_module
from tests.stand.gui.test_stream_stand import NOTICE, StreamCase, records

COMMAND, REPLY = 0x10000, 0x10001


def command(request_id, intent, args):
    return kernel_serialize_non_atomic((Record(COMMAND, (1, request_id, intent, args)),))


def reply_of(response):
    values, end = kernel_deserialize_non_atomic(response.body)
    record = values[0]
    assert end == len(response.body) and record.label == REPLY and record.fields[0] == 1
    return record.fields[1:]


class ChannelRoundTripTest(StreamCase):
    async def test_every_label_round_trips(self):
        channel = importlib.import_module('modules.gui.server.channel')
        cases = ((channel.frame(3, b'\x09\xf8\x2f\x01xyz'), (channel.FRAME, (1, 3, b'\x09\xf8\x2f\x01xyz'))),
                 (channel.snapshot(4, b'i'), (channel.SNAPSHOT, (1, 4, b'i'))),
                 (channel.notice(None, 'hello', {'a': [1, 2]}), (channel.NOTICE, (1, None, 'hello', {'a': [1, 2]}))),
                 (channel.resync(9), (channel.RESYNC, (1, 9))),
                 (channel.reply(7, 'refused', 'denied', 'нет', None), (channel.REPLY, (1, 7, 'refused', 'denied', 'нет',
                                                                                      None))))
        for data, (label, fields) in cases:
            with self.subTest(label=hex(label)):
                record = kernel_deserialize_non_atomic(data)[0][0]
                self.assertEqual((record.label, record.fields), (label, fields))
        self.assertEqual(channel.read_command(command(5, 'x', {'k': 'v'})), (5, 'x', {'k': 'v'}))
        self.assertEqual(channel.PULSE, b'\x09\xf8\x2f\x02')


class CommandRouteTest(StreamCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        stream = await self.open_stream()
        notices = records(bytes(stream.body), NOTICE)
        self.session = notices[0].fields[3]['session']

    async def post(self, data, session=None):
        headers = {'X-Token': self.token, 'X-Session': self.session if session is None else session}
        return await self.request('POST', '/api/command', headers, data)

    async def test_broken_record_is_bad_command(self):
        for data in (b'not 078', kernel_serialize_non_atomic((Record(0x10001, (1, 2)),)),
                     kernel_serialize_non_atomic((Record(COMMAND, (2, 1, 'x', {})),)),
                     kernel_serialize_non_atomic((Record(COMMAND, (1, 'id', 'x', {})),))):
            with self.subTest(data=data[:12]):
                response = await self.post(data)
                self.assertEqual(response.status, 200)
                self.assertEqual(reply_of(response)[1:3], ('error', 'bad_command'))

    async def test_unknown_session(self):
        response = await self.post(command(1, 'about', {}), session='gone')
        self.assertEqual(reply_of(response)[:3], (1, 'refused', 'no_session'))

    async def test_unknown_and_not_yet_intents(self):
        self.assertEqual(reply_of(await self.post(command(2, 'teleport', {})))[:3], (2, 'refused', 'unknown_intent'))
        self.assertEqual(reply_of(await self.post(command(3, 'timeline_preview', {'ts': 1})))[:3],
                         (3, 'refused', 'unavailable'))

    async def test_function_tool_and_refusal_answers(self):
        commands = importlib.import_module('modules.gui.server.commands')
        seen = []

        async def echo(args, context):
            seen.append((context.session.id, context.user, context.language))
            return {'echo': args['x']}

        async def printed(args, context):
            return None

        async def refuse(args, context):
            raise commands.Refused('denied', 'нельзя')

        self.server.commands.add('echo', commands.FUNCTION, echo)
        self.server.commands.add('printed', commands.TOOL, printed)
        self.server.commands.add('refuse', commands.FUNCTION, refuse)
        self.assertEqual(reply_of(await self.post(command(4, 'echo', {'x': 1, 'language': 'ru'}))),
                         (4, 'done', None, None, {'echo': 1}))
        self.assertEqual(seen, [(self.session, None, 'ru')])
        self.assertEqual(reply_of(await self.post(command(5, 'printed', {}))), (5, 'accepted', None, None, None))
        self.assertEqual(reply_of(await self.post(command(6, 'refuse', {}))), (6, 'refused', 'denied', 'нельзя', None))

    async def test_command_needs_token_and_fits_the_limit(self):
        response = await self.request('POST', '/api/command', {'X-Session': self.session}, command(1, 'about', {}))
        self.assertEqual(response.status, 401)
        limit = self.state.SETTINGS.limits.command_body_max
        response = await self.post(b'x' * (limit + 1))
        self.assertEqual(response.status, 413)

    async def test_clock_sample_uses_local_wall_time(self):
        def local():
            return LocalTime(2026, 11, 23, 0, 30, 1, 555999, 19800)

        with as_module('tester'):
            self.kernel.acts.kernel_shadow_act_atomic(LOCAL_TIME_ACT_NAME, local)
        clock = reply_of(await self.post(command(8, 'clock_sample', {})))
        civil_ms = int(datetime(2026, 11, 23, 0, 30, 1, 555000, tzinfo=timezone.utc).timestamp() * 1000)
        self.assertEqual(clock, (8, 'done', None, None, {'local_ms': civil_ms}))
