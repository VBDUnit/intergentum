# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Семейство `OPENAI_RESPONSES` (`/responses`; ТЗ семейств инференса, этап Э4; арх инференса §8.2): разборщик потока —
типизированные события `response.*` (текст, сводка рассуждений, сборка `function_call` из дельт аргументов,
зашифрованное рассуждение — подписью), финал `completed` / `incomplete` с причиной, `failed` терминален; однократный
ответ; сериализатор — `instructions`, элементы `input` (сообщения, `function_call`, `function_call_output`,
`reasoning` с `encrypted_content`), без хранения на стороне OpenAI (`store: false`); ключ — по диалекту.

Фикстуры — реконструкция по документации Responses API (решение владельца 02.11: живых записей нет)."""
import importlib
import json

from tests.stand.inference.test_openai_chat_stand import OpenAIChatCase, fixture

IMAGE = {'type': 'image', 'media_type': 'image/png', 'data': b'\x89PNG', 'name': 'chart.png'}


class ResponsesCase(OpenAIChatCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.family = importlib.import_module('modules.inference.providers.families.openai_responses')
        self.adapter = self.family.OpenAIResponsesFamily()

    def parse(self, name):
        parser = self.adapter.parser(self.adapter.wire_options(self.quirks('openai_responses')))
        events = []
        for line in fixture(name).split('\n'):
            events.extend(parser.feed(line))
            if parser.done:
                break
        events.extend(parser.close())
        return events


class ParserTest(ResponsesCase):
    async def test_refusal_survives_snapshots_without_repeated_text(self):
        item = {'type': 'message', 'content': [{'type': 'refusal', 'refusal': 'Cannot comply.'}]}
        final = {'type': 'response.completed', 'response': {'status': 'completed', 'output': [item]}}
        delta = [{'type': 'response.refusal.delta', 'delta': text} for text in ('Cannot ', 'comply.')]
        done = {'type': 'response.output_item.done', 'item': item}
        for records in ([*delta, done, final], [done, final], [final]):
            parser = self.adapter.parser({})
            events = []
            for record in records:
                parser.feed('data: ' + json.dumps(record))
                events.extend(parser.feed(''))
            events.extend(parser.close())
            self.assertEqual(self.texts(events, 'content'), 'Cannot comply.')
        whole = self.adapter.parse_whole(json.dumps(final['response']))
        self.assertEqual(self.texts(whole, 'content'), 'Cannot comply.')

    async def test_text_finish_and_usage(self):
        events = self.parse('responses_content.sse')
        self.assertEqual(self.texts(events, 'content'), 'Hello, мир')
        self.assertEqual((events[-1]['kind'], events[-1]['reason']), ('finish', 'completed'))
        self.assertEqual(events[-1]['usage'], {'input': 19, 'cached_read': 9, 'output': 5, 'reasoning': 0})

    async def test_reasoning_signature_a_call_and_an_incomplete_reason(self):
        events = self.parse('responses_tools.sse')
        self.assertEqual(self.texts(events, 'thinking'), 'Нужно прочитать файл.')
        self.assertIn({'kind': 'signature', 'value': 'gAAAA1992'}, events)
        self.assertEqual([e for e in events if e['kind'] == 'tool_call'],
                         [{'kind': 'tool_call', 'id': 'call_905', 'name': 'read_file', 'arguments': {'path': 'a.txt'}}])
        self.assertEqual(events[-1]['reason'], 'max_output_tokens')

    async def test_a_failed_response_is_terminal(self):
        errors = importlib.import_module('modules.inference.providers.errors')
        with self.assertRaises(errors.StreamBodyError):
            self.parse('responses_failed.sse')

    async def test_a_stream_without_a_final_event_is_a_network_break(self):
        parser = self.adapter.parser({})
        text = fixture('responses_content.sse')
        for line in text[:text.index('event: response.completed')].split('\n'):
            parser.feed(line)
        with self.assertRaises(ConnectionResetError):
            parser.close()

    async def test_a_whole_answer_is_one_portion(self):
        events = self.adapter.parse_whole(fixture('responses_whole.json'))
        self.assertEqual([e['kind'] for e in events], ['text', 'signature', 'text', 'tool_call', 'finish'])
        self.assertEqual(events[-1]['usage'], {'input': 100, 'cached_read': 90, 'output': 20, 'reasoning': 3})


class SerializerTest(ResponsesCase):
    REQUEST = {
        'model': 'gpt-5', 'system': 'Be brief.', 'stream': True,
        'tools': [{'name': 'read_file', 'description': 'read a file',
                   'parameters': {'type': 'object', 'properties': {'path': {'type': 'string'}}, 'required': ['path']}}],
        'messages': [
            {'role': 'user', 'content': [{'type': 'text', 'text': 'look'}, IMAGE]},
            {'role': 'assistant', 'content': 'Читаю.', 'reasoning': 'Нужно.', 'reasoning_signature': 'gAAAA',
             'tool_calls': [{'id': 'call_1', 'name': 'read_file', 'arguments': {'path': 'a.txt'}}]},
            {'role': 'tool', 'tool_call_id': 'call_1', 'content': 'text of a', 'is_error': True},
        ],
        'sampling': {'temperature': 0.5},
        'max_tokens': 1992,
    }

    def body(self, request=None):
        return json.loads(self.adapter.serialize(request or self.REQUEST, self.quirks('openai_responses')))

    async def test_instructions_tools_limit_and_no_storage(self):
        body = self.body()
        self.assertEqual(body['instructions'], 'Be brief.')
        self.assertEqual(body['tools'][0], {'type': 'function', 'name': 'read_file', 'description': 'read a file',
                                            'parameters': self.REQUEST['tools'][0]['parameters']})
        self.assertEqual((body['max_output_tokens'], body['temperature']), (1992, 0.5))
        self.assertIs(body['store'], False)
        self.assertEqual(body['include'], ['reasoning.encrypted_content'])

    async def test_input_items_in_order(self):
        items = self.body()['input']
        self.assertEqual(items[0], {'role': 'user', 'content': [
            {'type': 'input_text', 'text': 'look'}, {'type': 'input_image', 'image_url': 'data:image/png;base64,iVBORw=='}]})
        self.assertEqual(items[1], {'type': 'reasoning', 'encrypted_content': 'gAAAA', 'summary': []})
        self.assertEqual(items[2], {'role': 'assistant', 'content': [{'type': 'output_text', 'text': 'Читаю.'}]})
        self.assertEqual(items[3], {'type': 'function_call', 'call_id': 'call_1', 'name': 'read_file',
                                    'arguments': '{"path":"a.txt"}'})
        self.assertEqual(items[4], {'type': 'function_call_output', 'call_id': 'call_1', 'output': 'text of a'})

    async def test_the_same_request_gives_the_same_bytes(self):
        quirks = self.quirks('openai_responses')
        self.assertEqual(self.adapter.serialize(self.REQUEST, quirks), self.adapter.serialize(dict(self.REQUEST), quirks))


class WireTest(ResponsesCase):
    async def test_the_address_and_the_key(self):
        self.assertEqual(self.adapter.chat_url('https://api.openai.com/v1', 'gpt-5', True),
                         'https://api.openai.com/v1/responses')
        bearer = self.adapter.request_headers(True, 'k', self.adapter.wire_options(self.quirks('openai_responses')),
                                              url='u', body='{}', now=0.0)
        self.assertEqual(bearer['Authorization'], 'Bearer k')
        azure = self.adapter.request_headers(True, 'k', self.adapter.wire_options(self.quirks('azure_responses')),
                                             url='u', body='{}', now=0.0)
        self.assertEqual(azure.get('api-key'), 'k')

    async def test_the_family_is_registered(self):
        base = importlib.import_module('modules.inference.providers.families.base')
        self.assertIs(type(base.family_of('OPENAI_RESPONSES')), self.family.OpenAIResponsesFamily)
