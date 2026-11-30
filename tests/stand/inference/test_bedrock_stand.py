# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Семейство `BEDROCK` (Converse: `/model/{модель}/converse-stream`; ТЗ семейств инференса, этап Э6; арх инференса
§8.2; решение владельца 02.11 — только Converse): подпись SigV4 своими руками (вектор `get-vanilla` набора тестов AWS
SigV4), двоичные кадры `application/vnd.amazon.eventstream` (длины, CRC32 прелюдии и кадра — тестовый кадр ресерча 01
§2.1), события Converse (`contentBlockDelta` текста, рассуждений и аргументов вызова, `messageStop`, `metadata` с
usage после него), события-исключения — терминальная ошибка; сериализатор; ключ — подписью пары ключей AWS или
ключом API Bedrock (`Bearer`); опрос моделей — `ListFoundationModels` на хосте `bedrock`.

Фикстуры событий — реконструкция по документации Bedrock (решение владельца 02.11: живых записей нет)."""
import importlib
import json
import struct
import zlib

from tests.stand.inference.test_openai_chat_stand import OpenAIChatCase

IMAGE = {'type': 'image', 'media_type': 'image/png', 'data': b'\x89PNG', 'name': 'chart.png'}
#: Кадр из ресерча 01 §2.1 (README emblica/aws-event-stream-parser-rs): заголовок `content-type`, тело `{'foo':'bar'}`.
RESEARCH_FRAME = bytes.fromhex('0000003d0000002007fd83960c636f6e74656e742d747970650700106170706c69636174696f6e2f6a73'
                               '6f6e7b27666f6f273a27626172277d8d9c08b1')


def frame(headers, payload):
    """Кадр eventstream (строковые заголовки) — для фикстур потока."""
    head = b''.join(bytes([len(name)]) + name.encode() + b'\x07' + struct.pack('>H', len(value)) + value.encode()
                    for name, value in headers.items())
    body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    total = 16 + len(head) + len(body)
    prelude = struct.pack('>II', total, len(head))
    prelude += struct.pack('>I', zlib.crc32(prelude))
    message = prelude + head + body
    return message + struct.pack('>I', zlib.crc32(message))


def event(kind, payload):
    return frame({':event-type': kind, ':content-type': 'application/json', ':message-type': 'event'}, payload)


STREAM = b''.join((
    event('messageStart', {'role': 'assistant'}),
    event('contentBlockDelta', {'contentBlockIndex': 0, 'delta': {'reasoningContent': {'text': 'Нужно читать.'}}}),
    event('contentBlockDelta', {'contentBlockIndex': 0, 'delta': {'reasoningContent': {'signature': 'sig1992'}}}),
    event('contentBlockStop', {'contentBlockIndex': 0}),
    event('contentBlockDelta', {'contentBlockIndex': 1, 'delta': {'text': 'Читаю.'}}),
    event('contentBlockStop', {'contentBlockIndex': 1}),
    event('contentBlockStart', {'contentBlockIndex': 2, 'start': {'toolUse': {'toolUseId': 'tooluse_905',
                                                                            'name': 'read_file'}}}),
    event('contentBlockDelta', {'contentBlockIndex': 2, 'delta': {'toolUse': {'input': '{"path": "a'}}}),
    event('contentBlockDelta', {'contentBlockIndex': 2, 'delta': {'toolUse': {'input': '.txt"}'}}}),
    event('contentBlockStop', {'contentBlockIndex': 2}),
    event('messageStop', {'stopReason': 'tool_use'}),
    event('metadata', {'usage': {'inputTokens': 12, 'outputTokens': 89, 'cacheReadInputTokens': 1992,
                                 'cacheWriteInputTokens': 905}, 'metrics': {'latencyMs': 905}}),
))


class BedrockCase(OpenAIChatCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.family = importlib.import_module('modules.inference.providers.families.bedrock')
        self.eventstream = importlib.import_module('modules.inference.providers.families.eventstream')
        self.sigv4 = importlib.import_module('modules.inference.providers.families.sigv4')
        self.adapter = self.family.BedrockFamily()

    def parse(self, data, piece=7):
        parser = self.adapter.parser({})
        events = []
        for at in range(0, len(data), piece):            # куски поперёк границ кадров — как из сокета
            events.extend(parser.feed(data[at:at + piece]))
        events.extend(parser.close())
        return events


class SigV4Test(BedrockCase):
    async def test_the_aws_get_vanilla_vector(self):
        headers = self.sigv4.sign('GET', 'https://example.amazonaws.com/', b'', 'us-east-1', 'service',
                                  'AKIDEXAMPLE', 'wJalrXUtnFEMI/K7MDENG+bPxRfiCYEXAMPLEKEY', '', 1440938160.0,
                                  sign_payload_header=False)
        self.assertEqual(headers['X-Amz-Date'], '20150830T123600Z')
        self.assertEqual(headers['Authorization'],
                         'AWS4-HMAC-SHA256 Credential=AKIDEXAMPLE/20150830/us-east-1/service/aws4_request, '
                         'SignedHeaders=host;x-amz-date, '
                         'Signature=5fa00fa31553b73ebf1942676e86291e8372ff2a2260956d9b8aae1d763fbf31')

    async def test_the_model_id_in_the_path_is_encoded_twice_in_the_canonical_request(self):
        canonical = self.sigv4.canonical_path('/model/anthropic.claude-opus%3A0/converse-stream')   # как ушёл на провод
        self.assertEqual(canonical, '/model/anthropic.claude-opus%253A0/converse-stream')


class EventStreamTest(BedrockCase):
    async def test_the_research_frame_with_its_crc(self):
        reader = self.eventstream.Reader()
        messages = reader.feed(RESEARCH_FRAME)
        self.assertEqual(messages, [({'content-type': 'application/json'}, b"{'foo':'bar'}")])

    async def test_a_broken_crc_is_a_network_break(self):
        broken = RESEARCH_FRAME[:-1] + bytes([RESEARCH_FRAME[-1] ^ 1])
        with self.assertRaises(ConnectionResetError):
            self.eventstream.Reader().feed(broken)

    async def test_frames_split_anywhere_reassemble(self):
        reader = self.eventstream.Reader()
        out = []
        for byte in RESEARCH_FRAME + RESEARCH_FRAME:
            out.extend(reader.feed(bytes([byte])))
        self.assertEqual(len(out), 2)


class ParserTest(BedrockCase):
    async def test_reasoning_text_a_call_the_reason_and_usage_after_stop(self):
        events = self.parse(STREAM)
        self.assertEqual(self.texts(events, 'thinking'), 'Нужно читать.')
        self.assertIn({'kind': 'signature', 'value': 'sig1992'}, events)
        self.assertEqual(self.texts(events, 'content'), 'Читаю.')
        self.assertEqual([e for e in events if e['kind'] == 'tool_call'],
                         [{'kind': 'tool_call', 'id': 'tooluse_905', 'name': 'read_file', 'arguments': {'path': 'a.txt'}}])
        self.assertEqual(events[-1]['reason'], 'tool_use')
        self.assertEqual(events[-1]['usage'], {'input': 12 + 1992 + 905, 'cached_read': 1992, 'cache_write_5m': 905,
                                               'output': 89})

    async def test_an_exception_frame_is_terminal(self):
        errors = importlib.import_module('modules.inference.providers.errors')
        broken = event('messageStart', {'role': 'assistant'}) + frame(
            {':exception-type': 'throttlingException', ':content-type': 'application/json',
             ':message-type': 'exception'}, {'message': 'Too many requests'})
        with self.assertRaises(errors.StreamBodyError):
            self.parse(broken)

    async def test_a_stream_cut_between_stop_and_metadata_is_incomplete(self):
        cut = STREAM[:STREAM.index(b'metadata') - 32]
        with self.assertRaises(ConnectionResetError):
            self.parse(cut)


class SerializerTest(BedrockCase):
    REQUEST = {
        'model': 'anthropic.claude-opus-5-5', 'system': 'Be brief.', 'stream': True,
        'tools': [{'name': 'read_file', 'description': 'read a file',
                   'parameters': {'type': 'object', 'properties': {'path': {'type': 'string'}}, 'required': ['path']}}],
        'messages': [
            {'role': 'user', 'content': [{'type': 'text', 'text': 'look'}, IMAGE]},
            {'role': 'assistant', 'content': 'Читаю.', 'reasoning': 'Нужно.', 'reasoning_signature': 'sig',
             'tool_calls': [{'id': 't1', 'name': 'read_file', 'arguments': {'path': 'a.txt'}}]},
            {'role': 'tool', 'tool_call_id': 't1', 'content': [{'type': 'text', 'text': 'done'}, IMAGE], 'is_error': True},
        ],
        'sampling': {'temperature': 0.5, 'top_p': 0.9},
        'max_tokens': 1992,
    }

    def body(self):
        return json.loads(self.adapter.serialize(self.REQUEST, self.quirks('bedrock')))

    async def test_system_config_tools_and_turns(self):
        body = self.body()
        self.assertEqual(body['system'], [{'text': 'Be brief.'}])
        self.assertEqual(body['inferenceConfig'], {'maxTokens': 1992, 'temperature': 0.5, 'topP': 0.9})
        spec = body['toolConfig']['tools'][0]['toolSpec']
        self.assertEqual((spec['name'], spec['inputSchema']['json']['required']), ('read_file', ['path']))
        user, assistant, result = body['messages']
        self.assertEqual(user['content'][1], {'image': {'format': 'png', 'source': {'bytes': 'iVBORw=='}}})
        self.assertEqual(assistant['content'][0], {'reasoningContent': {'reasoningText': {'text': 'Нужно.',
                                                                                          'signature': 'sig'}}})
        self.assertEqual(assistant['content'][2], {'toolUse': {'toolUseId': 't1', 'name': 'read_file',
                                                               'input': {'path': 'a.txt'}}})
        block = result['content'][0]['toolResult']
        self.assertEqual((block['toolUseId'], block['status']), ('t1', 'error'))
        self.assertEqual([list(part) for part in block['content']], [['text'], ['image']])

    async def test_the_same_request_gives_the_same_bytes(self):
        quirks = self.quirks('bedrock')
        self.assertEqual(self.adapter.serialize(self.REQUEST, quirks), self.adapter.serialize(dict(self.REQUEST), quirks))


class WireTest(BedrockCase):
    BASE = 'https://bedrock-runtime.us-east-1.amazonaws.com'

    async def test_the_address_carries_the_encoded_model(self):
        self.assertEqual(self.adapter.chat_url(self.BASE, 'anthropic.claude-opus:0', True),
                         self.BASE + '/model/anthropic.claude-opus%3A0/converse-stream')
        self.assertEqual(self.adapter.chat_url(self.BASE, 'm', False), self.BASE + '/model/m/converse')

    async def test_a_key_pair_signs_an_api_key_is_a_bearer(self):
        url = self.BASE + '/model/m/converse-stream'
        signed = self.adapter.request_headers(True, 'AKIDEXAMPLE:secret', {}, url=url, body='{}', now=1440938160.0)
        self.assertTrue(signed['Authorization'].startswith('AWS4-HMAC-SHA256 Credential=AKIDEXAMPLE/20150830/'
                                                           'us-east-1/bedrock/aws4_request'))
        session = self.adapter.request_headers(True, 'AK:secret:session', {}, url=url, body='{}', now=1440938160.0)
        self.assertEqual(session['X-Amz-Security-Token'], 'session')
        bearer = self.adapter.request_headers(True, 'ABSKbedrockapikey1992', {}, url=url, body='{}', now=0.0)
        self.assertEqual(bearer['Authorization'], 'Bearer ABSKbedrockapikey1992')

    async def test_the_models_list_lives_on_the_control_host(self):
        catalogs = importlib.import_module('modules.inference.providers.families.catalogs')
        source = catalogs.sources_of(self.quirks('bedrock').models_sources)[0]
        self.assertEqual(source.url(self.BASE), 'https://bedrock.us-east-1.amazonaws.com/foundation-models')
        gateway = 'https://bedrock-runtime.gateway.example:8443/v1'
        self.assertEqual(source.url(gateway), gateway + '/foundation-models')
        listed = json.dumps({'modelSummaries': [
            {'modelId': 'anthropic.claude-opus-5-5', 'outputModalities': ['TEXT'], 'inputModalities': ['TEXT', 'IMAGE'],
             'responseStreamingSupported': True},
            {'modelId': 'amazon.titan-embed-text-v2:0', 'outputModalities': ['EMBEDDING'], 'inputModalities': ['TEXT']}]})
        facts = source.parse(listed)
        self.assertEqual([(f.name, f.modalities) for f in facts], [('anthropic.claude-opus-5-5', ('text', 'image'))])

    async def test_the_family_reads_bytes_and_is_registered(self):
        base = importlib.import_module('modules.inference.providers.families.base')
        family = importlib.import_module('modules.inference.providers.families.family')
        self.assertIs(type(base.family_of('BEDROCK')), self.family.BedrockFamily)
        self.assertEqual(self.adapter.reading, family.READ_BYTES)
