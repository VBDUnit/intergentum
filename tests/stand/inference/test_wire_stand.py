# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Обвязка семейства в телах актов (ТЗ семейств инференса, этап Э0): адрес запроса, заголовки, вид чтения потока и
заголовки опроса моделей даёт семейство, а не тело акта. Семейства Gemini и Bedrock кладут модель в путь, Bedrock
подписывает запрос (адрес, тело, время) и шлёт поток двоичными кадрами, Anthropic и Gemini передают ключ своими
заголовками — без этого их не написать.

Поддельное семейство живёт в реестре копии модуля только на время теста."""
import importlib

from tests._support.frames import as_module
from tests.stand.inference._http_stub import HttpStub, Reply
from tests.stand.inference._support import MODULE
from tests.stand.inference.test_openai_stand import OpenAIStandCase

OPTIONS = {'connect_timeout': 5, 'read_timeout': 5, 'chunk_tokens': 4, 'streaming': True,
           'transport': {'step_margin': 9, 'max_body': 1 << 20, 'error_body': 1024}}


def _fake_family():
    family = importlib.import_module('modules.inference.providers.families.family')

    class BytesParser:
        def __init__(self, wire):
            self.wire = wire
            self.seen = b''
            self.done = False

        def feed(self, piece):
            assert isinstance(piece, bytes), 'двоичное семейство получает байты, не строки'
            self.seen += piece
            if b'END' in self.seen:
                self.done = True
            return []

        def close(self):
            text = self.seen.split(b'END', 1)[0].decode('ascii')
            return [{'kind': 'text', 'field': 'content', 'text': text}, {'kind': 'finish', 'reason': 'stop',
                                                                        'usage': None}]

    class Fake(family.Family):
        name = 'STAND_WIRE'
        reading = family.READ_BYTES
        seen = []

        def chat_url(self, base_url, model, streaming):
            return f'{base_url}/models/{model}:go'

        def request_headers(self, streaming, token, wire, *, url, body, now):
            Fake.seen.append((url, body, now, dict(wire)))
            return {'X-Sign': f'{len(body)}:{url.rsplit("/", 1)[-1]}:{token}'}

        def catalog_headers(self, token, wire, *, url=None, now=None):
            return {'X-Key': token, 'X-Version': wire.get('version', '')}

        def parser(self, wire):
            return BytesParser(wire)

    return Fake


class WireTest(OpenAIStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.base = importlib.import_module('modules.inference.providers.families.base')
        self.fake = _fake_family()
        self.base.FAMILIES[self.fake.name] = self.fake()
        self.addCleanup(self.base.FAMILIES.pop, self.fake.name, None)

    async def test_the_family_gives_the_address_the_signed_headers_and_reads_bytes(self):
        self.stub.on('/v1/models/m-1992:go', Reply(200, [b'\x00\x09\x05', b'ok', b'END'],
                                                   content_type='application/vnd.amazon.eventstream'))
        options = dict(OPTIONS, wire={'version': '2023-06-01'})
        with as_module(MODULE):
            begin = self.kernel.acts.kernel_get_act_atomic('inference.generation.begin')
            step = self.kernel.acts.kernel_get_act_atomic('inference.generation.next')
            talon = (await begin.run_async(self.fake.name, 'generic', self.stub.base_url, 'm-1992', '{"q":1}', options,
                                           'tok')).value
            portion = (await step.run_async(talon)).value
        post = [r for r in self.stub.requests if r[0] == 'POST'][-1]
        self.assertEqual(post[1], '/v1/models/m-1992:go', 'модель — в пути, его строит семейство')
        self.assertEqual(post[2].get('X-Sign'), '7:m-1992:go:tok', 'заголовки семейства видят тело, адрес и токен')
        url, body, now, wire = self.fake.seen[-1]
        self.assertEqual((url, body, wire), (self.stub.base_url + '/models/m-1992:go', '{"q":1}',
                                             {'version': '2023-06-01'}))
        self.assertIsInstance(now, float, 'часы для подписи даёт тело акта')
        self.assertTrue(portion['done'])
        self.assertEqual(portion['events'][0]['text'], '\x00\t\x05ok')

    async def test_the_catalog_asks_with_the_family_headers(self):
        self.stub.on('/v1/models', Reply(200, ['{"data":[{"id":"m-905"}]}'], content_type='application/json'))
        await self.quiet()                              # предзагрузка списков при старте — до своего запроса
        options = dict(OPTIONS, wire={'version': '2023-06-01'}, sources=['openai'])
        with as_module(MODULE):
            act = self.kernel.acts.kernel_get_act_atomic('inference.models.list')
            listed = (await act.run_async(self.fake.name, 'generic', self.stub.base_url, options, 'tok')).value
        self.assertEqual(listed[0]['name'], 'm-905')
        get = [r for r in self.stub.requests if r[0] == 'GET'][-1]
        self.assertEqual((get[2].get('X-Key'), get[2].get('X-Version')), ('tok', '2023-06-01'))
        self.assertNotIn('Authorization', get[2], 'Bearer — заголовок OpenAI, не всех семейств')
