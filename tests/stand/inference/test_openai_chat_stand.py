# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Семейство `OPENAI_CHAT` на записанных байтах (ТЗ 2.2 §2.6, §7.2; арх инференса §8.2): парсер SSE — дельты полей,
сборка `tool_calls` по индексам, `[DONE]`, `usage`, событие ошибки в теле, комментарии, `\\r\\n`, обрыв без конца;
однократный ответ; сериализатор — поля диалекта, тулы функциями, пары вызов ↔ результат, детерминизм байт-в-байт.

Код семейства берётся из копии модуля, загруженной стендом: модуль в процессе — одна папка (загрузчик ядра), прямой
импорт из репозитория занял бы имя пакета другой папкой. Фикстуры — синтетика по документированному формату Chat
Completions (живых проб LM Studio в окружении захода нет — отчёт)."""
import importlib
import json
import os

from tests.stand.inference._support import InferenceStandCase

FIXTURES = os.path.join(os.path.dirname(__file__), 'fixtures')


def fixture(name):
    with open(os.path.join(FIXTURES, name), encoding='utf-8', newline='') as stream:
        return stream.read()


class OpenAIChatCase(InferenceStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.family = importlib.import_module('modules.inference.providers.families.openai_chat')
        self.knowledge = importlib.import_module('modules.inference.providers.knowledge')

    def quirks(self, name='openai', **changes):
        state = importlib.import_module('modules.inference.state')
        import dataclasses
        return dataclasses.replace(state.DIALECTS[name], **changes)

    def parse(self, name, *, quirks=None):
        """Все события потока фикстуры: строки по одной, как их отдаёт транспорт."""
        parser = self.family.StreamParser(self.family.parser_flags(quirks or self.quirks()))
        events = []
        for line in fixture(name).split('\n'):
            events.extend(parser.feed(line))
            if parser.done:
                break
        events.extend(parser.close())
        return events

    @staticmethod
    def texts(events, field):
        return ''.join(e['text'] for e in events if e['kind'] == 'text' and e['field'] == field)


class ParserTest(OpenAIChatCase):
    async def test_content_deltas_finish_and_usage(self):
        events = self.parse('content.sse')
        self.assertEqual(self.texts(events, 'content'), 'Hello, мир')
        finish = events[-1]
        self.assertEqual(finish['kind'], 'finish')
        self.assertEqual(finish['reason'], 'stop')
        self.assertEqual(finish['usage'], {'input': 19, 'output': 5, 'cached_read': 9, 'reasoning': 0})

    async def test_reasoning_goes_to_the_thinking_field(self):
        events = self.parse('reasoning.sse')
        self.assertEqual(self.texts(events, 'thinking'), 'думаю…')
        self.assertEqual(self.texts(events, 'content'), 'ответ')
        self.assertLess(events.index(next(e for e in events if e.get('field') == 'thinking')),
                        events.index(next(e for e in events if e.get('field') == 'content')))

    async def test_tool_call_deltas_are_assembled_by_index(self):
        events = self.parse('tool_calls.sse')
        calls = [e for e in events if e['kind'] == 'tool_call']
        self.assertEqual([(c['id'], c['name'], c['arguments']) for c in calls],
                         [('call_a1992', 'read_file', {'path': 'a.txt'}), ('call_b0905', 'list_dir', {'path': '.'})],
                         'вызовы — собранными, по порядку индексов, после конца аргументов')
        self.assertEqual(events[-1]['reason'], 'tool_calls')

    async def test_broken_arguments_come_raw(self):
        events = self.parse('broken_arguments.sse')
        self.assertEqual([e['kind'] for e in events if e['kind'].startswith('tool_call')], ['tool_call_raw'])
        raw = next(e for e in events if e['kind'] == 'tool_call_raw')
        self.assertEqual((raw['name'], raw['arguments_text']), ('read_file', '{"path": "a.t'))

    async def test_an_error_event_in_the_body_is_terminal(self):
        errors = importlib.import_module('modules.inference.providers.errors')
        with self.assertRaises(errors.StreamBodyError) as caught:
            self.parse('error_in_body.sse')
        self.assertIn('model crashed', caught.exception.body)

    async def test_comments_and_crlf_are_skipped(self):
        self.assertEqual(self.texts(self.parse('comments.sse', quirks=self.quirks('openrouter')), 'content'), 'ab')
        events = self.parse('crlf.sse')
        self.assertEqual(self.texts(events, 'content'), 'xy')
        self.assertEqual(events[-1]['reason'], 'length')

    async def test_a_stream_cut_before_its_end_is_a_network_break(self):
        with self.assertRaises(ConnectionError):
            self.parse('cut.sse')

    async def test_a_whole_answer_is_one_portion(self):
        events = self.family.parse_whole(fixture('whole.json'))
        self.assertEqual(self.texts(events, 'thinking'), 'надо прочитать')
        self.assertEqual(self.texts(events, 'content'), 'Смотрю.')
        call = next(e for e in events if e['kind'] == 'tool_call')
        self.assertEqual((call['id'], call['name'], call['arguments']), ('call_d1992', 'read_file', {'path': 'b.txt'}))
        self.assertEqual((events[-1]['reason'], events[-1]['usage']), ('tool_calls', {'input': 9, 'output': 5}))

    async def test_model_lists(self):
        self.assertEqual(self.family.parse_models(fixture('models.json')), ['qwen-905', 'llama-1992'])
        self.assertEqual(self.family.parse_models(fixture('models_v0.json'), loaded_first=True),
                         ['qwen-905', 'llama-1992'], 'загруженная — первой: модель «по умолчанию» у LM Studio')


class SerializerTest(OpenAIChatCase):
    REQUEST = {
        'model': 'qwen-905', 'system': 'Be brief.', 'stream': True,
        'tools': [{'name': 'read_file', 'description': 'read a file',
                   'parameters': {'type': 'object', 'properties': {'path': {'type': 'string', 'description': 'path'},
                                                                   'files': {'type': 'string', 'description': 'inputs'}},
                                  'required': ['path']}}],
        'messages': [
            {'role': 'user', 'content': 'hi'},
            {'role': 'assistant', 'content': '', 'reasoning': 'r', 'reasoning_signature': None,
             'tool_calls': [{'id': 'call_1', 'name': 'read_file', 'arguments': {'path': 'a.txt'}}]},
            {'role': 'tool', 'tool_call_id': 'call_1', 'content': 'text of a', 'is_error': True},
        ],
        'sampling': {'temperature': 0.5, 'top_p': 0.9},
        'max_tokens': 192,
    }

    def body(self, quirks, request=None):
        return json.loads(self.family.serialize(request or self.REQUEST, quirks))

    async def test_openai_dialect_fields(self):
        body = self.body(self.quirks('openai'))
        self.assertEqual(body['model'], 'qwen-905')
        self.assertEqual(body['messages'][0], {'role': 'system', 'content': 'Be brief.'})
        self.assertIs(body['stream'], True)
        self.assertEqual(body['stream_options'], {'include_usage': True})
        self.assertEqual(body['max_completion_tokens'], 192)
        self.assertNotIn('max_tokens', body)
        self.assertEqual((body['temperature'], body['top_p']), (0.5, 0.9))
        tool = body['tools'][0]
        self.assertEqual(tool['type'], 'function')
        self.assertEqual(tool['function']['name'], 'read_file')
        schema = tool['function']['parameters']
        self.assertEqual(schema['type'], 'object')
        self.assertEqual(schema['required'], ['path'])
        self.assertEqual(schema['properties']['files']['type'], 'string')

    async def test_a_native_pair(self):
        body = self.body(self.quirks('openai'))
        assistant, result = body['messages'][2], body['messages'][3]
        self.assertEqual(assistant['tool_calls'], [{'id': 'call_1', 'type': 'function',
                                                    'function': {'name': 'read_file',
                                                                 'arguments': '{"path":"a.txt"}'}}])
        self.assertNotIn('reasoning_content', assistant, 'рассуждения openai не принимает')
        self.assertEqual(result, {'role': 'tool', 'tool_call_id': 'call_1', 'content': 'text of a'},
                         'флага ошибки у результата OpenAI нет')

    async def test_lmstudio_dialect_fields(self):
        body = self.body(self.quirks('lmstudio'))
        self.assertEqual(body['max_tokens'], 192)
        self.assertNotIn('stream_options', body, 'usage — без заказа')
        self.assertEqual(body['tool_choice'], 'none', 'tool_choice_mode постоянен')

    async def test_reasoning_echo_when_the_dialect_wants_it(self):
        body = self.body(self.quirks('openai', requires_reasoning_echo=True))
        self.assertEqual(body['messages'][2]['reasoning_content'], 'r')

    async def test_one_shot_answer_does_not_ask_for_a_stream(self):
        body = self.body(self.quirks('openai'), {**self.REQUEST, 'stream': False})
        self.assertIs(body['stream'], False)
        self.assertNotIn('stream_options', body)

    async def test_the_same_request_gives_the_same_bytes(self):
        quirks = self.quirks('openai')
        self.assertEqual(self.family.serialize(self.REQUEST, quirks), self.family.serialize(dict(self.REQUEST), quirks))

    HALF = {'model': 'qwen-905', 'system': '', 'stream': True,
            'messages': [{'role': 'user', 'content': 'hi'}, {'role': 'assistant', 'content': 'one two '}]}

    async def test_continuation_prefix_flag_marks_the_half_answer(self):
        body = self.body(self.quirks('openai'), {**self.HALF, 'continuation': 'prefix_flag'})
        self.assertEqual(body['messages'][-1], {'role': 'assistant', 'content': 'one two ', 'prefix': True})
        self.assertNotIn('continue_final_message', body)

    async def test_continuation_final_message_flags_the_request(self):
        body = self.body(self.quirks('openai'), {**self.HALF, 'continuation': 'continue_final_message'})
        self.assertIs(body['continue_final_message'], True)
        self.assertIs(body['add_generation_prompt'], False)
        self.assertNotIn('prefix', body['messages'][-1])

    async def test_continuation_autoprefill_sends_the_half_answer_as_is(self):
        body = self.body(self.quirks('openai'), {**self.HALF, 'continuation': 'autoprefill'})
        self.assertEqual(body['messages'][-1], {'role': 'assistant', 'content': 'one two '})
        self.assertNotIn('continue_final_message', body)
