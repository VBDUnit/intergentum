# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Семейство `ANTHROPIC` (Messages API; ТЗ семейств инференса, этап Э1; арх инференса §7.2, §8.2): разборщик потока —
именованные события, `ping`, `error` терминален, рассуждения с подписью, сборка `tool_use` из `input_json_delta`,
usage — вход из `message_start`, выход кумулятивно из `message_delta`; однократный ответ; сериализатор — `system`
полем, тулы `input_schema`, пары `tool_use` ↔ `tool_result` (с `is_error` и вложениями), блоки рассуждений с подписью,
брейкпоинты кеша (до четырёх), детерминизм байт-в-байт; заголовки ключа; опрос моделей.

Фикстуры: `anthropic_content.sse` — пример из документации Anthropic (streaming) дословно; остальные — реконструкция по
документации (решение владельца 02.11: живых записей нет — у владельца нет ключей API)."""
import importlib
import json

from tests.stand.inference._http_stub import Reply, sse_parts
from tests.stand.inference.test_openai_chat_stand import OpenAIChatCase, fixture
from tests.stand.inference.test_openai_stand import OpenAIStandCase

IMAGE = {'type': 'image', 'media_type': 'image/png', 'data': b'\x89PNG', 'name': 'chart.png'}


class AnthropicCase(OpenAIChatCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.family = importlib.import_module('modules.inference.providers.families.anthropic')
        self.adapter = self.family.AnthropicFamily()

    def parse(self, name, *, quirks=None):
        parser = self.adapter.parser(self.adapter.wire_options(quirks or self.quirks('anthropic')))
        events = []
        for line in fixture(name).split('\n'):
            events.extend(parser.feed(line))
            if parser.done:
                break
        events.extend(parser.close())
        return events


class ParserTest(AnthropicCase):
    async def test_the_documented_stream_gives_the_text_the_reason_and_the_usage(self):
        events = self.parse('anthropic_content.sse')
        self.assertEqual(self.texts(events, 'content'), 'Hello!')
        finish = events[-1]
        self.assertEqual((finish['kind'], finish['reason']), ('finish', 'end_turn'))
        self.assertEqual(finish['usage'], {'input': 25, 'output': 15}, 'выход кумулятивен — не 1 + 15')

    async def test_thinking_signature_text_and_a_tool_use(self):
        events = self.parse('anthropic_tools.sse')
        self.assertEqual(self.texts(events, 'thinking'), 'Нужно прочитать файл.')
        self.assertIn({'kind': 'signature', 'value': 'EqQBCgIYAhIM1992'}, events)
        self.assertEqual(self.texts(events, 'content'), 'Читаю.')
        calls = [e for e in events if e['kind'] == 'tool_call']
        self.assertEqual(calls, [{'kind': 'tool_call', 'id': 'toolu_01A09q90qw90lq917835lq9', 'name': 'read_file',
                                  'arguments': {'path': 'a.txt'}}])
        finish = events[-1]
        self.assertEqual(finish['reason'], 'tool_use')
        self.assertEqual(finish['usage'], {'input': 12 + 905 + 1992, 'cached_read': 1992, 'cache_write_5m': 905,
                                           'output': 89},
                         'input — весь вход вместе с кешем: смысл строк паспорта един для всех семейств')

    async def test_an_error_event_is_terminal(self):
        errors = importlib.import_module('modules.inference.providers.errors')
        with self.assertRaises(errors.StreamBodyError):
            self.parse('anthropic_error.sse')

    async def test_a_stream_cut_before_message_stop_is_a_network_break(self):
        text = fixture('anthropic_content.sse')
        parser = self.adapter.parser({})
        for line in text[:text.index('event: message_delta')].split('\n'):
            parser.feed(line)
        with self.assertRaises(ConnectionResetError):
            parser.close()

    async def test_a_whole_answer_is_one_portion(self):
        events = self.adapter.parse_whole(fixture('anthropic_whole.json'))
        self.assertEqual([e['kind'] for e in events], ['text', 'signature', 'text', 'tool_call', 'finish'])
        self.assertEqual(events[-1]['usage'], {'input': 100, 'cached_read': 90, 'output': 20})


class SerializerTest(AnthropicCase):
    REQUEST = {
        'model': 'claude-opus-5-5', 'system': 'Be brief.', 'stream': True,
        'tools': [{'name': 'read_file', 'description': 'read a file',
                   'parameters': {'type': 'object', 'properties': {'path': {'type': 'string'}}, 'required': ['path']}}],
        'messages': [
            {'role': 'user', 'content': 'hi'},
            {'role': 'assistant', 'content': 'Читаю.', 'reasoning': 'Нужно прочитать.', 'reasoning_signature': 'sig',
             'tool_calls': [{'id': 'toolu_1', 'name': 'read_file', 'arguments': {'path': 'a.txt'}}]},
            {'role': 'tool', 'tool_call_id': 'toolu_1', 'content': 'no such file', 'is_error': True},
        ],
        'sampling': {'temperature': 0.5},
        'max_tokens': 1992,
    }

    def body(self, request=None, quirks=None):
        return json.loads(self.adapter.serialize(request or self.REQUEST, quirks or self.quirks('anthropic')))

    async def test_system_tools_limit_and_sampling(self):
        body = self.body()
        self.assertEqual(body['model'], 'claude-opus-5-5')
        self.assertEqual(body['max_tokens'], 1992)
        self.assertIs(body['stream'], True)
        self.assertEqual(body['temperature'], 0.5)
        self.assertEqual(body['system'][0]['text'], 'Be brief.')
        self.assertEqual(body['tools'][0]['name'], 'read_file')
        self.assertEqual(body['tools'][0]['input_schema']['required'], ['path'])
        self.assertNotIn('parameters', body['tools'][0])
        self.assertEqual([m['role'] for m in body['messages']], ['user', 'assistant', 'user'])

    async def test_a_native_pair_with_thinking_and_an_error_flag(self):
        assistant, result = self.body()['messages'][1], self.body()['messages'][2]
        self.assertEqual(assistant['content'][0], {'type': 'thinking', 'thinking': 'Нужно прочитать.',
                                                   'signature': 'sig'}, 'рассуждение с подписью — первым блоком')
        self.assertEqual(assistant['content'][1], {'type': 'text', 'text': 'Читаю.'})
        self.assertEqual(assistant['content'][2], {'type': 'tool_use', 'id': 'toolu_1', 'name': 'read_file',
                                                   'input': {'path': 'a.txt'}})
        block = result['content'][0]
        self.assertEqual((block['type'], block['tool_use_id'], block['is_error']), ('tool_result', 'toolu_1', True))
        self.assertEqual(block['content'], [{'type': 'text', 'text': 'no such file'}])

    async def test_thinking_without_a_signature_is_not_echoed(self):
        request = json.loads(json.dumps({**self.REQUEST, 'messages': self.REQUEST['messages']}))
        request['messages'][1]['reasoning_signature'] = None
        assistant = self.body(request)['messages'][1]
        self.assertNotIn('thinking', [block['type'] for block in assistant['content']],
                         'чужое рассуждение без подписи Anthropic отвергнет — его не шлют')

    async def test_a_tool_result_carries_its_attachments(self):
        self.assertTrue(self.adapter.tool_result_attachments)
        request = {**self.REQUEST, 'messages': self.REQUEST['messages'][:2] + [
            {'role': 'tool', 'tool_call_id': 'toolu_1', 'content': [{'type': 'text', 'text': 'done\nchart.png'}, IMAGE]}]}
        block = self.body(request)['messages'][2]['content'][0]
        self.assertEqual([part['type'] for part in block['content']], ['text', 'image'])
        self.assertEqual(block['content'][1]['source'], {'type': 'base64', 'media_type': 'image/png',
                                                         'data': 'iVBORw=='})

    async def test_consecutive_results_and_a_user_reply_are_one_user_turn_results_first(self):
        request = {**self.REQUEST, 'messages': [
            {'role': 'user', 'content': 'hi'},
            {'role': 'assistant', 'content': '', 'tool_calls': [{'id': 't1', 'name': 'read_file', 'arguments': {}},
                                                                {'id': 't2', 'name': 'read_file', 'arguments': {}}]},
            {'role': 'tool', 'tool_call_id': 't1', 'content': 'a'},
            {'role': 'tool', 'tool_call_id': 't2', 'content': 'b'},
            {'role': 'user', 'content': 'and?'}]}
        messages = self.body(request)['messages']
        self.assertEqual([m['role'] for m in messages], ['user', 'assistant', 'user'])
        self.assertEqual([block['type'] for block in messages[2]['content']], ['tool_result', 'tool_result', 'text'])

    async def test_cache_breakpoints_at_most_four_on_stable_places(self):
        body = self.body()
        marks = []
        for tool in body['tools']:
            marks.append(('tool', 'cache_control' in tool))
        for block in body['system']:
            marks.append(('system', 'cache_control' in block))
        count = sum(1 for _, marked in marks if marked)
        for message in body['messages']:
            count += sum(1 for block in message['content'] if 'cache_control' in block)
        self.assertLessEqual(count, 4)
        self.assertIn('cache_control', body['tools'][-1], 'после тулов')
        self.assertIn('cache_control', body['system'][-1], 'после system')
        self.assertIn('cache_control', body['messages'][-1]['content'][-1], 'скользящий — по концу истории')

    async def test_the_prefix_bytes_do_not_change_from_turn_to_turn(self):
        """Кеш-инвариант §7.2: следующий ход дописывает историю — байты префикса (тулы, system, прошлые реплики без
        брейкпоинта) не меняются."""
        first = self.body()
        second = self.body({**self.REQUEST, 'messages': self.REQUEST['messages'] + [
            {'role': 'assistant', 'content': 'Файла нет.'}, {'role': 'user', 'content': 'ok'}]})
        self.assertEqual(first['tools'], second['tools'])
        self.assertEqual(first['system'], second['system'])
        self.assertEqual(first['messages'][:2], second['messages'][:2])

    async def test_the_same_request_gives_the_same_bytes(self):
        quirks = self.quirks('anthropic')
        self.assertEqual(self.adapter.serialize(self.REQUEST, quirks), self.adapter.serialize(dict(self.REQUEST), quirks))

    async def test_a_user_image_is_a_base64_block(self):
        request = {**self.REQUEST, 'messages': [{'role': 'user', 'content': [{'type': 'text', 'text': 'look'}, IMAGE]}]}
        content = self.body(request)['messages'][0]['content']
        self.assertEqual([part['type'] for part in content], ['text', 'image'])

    async def test_the_limit_is_required_by_the_protocol(self):
        self.assertTrue(self.adapter.requires_max_tokens)


class WireTest(AnthropicCase):
    async def test_the_key_and_the_version_headers(self):
        url = self.adapter.chat_url('https://api.anthropic.com/v1', 'claude-opus-5-5', True)
        self.assertEqual(url, 'https://api.anthropic.com/v1/messages')
        wire = self.adapter.wire_options(self.quirks('anthropic'))
        headers = self.adapter.request_headers(True, 'sk-ant', wire, url=url, body='{}', now=0.0)
        self.assertEqual(headers['x-api-key'], 'sk-ant')
        self.assertEqual(headers['anthropic-version'], '2023-06-01')
        self.assertNotIn('Authorization', headers)
        catalog = self.adapter.catalog_headers('sk-ant', wire)
        self.assertEqual((catalog['x-api-key'], catalog['anthropic-version']), ('sk-ant', '2023-06-01'))
        self.assertNotIn('Authorization', catalog)

    async def test_the_models_list_reads_ids(self):
        catalogs = importlib.import_module('modules.inference.providers.families.catalogs')
        sources = catalogs.sources_of(self.quirks('anthropic').models_sources)
        names = [facts.name for facts in sources[0].parse(fixture('anthropic_models.json'))]
        self.assertEqual(names, ['claude-opus-5-5', 'claude-haiku-5-5'])

    async def test_the_family_is_registered(self):
        base = importlib.import_module('modules.inference.providers.families.base')
        self.assertIs(type(base.family_of('ANTHROPIC')), self.family.AnthropicFamily)


class LiveTest(OpenAIStandCase):
    """Сквозной путь конвейера на сокете-заглушке: сборка → тело Messages → поток → ответ с паспортом."""
    LAB = {'family': 'ANTHROPIC', 'dialect': 'anthropic', 'model': 'claude-opus-5-5'}

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.stub.on('/v1/models', Reply(200, [fixture('anthropic_models.json')], content_type='application/json'))
        self.stub.on('/v1/messages', Reply(200, sse_parts(fixture('anthropic_content.sse'))))

    async def test_a_stream_becomes_the_answer_and_the_limit_is_always_sent(self):
        agent = self.lab_agent()
        self.add(agent, 'hi')
        await self.settle(agent)
        self.assertEqual(self.text_of(self.answers(agent)[0]), 'Hello!')
        usage = self.meta_of(self.answers(agent)[0])['inference.usage']
        self.assertEqual(usage['input']['value'], 25)
        path, headers, body = self.posted()
        self.assertEqual(path, '/v1/messages')
        self.assertEqual(headers.get('anthropic-version'), '2023-06-01')
        self.assertEqual(body['max_tokens'], 4096, 'предела нет нигде — умолчание диалекта (протокол требует)')
        self.assertEqual(body['messages'][-1]['role'], 'user')


class NoLimitTest(OpenAIStandCase):
    """Протокол требует предел, а его нет ни в регулировке, ни у модели, ни у диалекта — запрос не уходит, ошибка
    громкая (иначе 400 на каждом запросе и повторы впустую)."""
    DIALECTS = {'anthropic_nolimit': {'tools_placement': 'field', 'mid_system': 'to_user',
                                      'tool_result_error_flag': True, 'models_sources': ['openai']}}
    LAB = {'family': 'ANTHROPIC', 'dialect': 'anthropic_nolimit', 'model': 'claude-opus-5-5'}

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.stub.on('/v1/models', Reply(200, [fixture('anthropic_models.json')], content_type='application/json'))
        self.stub.on('/v1/messages', Reply(200, sse_parts(fixture('anthropic_content.sse'))))

    async def test_no_request_and_a_loud_error(self):
        agent = self.lab_agent()
        self.add(agent, 'hi')
        ok = await self.wait_for(lambda: self.notifications(self.kernel, 'inference.max_tokens_required'), 5.0)
        self.assertTrue(ok, 'оповещение о недостающем пределе')
        await self.quiet()
        self.assertEqual([r for r in self.stub.requests if r[0] == 'POST'], [])
