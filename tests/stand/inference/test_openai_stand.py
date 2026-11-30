# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`OPENAI_CHAT` сквозь настоящий сокет (ТЗ 2.2 §2.6, §7.2; арх инференса §8.1–§8.2): тройка актов генерации и опрос
моделей поверх транспорта `acts/transport.py`, поставщик — заглушка HTTP на 127.0.0.1. Поток SSE → ответ в ленте и
паспорт `usage`; токен — заголовком только если задан; нативные вызовы; ошибка шаблона — без ретрая; 429 — ретрай;
сервер не запущен — «инференс не настроен» без подмены; пустая модель LM Studio — загруженная; обрыв потока —
сетевой сбой и ретрай; прерывание снаружи будит читающий поток сразу."""
import json
import importlib
import os
import socket

from kernel.entities.meta import AREA_GLOBAL
from kernel.notifications import SEVERITY_ERROR
from tests._support import world
from tests._support.settings import current_settings_path
from tests.stand.inference._http_stub import HttpStub, Reply, sse_parts
from tests.stand.inference._support import BEGIN_ACT, InferenceStandCase, MODULE, TESTER, as_module, toml_value

FIXTURES = os.path.join(os.path.dirname(__file__), 'fixtures')
FAST = {('generation', 'retry_backoff_sec'): 0.01, ('generation', 'retry_max'): 1}


def fixture(name):
    with open(os.path.join(FIXTURES, name), encoding='utf-8', newline='') as stream:
        return stream.read()


def free_port():
    """Порт, на котором никто не слушает (сервер «не запущен»)."""
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        return probe.getsockname()[1]


def lab_section(base_url, *, dialect='lmstudio', model='qwen-905', token='', streaming=True, extra=None,
                family='OPENAI_CHAT', placement='local'):
    return '\n'.join(['', '[providers.lab]', f'family = {toml_value(family)}', f'dialect = {toml_value(dialect)}',
                      f'placement = {toml_value(placement)}', f'base_url = {toml_value(base_url)}',
                      f'token = {toml_value(token)}',
                      'models = ["*"]', f'default_model = {toml_value(model)}', f'streaming = {toml_value(streaming)}',
                      f'extra = {toml_value(extra or {})}'])


class OpenAIStandCase(InferenceStandCase):
    OVERRIDES = FAST
    LAB = {}
    #: Строки настроек после секции провайдера `lab` (записи оператора `[models.*]`).
    MORE = ''

    async def asyncSetUp(self):
        self.stub = HttpStub()
        self.addCleanup(self.stub.close)
        # LM Studio даёт сведения о моделях — его спрашивают и при заданной модели (ТЗ 2.2д §2)
        self.stub.on('/api/v1/models', self.catalogue_reply())
        self.SETTINGS_TAIL = lab_section(self.base_url(), **self.LAB) + self.MORE
        self.CURRENT = self.current_text()
        await super().asyncSetUp()

    def catalogue_reply(self):
        return Reply(200, [fixture('models_v1.json')], content_type='application/json')

    def current_text(self):
        """Текущий файл настроек модуля до загрузки (что вписал человек) — по умолчанию нет."""
        return ''

    def base_url(self):
        return self.stub.base_url

    def lab_agent(self):
        return self.agent(adjust={'provider': 'lab'})

    def posted(self, index=-1):
        posts = [r for r in self.stub.requests if r[0] == 'POST']
        method, path, headers, body = posts[index]
        return path, headers, json.loads(body)


class StreamTest(OpenAIStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.stub.on('/v1/chat/completions', Reply(200, sse_parts(fixture('content.sse'))))

    async def test_a_stream_becomes_the_answer_with_its_usage(self):
        agent = self.lab_agent()
        self.add(agent, 'hi')
        await self.settle(agent)
        answer = self.answers(agent)[0]
        self.assertEqual(self.text_of(answer), 'Hello, мир')
        usage = self.meta_of(answer)['inference.usage']
        self.assertEqual(usage['input'], {'value': 19, 'accuracy': 'exact'})
        path, headers, body = self.posted()
        self.assertEqual(path, '/v1/chat/completions')
        self.assertNotIn('Authorization', headers, 'токена нет — заголовка нет (LM Studio)')
        self.assertEqual((body['model'], body['stream']), ('qwen-905', True))
        self.assertEqual(body['messages'][-1]['role'], 'user')
        self.assertTrue(body['messages'][-1]['content'].endswith('hi'),
                        'регулировка провайдера — реплика на своём месте (диалект склеивает подряд идущие)')
        self.assert_no_warnings(self.kernel)


class TokenTest(OpenAIStandCase):
    LAB = {'dialect': 'openai'}

    def current_text(self):
        # Токен вписывает человек в свой текущий файл (в умолчаниях поставки секрет ядро не использует); набор
        # сущностей текущий файл задаёт целиком — строка провайдера туда же, с токеном.
        return lab_section(self.base_url(), dialect='openai', token='sk-1992',
                           extra={'headers': {'X-Gateway-Route': 'lab'}}).lstrip()

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.stub.on('/v1/chat/completions', Reply(200, sse_parts(fixture('content.sse'))))

    async def test_the_token_is_a_bearer_header(self):
        agent = self.lab_agent()
        self.add(agent, 'hi')
        await self.settle(agent)
        _path, headers, body = self.posted()
        self.assertEqual(headers.get('Authorization'), 'Bearer sk-1992')
        self.assertEqual(headers.get('X-Gateway-Route'), 'lab')
        catalogue = [item for item in self.stub.requests if item[:2] == ('GET', '/v1/models')]
        self.assertTrue(catalogue)
        self.assertEqual(catalogue[-1][2].get('X-Gateway-Route'), 'lab')
        self.assertEqual(body['stream_options'], {'include_usage': True})

    async def test_the_token_lives_in_the_protected_store_not_in_the_file(self):
        """Токен провайдера — секретное поле (`#@ template.token = { type = "secret" }` над `[providers]` стоковых
        настроек): ядро забрало его из файла в защищённые настройки модуля (ТЗ ядра `TZ_kernel_protected_settings`
        §2.8), в файле и в копии настроек — пусто, а запрос всё равно несёт его заголовком."""
        import os
        path = os.path.join(self.kernel.modules.kernel_get_module_info_atomic(MODULE).path, 'settings.toml')
        self.assertNotIn('sk-1992', world.read_text(path))
        self.assertNotIn('sk-1992', world.read_text(current_settings_path(self.settings_dir, MODULE)),
                         'вписанный в текущий файл токен ядро забрало')
        with as_module(MODULE):
            values = self.kernel.modules.kernel_get_module_settings_atomic(MODULE)
        self.assertEqual(values['providers']['lab']['token'], '')
        agent = self.lab_agent()
        self.add(agent, 'hi')
        await self.settle(agent)
        self.assertEqual(self.posted()[1].get('Authorization'), 'Bearer sk-1992')


class HeaderCollisionTest(OpenAIStandCase):
    LAB = {'dialect': 'openai', 'extra': {'headers': {'aUtHoRiZaTiOn': 'private-example'}}}

    async def test_reserved_header_stops_before_transmission(self):
        agent = self.lab_agent()
        self.add(agent, 'hello')
        code = 'inference.provider_configuration_error'
        self.assertTrue(await self.wait_for(lambda: self.notifications(self.kernel, code)))
        notice, = self.notifications(self.kernel, code)
        self.assertIn('aUtHoRiZaTiOn', notice.payload)
        self.assertNotIn('private-example', notice.payload)
        self.assertFalse(self.stub.requests)


class CredentialLifecycleTest(OpenAIStandCase):
    LAB = {'dialect': 'openai', 'placement': 'cloud'}
    SLOT = ('providers', 'lab', 'token')

    def current_text(self):
        return lab_section(self.base_url(), **self.LAB).lstrip() + '\nmax_parallel = 1\n'

    async def test_first_key_replacement_and_clear_apply_to_live_provider(self):
        providers = importlib.import_module('modules.inference.state').PROVIDERS
        self.assertFalse(providers.get('lab').usable)
        self.stub.on('/v1/chat/completions', Reply(200, sse_parts(fixture('content.sse'))))
        for value in ('first-example', 'next-example'):
            await self.kernel.modules.kernel_set_settings_secret_async(MODULE, self.SLOT, value)
            agent = self.lab_agent()
            self.add(agent, 'hello')
            await self.settle(agent)
            self.assertEqual(self.posted()[1]['Authorization'], 'Bearer ' + value)
        await self.kernel.modules.kernel_set_settings_secret_async(MODULE, self.SLOT, '')
        self.assertFalse(providers.get('lab').usable)

    async def test_queued_request_cannot_use_recreated_provider_key(self):
        manager = self.kernel.modules
        replacement = HttpStub()
        self.addCleanup(replacement.close)
        self.stub.on('/v1/chat/completions', Reply(200, sse_parts(fixture('content.sse')), pause=0.25))
        await manager.kernel_set_settings_secret_async(MODULE, self.SLOT, 'first-example')
        first, queued = self.lab_agent(), self.lab_agent()
        self.add(first, 'first')
        self.assertTrue(await self.wait_for(lambda: any(r[0] == 'POST' for r in self.stub.requests)))
        self.add(queued, 'queued')
        meta = self.acts.kernel_find_activity_atomic(queued).meta
        self.assertTrue(await self.wait_for(lambda: meta.find_visible('inference.phase')[1] == 'queued'))
        settings = await manager.kernel_read_settings_async(MODULE)
        before = settings.get('providers')
        rows = {**before, 'lab': {**before['lab'], 'base_url': replacement.base_url}}
        settings.set_entities('providers', before, rows, {'lab': None})
        await manager.kernel_write_settings_async(settings)
        await manager.kernel_set_settings_secret_async(MODULE, self.SLOT, 'second-example')
        await self.settle(first)
        self.assertTrue(await self.wait_for(lambda: self.notifications(self.kernel, 'inference.retry_exhausted')
                                            or self.notifications(self.kernel, 'inference.provider_unavailable')))
        self.assertEqual([r[2].get('Authorization') for r in self.stub.requests if r[0] == 'POST'],
                         ['Bearer first-example'])
        self.assertFalse(replacement.requests)


class NativeCallsTest(OpenAIStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.stub.on('/v1/chat/completions', Reply(200, sse_parts(fixture('tool_calls.sse'))))

    async def test_native_calls_become_reference_chunks(self):
        agent = self.lab_agent()
        self.add(agent, 'hi')
        await self.settle(agent)
        chunks = self.answers(agent)[0].chunks
        self.assertEqual([self.field_of(c) for c in chunks], ['tool_calls', 'tool_calls'])
        self.assertEqual([self.chunk_meta(c, 'inference.call_id') for c in chunks], ['call_a1992', 'call_b0905'])
        with as_module(TESTER):
            expected = self.kernel.kernel_generate_tool_call_text_atomic('read_file', (('path', 'a.txt'),))
        self.assertEqual(chunks[0].text, expected, 'байт-в-байт с печатью ядра')


class LiveFactsTest(OpenAIStandCase):
    """Живой опрос (ТЗ 2.2д §2): у LM Studio окно и зрение выбранной модели — от поставщика, даже при заданной модели;
    отказ запроса — список переспрашивается."""

    def window(self, agent):
        with as_module(TESTER):
            return self.kernel.modules.kernel_call_module_function_non_atomic(MODULE, 'inference_get_context_window',
                                                                              agent)

    def catalog_requests(self):
        return [r for r in self.stub.requests if r[0] == 'GET' and r[1] == '/api/v1/models']

    async def test_the_window_is_the_loaded_one(self):
        self.stub.on('/v1/chat/completions', Reply(200, sse_parts(fixture('content.sse'))))
        agent = self.lab_agent()
        self.add(agent, 'hi')
        await self.settle(agent)
        self.assertEqual(self.window(agent), 19920, 'окно загруженного экземпляра LM Studio, не умолчание 8192')
        self.assertEqual(len(self.catalog_requests()), 1, 'опрос — раз за срок списка')
        self.assert_no_warnings(self.kernel)

    async def test_a_refusal_asks_the_list_again(self):
        self.stub.on('/v1/chat/completions', Reply(400, ['{"error":"context length exceeded"}'],
                                                   content_type='application/json'),
                     Reply(200, sse_parts(fixture('content.sse'))))
        agent = self.lab_agent()
        self.add(agent, 'hi')
        ok = await self.wait_for(lambda: self.notifications(self.kernel, 'inference.request_rejected'), 5.0)
        self.assertTrue(ok)
        await self.quiet()
        self.add(agent, 'again')
        await self.settle(agent)
        self.assertEqual(len(self.catalog_requests()), 2, 'отказ — сведения устарели, список переспрошен до срока')

    def child_window(self, parent, adjustments):
        with as_module(TESTER):
            return self.kernel.modules.kernel_call_module_function_non_atomic(
                MODULE, 'inference_get_child_context_window', parent, adjustments)

    async def test_the_list_is_asked_at_start_before_any_generation(self):
        """Трасса porridge: первый агент после запуска получал умолчание 8192 — список спрашивался только генерацией,
        а роль подбирает детализацию при рождении, до неё. Опрос — при загрузке всех модулей (решение владельца 03.11)."""
        self.assertTrue(await self.wait_for(lambda: self.catalog_requests(), 5.0), 'список не спрошен при старте')
        await self.quiet()
        self.assertEqual([r for r in self.stub.requests if r[0] == 'POST'], [], 'генерации не было')
        self.assertEqual(self.child_window(self.root, {'provider': 'lab'}), 19920)

class UnknownWindowTest(OpenAIStandCase):
    """Окно неизвестно (поставщик о модели не сказал, записи оператора нет) — `None`, а не умолчание 8192: роль
    ставится полной детализацией, а не урезается под выдуманное окно (решение владельца 03.11)."""
    LAB = {'model': 'not-listed-1992'}

    async def test_the_window_of_an_unlisted_model_is_unknown(self):
        self.stub.on('/v1/chat/completions', Reply(200, sse_parts(fixture('content.sse'))))
        agent = self.lab_agent()
        self.assertTrue(await self.wait_for(
            lambda: [r for r in self.stub.requests if r[0] == 'GET' and r[1] == '/api/v1/models'], 5.0))
        await self.settle(agent)
        with as_module(TESTER):
            window = self.kernel.modules.kernel_call_module_function_non_atomic(
                MODULE, 'inference_get_context_window', agent)
            child = self.kernel.modules.kernel_call_module_function_non_atomic(
                MODULE, 'inference_get_child_context_window', agent, {'provider': 'lab'})
        self.assertIsNone(window)
        self.assertIsNone(child)


class OverrideTest(OpenAIStandCase):
    MORE = '\n[models."qwen-905"]\ncontext_window = 9205\n'

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.stub.on('/v1/chat/completions', Reply(200, sse_parts(fixture('content.sse'))))

    async def test_the_operator_is_above_the_provider(self):
        agent = self.lab_agent()
        self.add(agent, 'hi')
        await self.settle(agent)
        with as_module(TESTER):
            window = self.kernel.modules.kernel_call_module_function_non_atomic(
                MODULE, 'inference_get_context_window', agent)
        self.assertEqual(window, 9205)
        self.assertFalse(self.notifications(self.kernel, 'inference.model_override_unmatched'))


class UnmatchedOverrideTest(OpenAIStandCase):
    MORE = '\n[models."Qwen-905-Q4"]\ncontext_window = 9205\n'

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.stub.on('/v1/chat/completions', Reply(200, sse_parts(fixture('content.sse'))))

    async def test_a_record_under_a_foreign_name_is_reported_once(self):
        agent = self.lab_agent()
        for text in ('hi', 'again'):
            self.add(agent, text)
            await self.settle(agent, answers=1 if text == 'hi' else 2)
        found = [n.payload for n in self.notifications(self.kernel, 'inference.model_override_unmatched')]
        self.assertEqual(len(found), 1, found)
        self.assertIn('Qwen-905-Q4', found[0])
        self.assertIn('qwen-905', found[0], 'в оповещении — имена, которые отдал поставщик')


class TemplateErrorTest(OpenAIStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.stub.on('/v1/chat/completions',
                     Reply(500, ['{"error":"Error rendering prompt with jinja template: roles must alternate"}'],
                           content_type='application/json'))

    async def test_a_template_error_is_not_retried(self):
        agent = self.lab_agent()
        self.add(agent, 'hi')
        ok = await self.wait_for(lambda: self.notifications(self.kernel, 'inference.template_error'), 5.0)
        self.assertTrue(ok)
        await self.quiet()
        self.assertEqual(len([r for r in self.stub.requests if r[0] == 'POST']), 1)
        self.assertEqual(self.answers(agent), [], 'ошибка до первой порции — следов нет')


class ThrottledTest(OpenAIStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.stub.on('/v1/chat/completions', Reply(429, ['{"error":"rate limited"}'], content_type='application/json'),
                     Reply(200, sse_parts(fixture('content.sse'))))

    async def test_429_is_retried(self):
        agent = self.lab_agent()
        self.add(agent, 'hi')
        await self.settle(agent)
        self.assertEqual(self.text_of(self.answers(agent)[0]), 'Hello, мир')
        self.assertEqual(len([r for r in self.stub.requests if r[0] == 'POST']), 2)


class UnreachableTest(OpenAIStandCase):
    def base_url(self):
        return f'http://127.0.0.1:{free_port()}/v1'

    async def test_a_server_that_is_not_running_is_reported_once_without_substitution(self):
        agent = self.lab_agent()
        self.add(agent, 'hi')
        ok = await self.wait_for(lambda: self.notifications(self.kernel, 'inference.provider_unreachable'), 10.0)
        self.assertTrue(ok)
        await self.quiet()
        reports = self.notifications(self.kernel, 'inference.provider_unreachable')
        self.assertEqual([n.severity for n in reports], [SEVERITY_ERROR], 'один раз на серию')
        self.assertIn('инференс не настроен', str(reports[0].payload))
        self.assertEqual(self.requests[-1][0], 'OPENAI_CHAT', 'подмены другим провайдером нет')
        self.assertEqual(self.answers(agent), [])


class CutStreamTest(OpenAIStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.stub.on('/v1/chat/completions', Reply(200, sse_parts(fixture('cut.sse')), cut=True),
                     Reply(200, sse_parts(fixture('content.sse'))))

    async def test_a_cut_stream_is_a_network_break_and_is_retried(self):
        agent = self.lab_agent()
        self.add(agent, 'hi')
        await self.settle(agent)
        self.assertEqual([self.text_of(m) for m in self.answers(agent)], ['Hello, мир'], 'полуответ сброшен (drop)')


class DefaultModelTest(OpenAIStandCase):
    LAB = {'model': ''}

    def catalogue_reply(self):
        return Reply(404)

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.stub.on('/api/v0/models', Reply(200, [fixture('models_v0.json')], content_type='application/json'))
        self.stub.on('/v1/models', Reply(200, [fixture('models.json')], content_type='application/json'))
        self.stub.on('/v1/chat/completions', Reply(200, sse_parts(fixture('content.sse'))))

    async def test_an_empty_model_is_the_loaded_one(self):
        agent = self.lab_agent()
        self.add(agent, 'hi')
        await self.settle(agent)
        _path, _headers, body = self.posted()
        self.assertEqual(body['model'], 'qwen-905', 'пусто — та, что загружена в LM Studio')


class AbortTest(OpenAIStandCase):
    OVERRIDES = {**FAST, ('generation', 'chunk_tokens'): 1}

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.stub.on('/v1/chat/completions', Reply(200, sse_parts(fixture('content.sse')), pause=2.0))

    async def test_abort_wakes_the_reading_thread_at_once(self):
        agent = self.lab_agent()
        self.add(agent, 'hi')
        ok = await self.wait_for(lambda: self.answers(agent) and self.answers(agent)[0].chunks, 9.0)
        self.assertTrue(ok, 'первая порция пришла')
        started = world.monotonic()
        with as_module(TESTER):
            done = await self.kernel.modules.kernel_call_module_function_async(MODULE, 'inference_abort_generation',
                                                                              agent)
        self.assertIs(done, True)
        self.assertLess(world.monotonic() - started, 1.5, 'прерывание не ждёт паузы поставщика')
        self.assertIs(self.meta_of(self.answers(agent)[0]).get('inference.interrupted'), True)

    async def test_user_stop_overrides_watchdog_without_a_second_http_request(self):
        agent = self.lab_agent()
        self.add(agent, 'hi')
        self.assertTrue(await self.wait_for(lambda: self.answers(agent) and self.answers(agent)[0].chunks, 9.0))
        state = importlib.import_module('modules.inference.state')
        watchdog = importlib.import_module('modules.inference.pipeline.watchdog')
        found, record = state.STREAMS.try_get(agent)
        self.assertTrue(found)
        with as_module(MODULE):
            watchdog._cut(state.CTX, agent, record)
        with as_module(TESTER):
            self.assertTrue(await self.kernel.modules.kernel_call_module_function_async(
                MODULE, 'inference_abort_generation', agent))
        await self.quiet()
        self.assertEqual(len([r for r in self.stub.requests if r[0] == 'POST']), 1)
        self.assertIsNone(state.CTX.kernel_find_activity_atomic(agent).meta.find_visible('inference.phase')[1])


class OneShotTest(OpenAIStandCase):
    LAB = {'streaming': False}

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.stub.on('/v1/chat/completions', Reply(200, [fixture('whole.json')], content_type='application/json'))

    async def test_a_whole_answer_is_one_portion(self):
        agent = self.lab_agent()
        self.add(agent, 'hi')
        await self.settle(agent)
        chunks = self.answers(agent)[0].chunks
        self.assertEqual([self.field_of(c) for c in chunks], ['thinking', 'content', 'tool_calls'])
        _path, _headers, body = self.posted()
        self.assertIs(body['stream'], False)


class ProxyTest(OpenAIStandCase):
    """Вердикт 6 (б) к отчёту второй половины 2.2: транспорт ходит через прокси — `extra.proxy` провайдера либо
    окружение (`HTTP_PROXY` / `HTTPS_PROXY`, `NO_PROXY`). HTTP — полным адресом в строке запроса, HTTPS — туннелем."""
    TARGET = 'http://lmstudio.invalid:1234/v1'

    async def asyncSetUp(self):
        self.stub = HttpStub()
        self.addCleanup(self.stub.close)
        # LM Studio даёт сведения о моделях — его спрашивают и при заданной модели (ТЗ 2.2д §2)
        self.stub.on('/api/v1/models', Reply(200, [fixture('models_v1.json')], content_type='application/json'))
        self.SETTINGS_TAIL = lab_section(self.TARGET, extra={'proxy': self.stub.base_url[:-len('/v1')]})
        await InferenceStandCase.asyncSetUp(self)
        self.stub.on(self.TARGET + '/chat/completions', Reply(200, sse_parts(fixture('content.sse'))))

    async def test_http_goes_through_the_proxy_with_the_full_address(self):
        agent = self.lab_agent()
        self.add(agent, 'hi')
        await self.settle(agent)
        self.assertEqual(self.text_of(self.answers(agent)[0]), 'Hello, мир')
        method, path, headers, _body = self.stub.requests[-1]
        self.assertEqual((method, path), ('POST', self.TARGET + '/chat/completions'), [r[:2] for r in self.stub.requests])
        self.assertEqual(headers.get('Host'), 'lmstudio.invalid:1234')


class ProxyTunnelTest(ProxyTest):
    TARGET = 'https://cloud.invalid/v1'

    async def asyncSetUp(self):
        await super().asyncSetUp()

    async def test_http_goes_through_the_proxy_with_the_full_address(self):
        agent = self.lab_agent()
        self.add(agent, 'hi')
        ok = await self.wait_for(lambda: any(r[0] == 'CONNECT' for r in self.stub.requests), 5.0)
        self.assertTrue(ok, 'HTTPS — туннелем CONNECT через прокси')
        connect = next(r for r in self.stub.requests if r[0] == 'CONNECT')
        self.assertEqual(connect[1], 'cloud.invalid:443')
        await self.quiet()


class ProxyChoiceTest(OpenAIStandCase):
    async def test_the_proxy_comes_from_the_provider_then_the_environment_and_no_proxy_skips_it(self):
        import importlib
        from unittest import mock
        transport = importlib.import_module('modules.inference.acts.transport')
        environment = {'HTTPS_PROXY': 'http://corp:3128', 'HTTP_PROXY': 'http://plain:8080', 'NO_PROXY': 'localhost,.lan'}
        with mock.patch.dict(os.environ, environment, clear=True):
            self.assertEqual(transport.proxy_for('https://api.openai.com/v1', None), 'http://corp:3128')
            self.assertEqual(transport.proxy_for('http://box:1234/v1', None), 'http://plain:8080')
            self.assertIsNone(transport.proxy_for('http://localhost:1234/v1', None))
            self.assertIsNone(transport.proxy_for('http://lm.lan:1234/v1', None))
            self.assertEqual(transport.proxy_for('http://localhost:1234/v1', 'http://mine:9050'), 'http://mine:9050',
                             'прокси провайдера — сильнее окружения')
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(transport.proxy_for('https://api.openai.com/v1', None))


class ErrorBodyHeadTest(OpenAIStandCase):
    """Сколько тела ответа с кодом ошибки читать — настройка `[transport].error_body_bytes`, не число в теле акта."""
    OVERRIDES = {**FAST, ('transport', 'error_body_bytes'): 40}

    async def asyncSetUp(self):
        await super().asyncSetUp()
        late_sign = '{"error":"' + 'x' * 60 + ' Error rendering prompt with jinja template"}'
        self.stub.on('/v1/chat/completions', Reply(500, [late_sign], content_type='application/json'))

    async def test_the_sign_past_the_head_is_not_seen(self):
        agent = self.lab_agent()
        self.add(agent, 'hi')
        await self.quiet()
        self.assertEqual(list(self.notifications(self.kernel, 'inference.template_error')), [],
                         'признак шаблона дальше прочитанного начала — не виден')
        self.assertEqual(len([r for r in self.stub.requests if r[0] == 'POST']), 2, 'обычный сбой 5xx — повтор')


class MaxBodyTest(OpenAIStandCase):
    """Потолок тела в память — настройка `[transport].max_body_mb`; больше — отказ опроса, не падение генерации."""
    LAB = {'model': ''}
    OVERRIDES = {**FAST, ('transport', 'max_body_mb'): 0.0001}            # ≈ 105 байт: оба списка моделей больше

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.stub.on('/api/v0/models', Reply(200, [fixture('models_v0.json')], content_type='application/json'))
        self.stub.on('/v1/models', Reply(200, [fixture('models.json')], content_type='application/json'))
        self.stub.on('/v1/chat/completions', Reply(200, sse_parts(fixture('content.sse'))))

    async def test_an_oversized_list_is_a_failed_discovery(self):
        agent = self.lab_agent()
        self.add(agent, 'hi')
        ok = await self.wait_for(lambda: self.notifications(self.kernel, 'inference.models_discovery_failed'), 5.0)
        self.assertTrue(ok, 'список больше потолка — опрос не удался')
        await self.quiet()
        self.assertEqual(list(self.notifications(self.kernel, 'modules.task_failed')), [], 'генерация не падает')


class PoolTest(OpenAIStandCase):
    """ТЗ модуля net §7 п.2: дочитанный ответ возвращает соединение в пул модуля — следующий запрос к тому же
    провайдеру идёт по нему; выгрузка модуля пул закрывает."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.stub.on('/v1/models', Reply(200, [fixture('models.json')], content_type='application/json'))

    async def test_a_finished_answer_returns_its_connection_to_the_pool(self):
        options = {'connect_timeout': 5, 'read_timeout': 5,
                   'transport': {'step_margin': 9, 'max_body': 1 << 20, 'error_body': 1024}}
        await self.wait_for(lambda: any(r[1] == '/api/v1/models' for r in self.stub.requests), 5.0)
        await self.quiet()                              # предзагрузка списков при старте — своё соединение, до счёта
        with as_module(MODULE):
            act = self.kernel.acts.kernel_get_act_atomic('inference.models.list')
            before = self.stub.connections
            for _ in range(3):
                listed = (await act.run_async('OPENAI_CHAT', 'generic', self.stub.base_url, options, '')).value
                self.assertEqual(listed[0]['name'], 'qwen-905')
        self.assertLessEqual(self.stub.connections - before, 1, 'три опроса — не больше одного нового соединения')
        with as_module(MODULE):
            closed = (await self.kernel.acts.kernel_get_act_atomic('inference.transport.release').run_async()).value
        self.assertGreaterEqual(closed, 1, 'пул закрывается приватным актом выгрузки')


class ActOptionsTest(OpenAIStandCase):
    """Числа тела акта приходят опциями от модуля; без них акт отказывает, а не берёт своё."""

    async def test_begin_without_transport_options_is_refused(self):
        from kernel.acts.errors import ActRefusedValueError
        with as_module(MODULE):
            begin = self.kernel.acts.kernel_get_act_atomic(BEGIN_ACT)
            with self.assertRaises(ActRefusedValueError):
                await begin.run_async('OPENAI_CHAT', 'lmstudio', self.stub.base_url, 'qwen-905', '{}', {}, '')
        self.assertEqual(self.stub.requests, [], 'до сети не дошло')
