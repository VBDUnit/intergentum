# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Строки диалектов OpenAI-совместимых поставщиков (ТЗ семейств инференса, этап Э7; арх инференса §4.2 — данные, не
код): DeepSeek (эхо `reasoning_content` во всех ходах с тулами), vLLM (`skip_special_tokens: false`), Groq (белый
список полей, `0 → 1e-8`, usage в `x_groq`), Mistral (id вызова — 9 символов `[a-zA-Z0-9]`), Azure OpenAI (ключ
заголовком `api-key`), xAI, Together, Fireworks, Cerebras, Perplexity, Ollama `/v1`, Gemini (OpenAI-слой).

Квирки, которых в таблице не было, — новые поля диалекта, не ветки `if` по имени поставщика."""
import importlib
import json

from tests.stand.inference.test_openai_chat_stand import OpenAIChatCase

ROWS = ('deepseek', 'vllm', 'groq', 'mistral', 'azure_openai', 'xai', 'together', 'fireworks', 'cerebras',
        'perplexity', 'ollama_openai', 'gemini_openai')
REQUEST = {'model': 'm', 'system': 's', 'stream': True,
           'messages': [{'role': 'user', 'content': 'hi'},
                        {'role': 'assistant', 'content': '', 'reasoning': 'r',
                         'tool_calls': [{'id': 'c1', 'name': 't', 'arguments': {}}]},
                        {'role': 'tool', 'tool_call_id': 'c1', 'content': 'ok'}],
           'sampling': {'temperature': 0}}


class DialectRowsTest(OpenAIChatCase):
    def body(self, name, request=REQUEST):
        return json.loads(self.family.serialize(request, self.quirks(name)))

    async def test_every_row_loads_and_serializes(self):
        for name in ROWS:
            with self.subTest(dialect=name):
                self.assertEqual(self.body(name)['model'], 'm')

    async def test_deepseek_echoes_reasoning(self):
        self.assertEqual(self.body('deepseek')['messages'][2]['reasoning_content'], 'r')

    async def test_vllm_keeps_special_tokens(self):
        self.assertIs(self.body('vllm')['skip_special_tokens'], False)

    async def test_groq_zero_temperature_and_usage_in_x_groq(self):
        self.assertEqual(self.body('groq')['temperature'], 1e-08)
        self.assertEqual(self.body('openai')['temperature'], 0, 'у прочих ноль — ноль')
        parser = self.family.StreamParser(self.family.wire_options(self.quirks('groq')))
        chunk = {'choices': [{'index': 0, 'delta': {'content': 'x'}, 'finish_reason': 'stop'}],
                 'x_groq': {'usage': {'prompt_tokens': 19, 'completion_tokens': 5}}}
        parser.feed('data: ' + json.dumps(chunk))
        parser.feed('')
        parser.feed('data: [DONE]')
        parser.feed('')
        self.assertEqual(parser.close()[-1]['usage'], {'input': 19, 'output': 5})

    async def test_mistral_call_ids_are_nine_alphanumerics(self):
        pairs = importlib.import_module('modules.inference.build.pairs')
        new_id = pairs.reformat_id('call_0905_1992_long', self.quirks('mistral'))
        self.assertEqual(len(new_id), 9)
        self.assertTrue(new_id.isalnum())

    async def test_azure_sends_the_key_as_api_key(self):
        adapter = self.family.OpenAIChatFamily()
        wire = adapter.wire_options(self.quirks('azure_openai'))
        headers = adapter.request_headers(True, 'k', wire, url='u', body='{}', now=0.0)
        self.assertEqual(headers.get('api-key'), 'k')
        self.assertNotIn('Authorization', headers)
        self.assertEqual(adapter.catalog_headers('k', wire).get('api-key'), 'k')
        plain = adapter.request_headers(True, 'k', adapter.wire_options(self.quirks('openai')), url='u', body='{}',
                                        now=0.0)
        self.assertEqual(plain.get('Authorization'), 'Bearer k')
