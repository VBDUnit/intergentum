# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Семейство `COHERE` (Chat v2 `/v2/chat`; ТЗ семейств инференса, этап Э5; арх инференса §8.2): разборщик потока —
`content-delta`, план тулов (`tool-plan-delta`) — рассуждением, сборка вызова из `tool-call-*`, финал `message-end` с
`finish_reason` и usage (`tokens`, иначе `billed_units`); однократный ответ; сериализатор — роли с `system`, вызов ↔
результат (`tool_call_id`), картинки `image_url`, сэмплинг `p` / `k`; опрос моделей `GET /v1/models` (только чат).

Фикстуры — реконструкция по документации Cohere API (решение владельца 02.11: живых записей нет)."""
import importlib
import json

from tests.stand.inference.test_openai_chat_stand import OpenAIChatCase, fixture

IMAGE = {'type': 'image', 'media_type': 'image/png', 'data': b'\x89PNG', 'name': 'chart.png'}


class CohereCase(OpenAIChatCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.family = importlib.import_module('modules.inference.providers.families.cohere')
        self.adapter = self.family.CohereFamily()

    def parse(self, name):
        parser = self.adapter.parser(self.adapter.wire_options(self.quirks('cohere')))
        events = []
        for line in fixture(name).split('\n'):
            events.extend(parser.feed(line))
            if parser.done:
                break
        events.extend(parser.close())
        return events


class ParserTest(CohereCase):
    async def test_text_finish_and_usage(self):
        events = self.parse('cohere_content.sse')
        self.assertEqual(self.texts(events, 'content'), 'Hello, мир')
        self.assertEqual((events[-1]['kind'], events[-1]['reason']), ('finish', 'COMPLETE'))
        self.assertEqual(events[-1]['usage'], {'input': 200, 'output': 5}, 'tokens — весь вход, billed — не весь')

    async def test_a_plan_and_an_assembled_call(self):
        events = self.parse('cohere_tools.sse')
        self.assertEqual(self.texts(events, 'thinking'), 'Нужно прочитать файл.')
        self.assertEqual([e for e in events if e['kind'] == 'tool_call'],
                         [{'kind': 'tool_call', 'id': 'read_file_1992', 'name': 'read_file',
                           'arguments': {'path': 'a.txt'}}])
        self.assertEqual(events[-1]['reason'], 'TOOL_CALL')

    async def test_a_stream_without_message_end_is_a_network_break(self):
        parser = self.adapter.parser({})
        text = fixture('cohere_content.sse')
        for line in text[:text.index('event: message-end')].split('\n'):
            parser.feed(line)
        with self.assertRaises(ConnectionResetError):
            parser.close()

    async def test_a_whole_answer_is_one_portion(self):
        events = self.adapter.parse_whole(fixture('cohere_whole.json'))
        self.assertEqual([e['kind'] for e in events], ['text', 'text', 'tool_call', 'finish'])
        self.assertEqual(events[-1]['usage'], {'input': 100, 'output': 20})


class ErrorTest(CohereCase):
    async def test_an_error_body_is_terminal(self):
        errors = importlib.import_module('modules.inference.providers.errors')
        with self.assertRaises(errors.StreamBodyError):
            self.adapter.parse_whole('{"message": "invalid api token"}')


class SerializerTest(CohereCase):
    REQUEST = {
        'model': 'command-a-03-2025', 'system': 'Be brief.', 'stream': True,
        'tools': [{'name': 'read_file', 'description': 'read a file',
                   'parameters': {'type': 'object', 'properties': {'path': {'type': 'string'}}, 'required': ['path']}}],
        'messages': [
            {'role': 'user', 'content': [{'type': 'text', 'text': 'look'}, IMAGE]},
            {'role': 'assistant', 'content': '', 'tool_calls': [{'id': 'c1', 'name': 'read_file',
                                                                 'arguments': {'path': 'a.txt'}}]},
            {'role': 'tool', 'tool_call_id': 'c1', 'content': 'text of a'},
        ],
        'sampling': {'temperature': 0.5, 'top_p': 0.9, 'top_k': 40},
        'max_tokens': 1992,
    }

    def body(self, request=None):
        return json.loads(self.adapter.serialize(request or self.REQUEST, self.quirks('cohere')))

    async def test_messages_tools_and_sampling(self):
        body = self.body()
        self.assertEqual(body['messages'][0], {'role': 'system', 'content': 'Be brief.'})
        self.assertEqual(body['messages'][1]['content'][1], {'type': 'image_url',
                                                             'image_url': {'url': 'data:image/png;base64,iVBORw=='}})
        self.assertEqual(body['messages'][2]['tool_calls'], [{'id': 'c1', 'type': 'function', 'function': {
            'name': 'read_file', 'arguments': '{"path":"a.txt"}'}}])
        self.assertEqual(body['messages'][3], {'role': 'tool', 'tool_call_id': 'c1', 'content': 'text of a'})
        self.assertEqual((body['temperature'], body['p'], body['k'], body['max_tokens']), (0.5, 0.9, 40, 1992))
        self.assertEqual(body['tools'][0]['function']['name'], 'read_file')

    async def test_the_same_request_gives_the_same_bytes(self):
        quirks = self.quirks('cohere')
        self.assertEqual(self.adapter.serialize(self.REQUEST, quirks), self.adapter.serialize(dict(self.REQUEST), quirks))


class WireTest(CohereCase):
    async def test_the_address_and_the_models_list(self):
        self.assertEqual(self.adapter.chat_url('https://api.cohere.com', 'command-a-03-2025', True),
                         'https://api.cohere.com/v2/chat')
        catalogs = importlib.import_module('modules.inference.providers.families.catalogs')
        source = catalogs.sources_of(self.quirks('cohere').models_sources)[0]
        self.assertEqual(source.url('https://api.cohere.com'), 'https://api.cohere.com/v1/models')
        facts = source.parse(fixture('cohere_models.json'))
        self.assertEqual([(f.name, f.context_window) for f in facts], [('command-a-03-2025', 256000)])

    async def test_the_family_is_registered(self):
        base = importlib.import_module('modules.inference.providers.families.base')
        self.assertIs(type(base.family_of('COHERE')), self.family.CohereFamily)
