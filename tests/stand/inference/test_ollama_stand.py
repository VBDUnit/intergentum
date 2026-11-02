# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Семейство `OLLAMA_NATIVE` (`/api/chat`; ТЗ семейств инференса, этап Э3; арх инференса §8.2): разборщик NDJSON —
`message.content`, `message.thinking`, `message.tool_calls` (без id у поставщика — свои), финал `done:true` с
`done_reason` и счётчиками; ошибка строкой `{"error": …}`; однократный ответ; сериализатор — роли как есть (system
посреди ленты родной), картинки `images`, вызов ↔ результат (`tool_name`), сэмплинг и предел ответа — `options`;
опрос моделей `GET /api/tags`.

Фикстуры — реконструкция по документации Ollama API (решение владельца 02.11: живых записей нет)."""
import importlib
import json

from tests.stand.inference.test_openai_chat_stand import OpenAIChatCase, fixture

IMAGE = {'type': 'image', 'media_type': 'image/png', 'data': b'\x89PNG', 'name': 'chart.png'}


class OllamaCase(OpenAIChatCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.family = importlib.import_module('modules.inference.providers.families.ollama')
        self.adapter = self.family.OllamaFamily()

    def parse(self, name):
        parser = self.adapter.parser(self.adapter.wire_options(self.quirks('ollama')))
        events = []
        for line in fixture(name).split('\n'):
            events.extend(parser.feed(line))
            if parser.done:
                break
        events.extend(parser.close())
        return events


class ParserTest(OllamaCase):
    async def test_content_finish_and_counters(self):
        events = self.parse('ollama_content.ndjson')
        self.assertEqual(self.texts(events, 'content'), 'Hello, мир')
        self.assertEqual((events[-1]['kind'], events[-1]['reason']), ('finish', 'stop'))
        self.assertEqual(events[-1]['usage'], {'input': 19, 'output': 5})

    async def test_thinking_and_two_calls_with_own_ids(self):
        events = self.parse('ollama_tools.ndjson')
        self.assertEqual(self.texts(events, 'thinking'), 'Нужно прочитать файл.')
        calls = [e for e in events if e['kind'] == 'tool_call']
        self.assertEqual([(c['name'], c['arguments']) for c in calls],
                         [('read_file', {'path': 'a.txt'}), ('read_file', {'path': 'b.txt'})])
        self.assertEqual(len({c['id'] for c in calls}), 2)
        self.assertTrue(all(c['id'] for c in calls))

    async def test_an_error_line_is_terminal(self):
        errors = importlib.import_module('modules.inference.providers.errors')
        with self.assertRaises(errors.StreamBodyError):
            self.parse('ollama_error.ndjson')

    async def test_a_stream_without_done_is_a_network_break(self):
        parser = self.adapter.parser({})
        parser.feed(fixture('ollama_content.ndjson').split('\n')[0])
        with self.assertRaises(ConnectionResetError):
            parser.close()

    async def test_a_whole_answer_is_one_portion(self):
        events = self.adapter.parse_whole(fixture('ollama_whole.json'))
        self.assertEqual([e['kind'] for e in events], ['text', 'text', 'tool_call', 'finish'])
        self.assertEqual(events[-1]['usage'], {'input': 100, 'output': 20})


class SerializerTest(OllamaCase):
    REQUEST = {
        'model': 'qwen3:8b', 'system': 'Be brief.', 'stream': True,
        'tools': [{'name': 'read_file', 'description': 'read a file',
                   'parameters': {'type': 'object', 'properties': {'path': {'type': 'string'}}, 'required': ['path']}}],
        'messages': [
            {'role': 'user', 'content': 'hi'},
            {'role': 'assistant', 'content': 'Читаю.',
             'tool_calls': [{'id': 'c1', 'name': 'read_file', 'arguments': {'path': 'a.txt'}}]},
            {'role': 'tool', 'tool_call_id': 'c1', 'content': 'text of a'},
            {'role': 'system', 'content': 'mid'},
        ],
        'sampling': {'temperature': 0.5, 'top_k': 20, 'repetition_penalty': 1.05},
        'max_tokens': 1992,
    }

    def body(self, request=None):
        return json.loads(self.adapter.serialize(request or self.REQUEST, self.quirks('ollama')))

    async def test_messages_tools_and_options(self):
        body = self.body()
        self.assertEqual((body['model'], body['stream']), ('qwen3:8b', True))
        self.assertEqual(body['messages'][0], {'role': 'system', 'content': 'Be brief.'})
        self.assertEqual(body['messages'][-1], {'role': 'system', 'content': 'mid'}, 'system посреди ленты — родной')
        self.assertEqual(body['tools'][0]['function']['name'], 'read_file')
        self.assertEqual(body['options'], {'temperature': 0.5, 'top_k': 20, 'repeat_penalty': 1.05,
                                           'num_predict': 1992})

    async def test_a_native_pair(self):
        messages = self.body()['messages']
        self.assertEqual(messages[2]['tool_calls'], [{'function': {'name': 'read_file', 'arguments': {'path': 'a.txt'}}}])
        self.assertEqual(messages[3], {'role': 'tool', 'content': 'text of a', 'tool_name': 'read_file'})

    async def test_a_user_image_goes_to_images(self):
        request = {**self.REQUEST, 'messages': [{'role': 'user', 'content': [{'type': 'text', 'text': 'look'}, IMAGE]}]}
        message = self.body(request)['messages'][1]
        self.assertEqual(message, {'role': 'user', 'content': 'look', 'images': ['iVBORw==']})

    async def test_attachments_of_a_tool_result_are_moved_by_the_common_builder(self):
        self.assertFalse(self.adapter.tool_result_attachments)

    async def test_the_same_request_gives_the_same_bytes(self):
        quirks = self.quirks('ollama')
        self.assertEqual(self.adapter.serialize(self.REQUEST, quirks), self.adapter.serialize(dict(self.REQUEST), quirks))


class WireTest(OllamaCase):
    async def test_the_address_and_the_models_list(self):
        self.assertEqual(self.adapter.chat_url('http://127.0.0.1:11434', 'qwen3:8b', True),
                         'http://127.0.0.1:11434/api/chat')
        catalogs = importlib.import_module('modules.inference.providers.families.catalogs')
        source = catalogs.sources_of(self.quirks('ollama').models_sources)[0]
        self.assertEqual(source.url('http://127.0.0.1:11434'), 'http://127.0.0.1:11434/api/tags')
        self.assertEqual([f.name for f in source.parse(fixture('ollama_tags.json'))], ['qwen3:8b', 'llava:7b'])

    async def test_the_family_is_registered_and_reads_lines(self):
        base = importlib.import_module('modules.inference.providers.families.base')
        family = importlib.import_module('modules.inference.providers.families.family')
        self.assertIs(type(base.family_of('OLLAMA_NATIVE')), self.family.OllamaFamily)
        self.assertEqual(self.adapter.reading, family.READ_LINES)
