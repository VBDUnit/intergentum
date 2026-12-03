# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Приёмка провайдера через два запуска с одной временной папкой. В первом GUI сохраняет карточку и ключ.
Во втором агент выбирает эту карточку, получает текст и нативный вызов тула через настоящий HTTP на loopback."""
import json
import os
import socket
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.stand.gui import test_settings_window_stand as gui
from tests.stand.inference import test_gui_stand as inference_gui
from tests.stand.inference import test_bedrock_stand as bedrock
from tests.stand.inference._http_stub import HttpStub, Reply, sse_parts
from tests.stand.inference.test_openai_stand import fixture

# Семейство, диалект, ID модели, путь API, маршрут генерации, префикс фикстур и заголовок доступа.
CASES = (
    ('OPENAI_CHAT', 'openai', 'qwen-plus', '/compatible-mode/v1', '/chat/completions', '', 'authorization'),
    ('OPENAI_CHAT', 'deepseek', 'deepseek-chat', '/v1', '/chat/completions', '', 'authorization'),
    ('OPENAI_CHAT', 'xai', 'grok-test', '/v1', '/chat/completions', '', 'authorization'),
    ('OPENAI_CHAT', 'azure_openai', 'deployment', '/openai/v1', '/chat/completions', '', 'api-key'),
    ('ANTHROPIC', 'anthropic', 'claude-opus-5-5', '/v1', '/messages', 'anthropic_', 'x-api-key'),
    ('GEMINI', 'gemini', 'gemini-2.5-flash', '/v1beta', '/models/gemini-2.5-flash:streamGenerateContent?alt=sse',
     'gemini_', 'x-goog-api-key'),
    ('OPENAI_RESPONSES', 'openai_responses', 'gpt-5', '/v1', '/responses', 'responses_', 'authorization'),
    ('COHERE', 'cohere', 'command-a', '', '/v2/chat', 'cohere_', 'authorization'),
    ('BEDROCK', 'bedrock', 'model-api-key', '', '/model/model-api-key/converse-stream', None, 'authorization'),
    ('BEDROCK', 'bedrock', 'model-sigv4', '', '/model/model-sigv4/converse-stream', None, 'authorization'),
)


def responses(stub, family, model, base_path, route, prefix):
    listing = {'data': [{'id': model}]}
    catalog = '/models'
    if family == 'COHERE':
        listing = {'models': [{'name': model, 'endpoints': ['chat']}]}
        catalog = '/v1/models'
    elif family == 'GEMINI':
        listing = {'models': [{'name': 'models/' + model, 'supportedGenerationMethods': ['generateContent']}]}
    elif family == 'BEDROCK':
        listing = {'modelSummaries': [{'modelId': model, 'outputModalities': ['TEXT']}]}
        catalog = '/foundation-models'
    stub.on(base_path + catalog, Reply(200, [json.dumps(listing)], content_type='application/json'))
    if family == 'BEDROCK':
        stub.on(route, Reply(200, [bedrock.STREAM], content_type='application/vnd.amazon.eventstream'))
    else:
        calls = prefix + 'tools.sse' if prefix else 'tool_calls.sse'
        stub.on(route, Reply(200, sse_parts(fixture(prefix + 'content.sse'))), Reply(200, sse_parts(fixture(calls))))
    return base_path + catalog


class ProviderConnectionsTest(unittest.TestCase):
    def test_connections_after_gui_setup_and_restart(self):
        for case in CASES:
            with self.subTest(dialect=case[1], model=case[2]), tempfile.TemporaryDirectory() as folder:
                stub = HttpStub()
                try:
                    self.check_connection(Path(folder), stub, *case)
                finally:
                    stub.close()

    def check_connection(self, folder, stub, family, dialect, model, prefix, route, fixtures, header):
        url = stub.base_url.removesuffix('/v1') + prefix
        # Сценарий из отчёта оператора использует встроенную карточку с новым адресом и размещением.
        section = 'lmstudio' if dialect == 'deepseek' else 'acceptance'
        signed = model == 'model-sigv4'
        token = 'EXAMPLE:signing-example' if signed else 'stand-key-example'
        dns_name = 'bedrock-runtime.us-east-1.example'
        if signed:
            url = url.replace('127.0.0.1', dns_name)
        catalog = responses(stub, family, model, prefix, prefix + route, fixtures)
        getaddrinfo = socket.getaddrinfo

        def local_dns(host, *args, **kwargs):
            return getaddrinfo('127.0.0.1' if host == dns_name else host, *args, **kwargs)

        class SameSettings:
            def tmp_dir(self, prefix='tests-'):
                if prefix in ('settings-', 'inference-settings-'):
                    return str(folder)
                return super().tmp_dir(prefix)

            def make_snapshot_kernel(self, **kwargs):
                return super().make_snapshot_kernel(**kwargs, protected_settings_key_path=str(folder / 'key.bin'))

        class Setup(SameSettings, gui.ProviderSetupTest):
            async def runTest(self):
                result = await self.result_of('read_settings', target='inference')
                catalog = self.entry(result['value'], 'providers')
                if dialect == 'deepseek' and section not in catalog['value']:
                    initial = {'family': 'OPENAI_CHAT', 'dialect': 'lmstudio', 'placement': 'local',
                               'base_url': 'http://localhost:1234/v1'}
                    old = {'path': ['providers'], 'before': catalog['value'],
                           'value': {**catalog['value'], section: initial}, 'sources': {section: None}}
                    saved = await self.result_of('write_settings', target='inference', entity_changes=[old])
                    self.assertEqual(saved['status'], 'done')
                    catalog = self.entry(saved['value']['settings'], 'providers')
                before = catalog['value']
                provider = {'family': family, 'dialect': dialect, 'placement': 'cloud', 'base_url': url,
                            'default_model': model, 'models': ['*'], 'enabled': True}
                change = {'path': ['providers'], 'before': before, 'value': {**before, section: provider},
                          'bindings': catalog['bindings'], 'sources': {} if section in before else {section: None}}
                saved = await self.result_of('write_settings', target='inference', entity_changes=[change])
                self.assertEqual(saved['status'], 'done', saved.get('reason'))
                version = self.entry(saved['value']['settings'], 'providers')['bindings'][section + '.token']
                chosen = await self.result_of('write_settings', target='inference',
                                              changes=[['default_provider', section]])
                self.assertEqual(chosen['status'], 'done')
                self.assertEqual((await self.done('default_provider_status'))['state'],
                                 'restart' if dialect == 'deepseek' else 'key')
                key = await self.result_of('write_secret_setting', target='inference', field=f'providers.{section}.token',
                                           value=token, binding=version)
                self.assertEqual(key['status'], 'done', key.get('reason'))
                self.assertNotIn(token, repr(key))
                self.assertNotIn(token, repr(self.current('inference')))

        class AfterRestart(SameSettings, inference_gui.GuiStandCase):
            async def runTest(self):
                for expected in ('content', 'tool_calls'):
                    agent = self.agent()
                    await self.quiet()
                    context = inference_gui.RU if expected == 'content' else inference_gui.EN
                    field = (await self.get(agent, context))['model.provider']
                    self.assertIn(section, [item['value'] for item in field['options']])
                    # Первое сообщение идёт по сохранённому умолчанию. Отдельно проверяем явный выбор агента.
                    if expected == 'tool_calls':
                        selected = await self.set(agent, {'model.provider': section}, context=context)
                        self.assertIsNone(selected['model.provider'])
                    self.add(agent, 'Please read the file.')
                    await self.settle(agent)
                    self.assertTrue(any(self.field_of(c) == expected and c.text for c in self.answers(agent)[0].chunks))
                seen = set()
                for method, path, headers, body in stub.requests:
                    self.assertEqual(path, catalog if method == 'GET' else prefix + route)
                    received = {key.lower(): value for key, value in headers.items()}[header]
                    if signed:
                        self.assertTrue(received.startswith('AWS4-HMAC-SHA256 Credential=EXAMPLE/'))
                    else:
                        self.assertEqual(received, ('Bearer ' if header == 'authorization' else '') + token)
                    if method == 'POST' and family.startswith('OPENAI'):
                        self.assertEqual(json.loads(body)['model'], model)
                    seen.add(method)
                self.assertEqual(seen, {'GET', 'POST'})

        # Два ядра последовательно. Только папка настроек и локальный поставщик переживают перезапуск.
        with patch.dict(os.environ, {'NO_PROXY': '*', 'no_proxy': '*'}), patch.object(socket, 'getaddrinfo', local_dns):
            for stage in (Setup, AfterRestart):
                result = stage('runTest').run()
                self.assertTrue(result.wasSuccessful(), '\n'.join(detail for _, detail in result.errors + result.failures))
