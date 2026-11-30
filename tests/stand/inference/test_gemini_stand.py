# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Семейство `GEMINI` (`generateContent` / `streamGenerateContent?alt=sse`; ТЗ семейств инференса, этап Э2; арх
инференса §8.2): разборщик потока — части `text`, мысли (`thought: true`), подписи `thoughtSignature`, вызовы
`functionCall` (целиком; id — свой, если поставщик не дал), финал по `finishReason` без маркера конца, usage
кумулятивно; однократный ответ; сериализатор — `systemInstruction`, роли `user`/`model`, `functionDeclarations`, пары
`functionCall` ↔ `functionResponse` (по имени и id), подпись мысли на первом вызове, `generationConfig`; адрес с
моделью и `alt=sse`; ключ заголовком; опрос моделей.

Фикстуры — реконструкция по документации Gemini API (решение владельца 02.11: живых записей нет)."""
import importlib
import json

from tests.stand.inference.test_openai_chat_stand import OpenAIChatCase, fixture

IMAGE = {'type': 'image', 'media_type': 'image/png', 'data': b'\x89PNG', 'name': 'chart.png'}


class GeminiCase(OpenAIChatCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.family = importlib.import_module('modules.inference.providers.families.gemini')
        self.adapter = self.family.GeminiFamily()

    def parse(self, name):
        parser = self.adapter.parser(self.adapter.wire_options(self.quirks('gemini')))
        events = []
        for line in fixture(name).split('\n'):
            events.extend(parser.feed(line))
        events.extend(parser.close())
        return events


class ParserTest(GeminiCase):
    async def test_blocked_prompt_is_terminal_in_both_modes(self):
        for body in ({'promptFeedback': {'blockReason': 'SAFETY'}},
                     {'candidates': [{'finishReason': 'SAFETY'}]}):
            parser = self.adapter.parser({})
            line = json.dumps(body)
            parser.feed('data: ' + line)
            parser.feed('')
            for events in (parser.close(), self.adapter.parse_whole(line)):
                self.assertEqual(len(events), 1)
                self.assertEqual(events[0]['reason'], 'SAFETY')
                self.assertTrue(events[0]['blocked'])

    async def test_text_parts_finish_and_cumulative_usage(self):
        events = self.parse('gemini_content.sse')
        self.assertEqual(self.texts(events, 'content'), 'Hello, мир')
        self.assertEqual((events[-1]['kind'], events[-1]['reason']), ('finish', 'STOP'))
        self.assertEqual(events[-1]['usage'], {'input': 19, 'cached_read': 9, 'output': 5},
                         'usage кумулятивен — последнее значение')

    async def test_thoughts_signature_and_two_calls_with_own_ids(self):
        events = self.parse('gemini_tools.sse')
        self.assertEqual(self.texts(events, 'thinking'), 'Нужно прочитать файл.')
        self.assertEqual(self.texts(events, 'content'), 'Читаю.')
        self.assertIn({'kind': 'signature', 'value': 'CiQB1992'}, events)
        calls = [e for e in events if e['kind'] == 'tool_call']
        self.assertEqual([(c['name'], c['arguments']) for c in calls],
                         [('read_file', {'path': 'a.txt'}), ('read_file', {'path': 'b.txt'})])
        self.assertEqual(len({c['id'] for c in calls}), 2, 'id нет у поставщика — свои, разные')
        self.assertTrue(all(c['id'] for c in calls))
        self.assertEqual(events[-1]['usage'], {'input': 40, 'output': 30, 'reasoning': 7})

    async def test_an_error_in_the_stream_is_terminal(self):
        errors = importlib.import_module('modules.inference.providers.errors')
        with self.assertRaises(errors.StreamBodyError):
            self.parse('gemini_error.sse')

    async def test_a_stream_without_a_finish_reason_is_a_network_break(self):
        parser = self.adapter.parser({})
        text = fixture('gemini_content.sse')
        for line in text[:text.rindex('data:')].split('\n'):
            parser.feed(line)
        with self.assertRaises(ConnectionResetError):
            parser.close()

    async def test_a_whole_answer_is_one_portion(self):
        events = self.adapter.parse_whole(fixture('gemini_whole.json'))
        self.assertEqual([e['kind'] for e in events], ['text', 'text', 'signature', 'tool_call', 'finish'])
        self.assertEqual(events[-1]['usage'], {'input': 100, 'cached_read': 90, 'output': 20, 'reasoning': 3})


class SerializerTest(GeminiCase):
    REQUEST = {
        'model': 'gemini-2.5-flash', 'system': 'Be brief.', 'stream': True,
        'tools': [{'name': 'read_file', 'description': 'read a file',
                   'parameters': {'type': 'object', 'properties': {'path': {'type': 'string'}}, 'required': ['path']}}],
        'messages': [
            {'role': 'user', 'content': 'hi'},
            {'role': 'assistant', 'content': 'Читаю.', 'reasoning': 'Нужно.', 'reasoning_signature': 'sig',
             'tool_calls': [{'id': 'c1', 'name': 'read_file', 'arguments': {'path': 'a.txt'}},
                            {'id': 'c2', 'name': 'read_file', 'arguments': {'path': 'b.txt'}}]},
            {'role': 'tool', 'tool_call_id': 'c1', 'content': 'text of a'},
            {'role': 'tool', 'tool_call_id': 'c2', 'content': 'no such file', 'is_error': True},
        ],
        'sampling': {'temperature': 0.5, 'top_p': 0.9, 'top_k': 40},
        'max_tokens': 1992,
    }

    def body(self, request=None):
        return json.loads(self.adapter.serialize(request or self.REQUEST, self.quirks('gemini')))

    async def test_system_tools_and_generation_config(self):
        body = self.body()
        self.assertEqual(body['systemInstruction'], {'parts': [{'text': 'Be brief.'}]})
        self.assertEqual(body['tools'][0]['functionDeclarations'][0]['name'], 'read_file')
        self.assertEqual(body['generationConfig'], {'temperature': 0.5, 'topP': 0.9, 'topK': 40,
                                                    'maxOutputTokens': 1992})
        self.assertNotIn('model', body, 'модель — в адресе запроса')
        self.assertEqual([c['role'] for c in body['contents']], ['user', 'model', 'user'])

    async def test_a_native_pair_with_the_signature_on_the_first_call(self):
        model, results = self.body()['contents'][1], self.body()['contents'][2]
        self.assertEqual(model['parts'][0], {'text': 'Читаю.'})
        self.assertEqual(model['parts'][1], {'functionCall': {'name': 'read_file', 'args': {'path': 'a.txt'},
                                                              'id': 'c1'}, 'thoughtSignature': 'sig'})
        self.assertNotIn('thoughtSignature', model['parts'][2])
        self.assertFalse(any('thought' in part for part in model['parts']), 'текст мысли не возвращается')
        self.assertNotIn('Нужно.', json.dumps(model, ensure_ascii=False), 'только подпись')
        self.assertEqual(results['parts'][0], {'functionResponse': {'name': 'read_file', 'id': 'c1',
                                                                    'response': {'result': 'text of a'}}})
        self.assertEqual(results['parts'][1]['functionResponse']['response'], {'error': 'no such file'})

    async def test_a_user_image_is_inline_data(self):
        request = {**self.REQUEST, 'messages': [{'role': 'user', 'content': [{'type': 'text', 'text': 'look'}, IMAGE]}]}
        parts = self.body(request)['contents'][0]['parts']
        self.assertEqual(parts[1], {'inlineData': {'mimeType': 'image/png', 'data': 'iVBORw=='}})

    async def test_attachments_of_a_tool_result_are_moved_by_the_common_builder(self):
        self.assertFalse(self.adapter.tool_result_attachments)

    async def test_the_same_request_gives_the_same_bytes(self):
        quirks = self.quirks('gemini')
        self.assertEqual(self.adapter.serialize(self.REQUEST, quirks), self.adapter.serialize(dict(self.REQUEST), quirks))


class WireTest(GeminiCase):
    async def test_the_address_carries_the_model_and_sse(self):
        base = 'https://generativelanguage.googleapis.com/v1beta'
        self.assertEqual(self.adapter.chat_url(base, 'gemini-2.5-flash', True),
                         base + '/models/gemini-2.5-flash:streamGenerateContent?alt=sse')
        self.assertEqual(self.adapter.chat_url(base, 'gemini-2.5-flash', False),
                         base + '/models/gemini-2.5-flash:generateContent')

    async def test_the_key_header(self):
        headers = self.adapter.request_headers(True, 'AIza', {}, url='u', body='{}', now=0.0)
        self.assertEqual(headers['x-goog-api-key'], 'AIza')
        self.assertNotIn('Authorization', headers)
        self.assertEqual(self.adapter.catalog_headers('AIza', {})['x-goog-api-key'], 'AIza')

    async def test_the_models_list_keeps_generators_with_their_window(self):
        catalogs = importlib.import_module('modules.inference.providers.families.catalogs')
        source = catalogs.sources_of(self.quirks('gemini').models_sources)[0]
        self.assertEqual(source.url('https://generativelanguage.googleapis.com/v1beta'),
                         'https://generativelanguage.googleapis.com/v1beta/models')
        facts = source.parse(fixture('gemini_models.json'))
        self.assertEqual([(f.name, f.context_window) for f in facts], [('gemini-2.5-flash', 1048576)])

    async def test_the_family_is_registered(self):
        base = importlib.import_module('modules.inference.providers.families.base')
        self.assertIs(type(base.family_of('GEMINI')), self.family.GeminiFamily)
