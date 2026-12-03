# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Провайдер агента на стенде (арх инференса §3.1, §3.5, §6.3, §7.1а; ТЗ 2.2 §2.5, §7.2): сэмплинг «база + дельта» с
клампом, дрейфом и снапом, санитайз и белый список диалекта, `logit_bias` двумя режимами, лимит ответа; цепочка
селекторов (имя, список, JSON-селектор с деревьями утверждений, `{{global.*}}`, пригодность); политика ретрая —
без следов до первой порции, полуответ, не ретраемые ответы, 429 и остывание, «инференс не настроен» один раз."""
from kernel.entities.meta import AREA_GLOBAL
from kernel.notifications import SEVERITY_ERROR, SEVERITY_WARNING
from tests.stand.inference._support import InferenceStandCase, MODULE, TESTER, as_module, toml_value

FAST_RETRY = {('generation', 'retry_backoff_sec'): 0.01}


def provider_section(name, *, base_url, models=('*',), default_model='', script=None,
                     enabled=True, placement='local', token='', dialect='dummy', sampling=None, found=None,
                     silent=False, advertise=True):
    script = script or (({'content': f'from {name}'},),)
    options = {'mode': 'script', 'script': [list(step) for step in script]}
    if found is not None:
        options['models'] = list(found)                   # что дамми-поставщик ответит на опрос моделей
    if silent:
        options['models_refused'] = True                  # опрос моделей — отказ соединения (сервер не запущен)
    lines = ['', f'[providers.{name}]', 'family = "DUMMY"', f'dialect = {toml_value(dialect)}',
             f'placement = {toml_value(placement)}', f'base_url = {toml_value(base_url)}',
             f'models = {toml_value(list(models))}', f'default_model = {toml_value(default_model)}',
             f'enabled = {toml_value(enabled)}', f'token = {toml_value(token)}', f'extra = {toml_value(options)}',
             f'advertise = {toml_value(advertise)}']
    if sampling:
        lines.append(f'sampling = {toml_value(sampling)}')
    return '\n'.join(lines)


class ProviderStandCase(InferenceStandCase):
    def lab_listings(self):
        """Опросы моделей провайдера `lab` (дамми по умолчанию тоже опрашивается: его диалект даёт сведения)."""
        return [arguments for arguments in self.listings if arguments[2] == 'dummy://lab']

    def set_agent_meta(self, agent, *pairs):
        """Индивидуальные параметры агента — регулировкой (канон v26.57); имена — как у прежних ключей без `inference.`."""
        self.regulate(agent, {key[len('inference.'):]: value for key, value in pairs})

    def effective(self, agent, name):
        with as_module(TESTER):
            return self.kernel.modules.kernel_call_module_function_non_atomic(
                MODULE, 'inference_get_effective', agent)[name][0]

    def agent_meta(self, agent, key):
        with as_module(TESTER):
            found, value = self.acts.kernel_get_activity_atomic(agent).meta.try_get(AREA_GLOBAL, key)
        return value if found else None

    def call(self, function, *args):
        with as_module(TESTER):
            return self.kernel.modules.kernel_call_module_function_atomic(MODULE, function, *args)

    async def generate(self, agent, text='hi', answers=1):
        self.add(agent, text)
        await self.settle(agent, answers)
        return self.request()


class SamplingTest(ProviderStandCase):
    PROVIDER = 'sampling = { temperature = 0.7, top_p = 0.9, logit_bias = { "19" = -1.0 } }'

    async def test_the_provider_base_goes_into_the_request(self):
        agent = self.agent()
        request = await self.generate(agent)
        self.assertEqual(request['sampling']['temperature'], 0.7)
        self.assertEqual(request['sampling']['top_p'], 0.9)

    async def test_the_agent_base_shadows_and_the_delta_adds(self):
        agent = self.agent()
        self.set_agent_meta(agent, ('inference.sampling.temperature', 1.0), ('inference.sampling.temperature_delta', 0.5),
                            ('inference.sampling.top_p_delta', -0.1))
        request = await self.generate(agent)
        self.assertEqual(request['sampling']['temperature'], 1.5)
        self.assertAlmostEqual(request['sampling']['top_p'], 0.8)

    async def test_the_result_is_clamped_not_the_delta(self):
        agent = self.agent()
        self.set_agent_meta(agent, ('inference.sampling.temperature_delta', 5.0))
        request = await self.generate(agent)
        self.assertEqual(request['sampling']['temperature'], 2.0, 'кламп результата по диапазону параметра')
        self.assertAlmostEqual(self.effective(agent, 'sampling.temperature_delta'), 4.0,
                               msg='сама надбавка не клампится — затухает ×0.8 на ответ')

    async def test_the_delta_drifts_and_snaps_away(self):
        agent = self.agent()
        self.set_agent_meta(agent, ('inference.sampling.temperature_delta', 0.5),
                            ('inference.sampling.top_p_delta', 0.059))     # ×0.8 = 0.047 < снапа 0.05
        await self.generate(agent)
        self.assertAlmostEqual(self.effective(agent, 'sampling.temperature_delta'), 0.4)
        self.assertIsNone(self.effective(agent, 'sampling.top_p_delta'), 'меньше снапа — ноль (вычислением)')
        self.assertIsNone(self.agent_meta(agent, 'inference.sampling.temperature_delta'), 'в мету ничего не пишется')

    async def test_garbage_is_dropped_with_a_warning(self):
        agent = self.agent()
        with self.assertRaises(ValueError, msg='мусор регулировка не принимает'):
            self.set_agent_meta(agent, ('inference.sampling.temperature', 'hot'))
        with as_module(TESTER):
            self.kernel.globals.kernel_global_set_atomic('team_temperature', 'hot')
        self.set_agent_meta(agent, ('inference.sampling.temperature', '{{global.team_temperature}}'))
        request = await self.generate(agent)
        self.assertEqual(request['sampling']['temperature'], 0.7, 'мусор агента не затеняет базу провайдера')
        sanitized = self.notifications(self.kernel, 'inference.sampling_sanitized')
        self.assertEqual([n.severity for n in sanitized], [SEVERITY_WARNING])

    async def test_logit_bias_extends_or_replaces(self):
        agent = self.agent()
        self.set_agent_meta(agent, ('inference.logit_bias', {'95': 2.0}))
        request = await self.generate(agent)
        self.assertEqual(request['sampling']['logit_bias'], {'19': -1.0, '95': 2.0}, 'extend — по умолчанию')
        self.set_agent_meta(agent, ('inference.logit_bias_mode', 'replace'))
        request = await self.generate(agent, 'again', 2)
        self.assertEqual(request['sampling']['logit_bias'], {'95': 2.0})


class WhitelistTest(ProviderStandCase):
    DIALECTS = {'dummy_strict': {'field_whitelist': ['temperature']}}
    PROVIDER = 'sampling = { temperature = 0.7, top_p = 0.9 }'

    def write_settings(self, script=(), **kwargs):
        kwargs['dialect'] = 'dummy_strict'
        super().write_settings(script, **kwargs)

    async def test_fields_out_of_the_dialect_whitelist_are_cut_once_per_agent_and_key(self):
        agent = self.agent()
        self.set_agent_meta(agent, ('inference.sampling.top_k', 40))
        request = await self.generate(agent)
        self.assertEqual(request['sampling'], {'temperature': 0.7})
        await self.generate(agent, 'again', 2)
        dropped = self.notifications(self.kernel, 'inference.sampling_param_dropped')
        self.assertEqual(len(dropped), 1, 'отрезанный параметр регулировки — разово на пару (агент, параметр)')
        self.assertEqual(dropped[0].severity, SEVERITY_WARNING)


class AnswerLimitTest(ProviderStandCase):
    SCRIPT = ([{'content': 'one two three four five six seven eight nine ten eleven twelve'}],)
    OVERRIDES = {('generation', 'chunk_tokens'): 2}

    async def test_the_limit_goes_into_the_request_and_cuts_the_stream(self):
        agent = self.agent()
        self.set_agent_meta(agent, ('inference.max_tokens_per_answer', 3))
        request = await self.generate(agent)
        self.assertEqual(request['max_tokens'], 3)
        answer = self.answers(agent)[0]
        self.assertLess(len(self.text_of(answer)), len('one two three four five six seven eight nine ten eleven'),
                        'поток оборван по лимиту')
        usage = self.meta_of(answer)['inference.usage']
        self.assertEqual(usage['finish'], 'length')
        self.assertNotIn('inference.interrupted', self.meta_of(answer), 'усечение по лимиту — не обрыв')


class SelectorsTest(ProviderStandCase):
    SETTINGS_TAIL = '\n'.join((
        provider_section('second', base_url='dummy://second', models=('small-1', 'big-2'), default_model='small-1'),
        provider_section('off', base_url='dummy://off', enabled=False),
        provider_section('cloudy', base_url='dummy://cloudy', placement='cloud', default_model='dummy-model'),
    ))

    def base_url(self, index=-1):
        return self.requests[index][2]

    def model(self, index=-1):
        return self.requests[index][3]

    async def test_no_selector_means_the_default(self):
        agent = self.agent()
        await self.generate(agent)
        self.assertEqual(self.model(), 'dummy-model')

    async def test_unavailable_default_keeps_its_name_across_key_changes(self):
        manager = self.kernel.modules
        self.call('inference_choose_default_provider', 'cloudy')
        agent = self.agent()

        def picked():
            with as_module(TESTER):
                return manager.kernel_call_module_function_non_atomic(MODULE, 'inference_get_provider_for', agent)['provider']

        async def status():
            with as_module(TESTER):
                return await manager.kernel_call_module_function_async(MODULE, 'inference_default_provider_status')

        self.assertEqual((await status())['state'], 'key')
        self.assertIsNone(picked())
        fallback = self.agent(adjust={'provider': ['cloudy', 'second']})
        await self.generate(fallback)
        self.assertEqual(self.base_url(), 'dummy://second')
        for token in ('example-one', '', 'example-two'):
            with as_module(TESTER):
                await manager.kernel_set_settings_secret_async(MODULE, ('providers', 'cloudy', 'token'), token)
            self.assertTrue(await self.wait_for(lambda: picked() == ('cloudy' if token else None)))
            self.assertEqual(await status(), {'name': 'cloudy', 'section': 'cloudy', 'state': 'ready' if token else 'key'})

    async def test_a_name_and_a_list_first_usable_wins(self):
        agent = self.agent(adjust={'provider': 'SECOND'})
        await self.generate(agent)
        self.assertEqual(self.base_url(), 'dummy://second')
        other = self.agent(adjust={'provider': ['ghost', 'off', 'cloudy', 'second']})
        await self.generate(other)
        self.assertEqual(self.base_url(), 'dummy://second', 'нет такого, выключен, облако без токена — мимо')

    async def test_a_json_selector_picks_the_model_by_assertions(self):
        selector = {'provider': 'second', 'model': {'name': {'assert': 'str.starts_with', 'prefix': 'big'}}}
        agent = self.agent(adjust={'provider': [selector]})
        await self.generate(agent)
        self.assertEqual((self.base_url(), self.model()), ('dummy://second', 'big-2'))

    async def test_a_json_selector_with_a_provider_tree(self):
        selector = {'provider': {'assert': 'str.ends_with', 'suffix': 'cond'}, 'model': {'name': ['small-1']}}
        agent = self.agent(adjust={'provider': [selector]})
        await self.generate(agent)
        self.assertEqual((self.base_url(), self.model()), ('dummy://second', 'small-1'))

    async def test_a_selector_that_finds_nothing_passes_to_the_next(self):
        nothing = {'provider': 'second', 'model': {'name': {'assert': 'str.starts_with', 'prefix': 'huge'}}}
        agent = self.agent(adjust={'provider': [nothing, 'dummy']})
        await self.generate(agent)
        self.assertEqual(self.model(), 'dummy-model')

    async def test_global_variables_are_substituted(self):
        with as_module(TESTER):
            self.kernel.globals.kernel_global_set_atomic('team_provider', 'second')
        agent = self.agent(adjust={'provider': '{{global.team_provider}}'})
        await self.generate(agent)
        self.assertEqual(self.base_url(), 'dummy://second')

    async def test_the_target_model_is_a_soft_preference(self):
        agent = self.agent(adjust={'provider': 'second', 'target_model': 'big-2'})
        await self.generate(agent)
        self.assertEqual(self.model(), 'big-2')

    async def test_the_provider_for_the_agent_is_public(self):
        agent = self.agent(adjust={'provider': 'second'})
        with as_module(TESTER):
            info = self.kernel.modules.kernel_call_module_function_non_atomic(MODULE, 'inference_get_provider_for',
                                                                             agent)
        self.assertEqual((info['provider'], info['model']), ('second', 'small-1'))


class AnnounceTest(ProviderStandCase):
    """ТЗ 2.5 §5: провайдеры для анонса в описаниях тулов (`{{inference.provider_count}}`,
    `{{inference.provider_list}}` — отвечает владелец тула): пригодные и рекламируемые, атомарно-быстрые функции."""
    SETTINGS_TAIL = '\n'.join((
        provider_section('second', base_url='dummy://second', models=('small-1', 'big-2'), default_model='small-1'),
        provider_section('off', base_url='dummy://off', enabled=False),
        provider_section('cloudy', base_url='dummy://cloudy', placement='cloud'),
        provider_section('hidden', base_url='dummy://hidden', advertise=False),
    ))

    async def test_count_and_list_cover_usable_advertised_providers(self):
        listed = {item['name']: item for item in self.call('inference_get_provider_list')}
        self.assertEqual(self.call('inference_get_provider_count'), len(listed))
        self.assertLessEqual({'dummy', 'second'}, set(listed))
        self.assertFalse({'off', 'cloudy', 'hidden'} & set(listed), 'выключенный, облако без токена, нерекламируемый')
        self.assertEqual(listed['second'], {'name': 'second', 'family': 'DUMMY', 'placement': 'local',
                                            'default_model': 'small-1', 'models': ('small-1', 'big-2'),
                                            'default': False})
        self.assertIs(listed['dummy']['default'], True)

    async def test_functions_are_atomic(self):
        from kernel.modules import FUNCTION_ATOMIC
        functions = {item.name: item for item in self.kernel.modules.kernel_get_module_public_functions_atomic(MODULE)}
        for name in ('inference_get_provider_count', 'inference_get_provider_list'):
            with self.subTest(name):
                self.assertEqual(functions[name].function_class, FUNCTION_ATOMIC)


class ChildWindowTest(ProviderStandCase):
    """Решение архитектора 23.10 (В1): окно модели, которую получит ребёнок агента с такими регулировками, — до рождения
    ребёнка (подбор детализации роли в `create_agent`). Селекция §3.1 по наследуемым регулировкам родословной родителя
    и своим `adjustments`; без активности и без побочек."""
    SETTINGS_TAIL = '\n'.join((
        provider_section('second', base_url='dummy://second', models=('small-1', 'big-2'), default_model='small-1'),
        '[models.dummy-model]\ncontext_window = 1992\n[models.small-1]\ncontext_window = 905\n'
        '[models.big-2]\ncontext_window = 9005\n',
    ))

    def window(self, parent, adjustments):
        with as_module(TESTER):
            return self.kernel.modules.kernel_call_module_function_non_atomic(
                MODULE, 'inference_get_child_context_window', parent, adjustments)

    async def test_without_adjustments_the_default(self):
        self.assertEqual(self.window(self.agent(), {}), 1992)

    async def test_own_adjustments_aim_the_model(self):
        parent = self.agent()
        self.assertEqual(self.window(parent, {'provider': 'second'}), 905)
        self.assertEqual(self.window(parent, {'provider': 'second', 'target_model': 'big-2'}), 9005)

    async def test_parent_regulations_are_inherited(self):
        parent = self.agent(adjust={'provider': 'second'})
        self.assertEqual(self.window(parent, {}), 905)
        self.assertEqual(self.window(parent, {'target_model': 'big-2'}), 9005, 'своё — поверх наследуемого')

    async def test_no_side_effects(self):
        parent = self.agent()
        before = len(self.acts.kernel_get_feed_messages_non_atomic(parent))
        self.window(parent, {'provider': 'second'})
        self.assertEqual(len(self.acts.kernel_get_feed_messages_non_atomic(parent)), before)

    async def test_bad_adjustment_is_refused(self):
        with self.assertRaises(ValueError):
            self.window(self.agent(), {'no_such': 1})

    async def test_registered_as_long_sync(self):
        from kernel.modules import FUNCTION_NON_ATOMIC
        functions = {item.name: item for item in self.kernel.modules.kernel_get_module_public_functions_atomic(MODULE)}
        self.assertEqual(functions['inference_get_child_context_window'].function_class, FUNCTION_NON_ATOMIC)


class RetryBeforeFirstPortionTest(ProviderStandCase):
    SCRIPT = ([{'fail': 'refused', 'attempts': 2}, {'content': 'ok'}],)
    OVERRIDES = FAST_RETRY

    async def test_a_failure_before_the_first_portion_leaves_no_trace(self):
        agent = self.agent()
        await self.generate(agent)
        self.assertEqual([self.text_of(m) for m in self.answers(agent)], ['ok'])
        self.assertEqual(len(self.requests), 3)
        self.assertNotIn('inference.interrupted', self.meta_of(self.answers(agent)[0]))


class RetryHalfAnswerTest(ProviderStandCase):
    SCRIPT = ([{'content': 'half '}, {'fail': 'reset', 'attempts': 1}, {'content': 'rest'}],)
    OVERRIDES = FAST_RETRY

    async def test_a_half_answer_is_dropped_and_the_retry_answers_whole(self):
        agent = self.agent()
        await self.generate(agent)
        self.assertEqual([self.text_of(m) for m in self.answers(agent)], ['half rest'])


class RetryLeaveTest(ProviderStandCase):
    SCRIPT = ([{'content': 'half'}, {'fail': 'reset'}],)
    OVERRIDES = {**FAST_RETRY, ('generation', 'retry_policy'): 'leave'}

    async def test_policy_leave_keeps_the_marked_half(self):
        agent = self.agent()
        await self.generate(agent)
        await self.quiet()
        self.assertEqual(len(self.requests), 1)
        self.assertIs(self.meta_of(self.answers(agent)[0]).get('inference.interrupted'), True)


class RetryLeaveBeforeFirstPortionTest(ProviderStandCase):
    SCRIPT = ([{'fail': 'reset'}],)
    OVERRIDES = {**FAST_RETRY, ('generation', 'retry_policy'): 'leave'}

    async def test_policy_leave_before_the_first_portion_leaves_no_message(self):
        agent = self.agent()
        self.add(agent, 'hi')
        ok = await self.wait_for(lambda: self.requests, 5.0)
        self.assertTrue(ok)
        await self.quiet(0.5)
        self.assertEqual(self.answers(agent), [], 'ошибка до первой порции — пустое сообщение ответа удаляется')


class RejectedTest(ProviderStandCase):
    SCRIPT = ([{'fail': 'http_400'}],)
    OVERRIDES = FAST_RETRY

    async def test_a_rejected_request_is_not_retried(self):
        agent = self.agent()
        self.add(agent, 'hi')
        await self.wait_for(lambda: self.notifications(self.kernel, 'inference.request_rejected'))
        await self.quiet()
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(self.answers(agent), [])
        # Генерация оставлена — громко (решение владельца 10.11, трасса `stable`): ERROR и след на агенте.
        self.assertEqual(self.notifications(self.kernel, 'inference.request_rejected')[0].severity, SEVERITY_ERROR)


class TemplateErrorTest(ProviderStandCase):
    SCRIPT = ([{'fail': 'http_500_template'}],)
    OVERRIDES = FAST_RETRY

    def write_settings(self, script=(), **kwargs):
        kwargs['dialect'] = 'lmstudio'
        super().write_settings(script, **kwargs)

    async def test_a_template_error_is_not_retried_where_the_dialect_says_so(self):
        agent = self.agent()
        self.add(agent, 'hi')
        await self.wait_for(lambda: self.notifications(self.kernel, 'inference.template_error'))
        await self.quiet()
        self.assertEqual(len(self.requests), 1)


class TemplateErrorElsewhereTest(ProviderStandCase):
    SCRIPT = ([{'fail': 'http_500_template', 'attempts': 1}, {'content': 'ok'}],)
    OVERRIDES = FAST_RETRY

    async def test_a_template_error_elsewhere_is_an_ordinary_server_failure(self):
        agent = self.agent()
        await self.generate(agent)
        self.assertEqual(len(self.requests), 2)


class TooManyRequestsTest(ProviderStandCase):
    SCRIPT = ([{'fail': 'http_429', 'attempts': 1}, {'content': 'ok'}],)
    OVERRIDES = FAST_RETRY

    async def test_429_is_retried(self):
        agent = self.agent()
        await self.generate(agent)
        self.assertEqual(len(self.requests), 2)


class CoolingTest(ProviderStandCase):
    SCRIPT = ([{'fail': 'http_429'}],)
    OVERRIDES = {**FAST_RETRY, ('generation', 'retry_max'): 2}

    async def test_stubborn_429_cools_the_provider(self):
        agent = self.agent()
        self.add(agent, 'hi')
        await self.wait_for(lambda: self.notifications(self.kernel, 'inference.provider_cooling'))
        self.assertIs(self.call('inference_get_provider_metrics', 'dummy')['cooling'], True)
        with as_module(TESTER):
            ok, reason = self.kernel.modules.kernel_call_module_function_non_atomic(MODULE, 'inference_can_serve',
                                                                                   agent)
        self.assertFalse(ok)
        self.assertIn('остывает', reason)


class UnreachableTest(ProviderStandCase):
    SCRIPT = ([{'fail': 'refused'}],)
    OVERRIDES = {**FAST_RETRY, ('generation', 'retry_max'): 2}

    async def test_an_unreachable_provider_is_reported_once_per_series_without_substitution(self):
        agent = self.agent()
        self.add(agent, 'hi')
        await self.wait_for(lambda: self.notifications(self.kernel, 'inference.provider_unreachable'))
        await self.quiet()
        self.assertEqual(len(self.requests), 3, 'первая попытка и два повтора')
        unreachable = self.notifications(self.kernel, 'inference.provider_unreachable')
        self.assertEqual([n.severity for n in unreachable], [SEVERITY_ERROR])
        self.assertIn('инференс не настроен', str(unreachable[0].payload))
        self.assertEqual(self.answers(agent), [], 'подмены другим провайдером нет')


class ChainTest(ProviderStandCase):
    SCRIPT = ([{'fail': 'refused'}],)
    OVERRIDES = {**FAST_RETRY, ('generation', 'retry_policy'): 'chain'}
    SETTINGS_TAIL = provider_section('second', base_url='dummy://second')

    async def test_policy_chain_moves_to_the_next_selector(self):
        agent = self.agent(adjust={'provider': ['dummy', 'second']})
        await self.generate(agent)
        self.assertEqual(self.requests[-1][2], 'dummy://second')
        self.assertEqual([self.text_of(m) for m in self.answers(agent)], ['from second'])


class DiscoveryTest(ProviderStandCase):
    """Вердикт 9 к отчёту 2.2: селекция не кешируется, кешируется только список моделей поставщика — со сроком
    `[knowledge].models_ttl_sec` и перезапросом, если модели не нашлось (раз за срок: промах не дёргает акт на каждой
    генерации)."""
    SETTINGS_TAIL = provider_section('lab', base_url='dummy://lab', models=('lab-*',), found=('lab-small', 'lab-big'))

    async def test_the_list_lives_for_its_term(self):
        selector = {'provider': 'lab', 'model': {'name': 'lab-big'}}
        agent = self.agent(adjust={'provider': [selector]})
        for turn in range(3):
            await self.generate(agent, f'turn {turn}', turn + 1)
        self.assertEqual(self.requests[-1][3], 'lab-big', 'модель — из ответа поставщика')
        self.assertEqual(len(self.lab_listings()), 1, 'список живёт свой срок')

    async def test_a_missing_model_asks_again_once_per_term(self):
        selector = {'provider': 'lab', 'model': {'name': 'lab-huge'}}
        agent = self.agent(adjust={'provider': [selector, 'dummy']})
        for turn in range(3):
            await self.generate(agent, f'turn {turn}', turn + 1)
        self.assertEqual(self.requests[-1][3], 'dummy-model', 'не нашлось — дальше по цепочке')
        self.assertEqual(len(self.lab_listings()), 2, 'промах — один перезапрос за срок, не на каждую генерацию')


class DiscoveryTermTest(DiscoveryTest):
    OVERRIDES = {('knowledge', 'models_ttl_sec'): 0}

    async def test_the_list_lives_for_its_term(self):
        selector = {'provider': 'lab', 'model': {'name': 'lab-big'}}
        agent = self.agent(adjust={'provider': [selector]})
        for turn in range(3):
            await self.generate(agent, f'turn {turn}', turn + 1)
        self.assertGreaterEqual(len(self.lab_listings()), 3, 'срок истёк — опрос на каждой генерации')

    async def test_a_missing_model_asks_again_once_per_term(self):
        pass                                               # двойник класса: здесь проверяется только срок


class DiscoveryFailureTest(ProviderStandCase):
    """Вердикт 3 (б) к отчёту второй половины 2.2: неудача опроса моделей помнится `[knowledge].models_failure_ttl_sec`
    — в этот срок опрос не повторяется и предупреждение не пишется."""
    SETTINGS_TAIL = provider_section('lab', base_url='dummy://lab', models=('lab-*',), silent=True)

    async def test_a_silent_provider_is_asked_once_per_term(self):
        selector = {'provider': 'lab', 'model': {'name': 'lab-big'}}
        def warm_finished():
            return any('«lab»' in str(notice.payload)
                       for notice in self.notifications(self.kernel, 'inference.models_warm_failed'))
        self.assertTrue(await self.wait_for(warm_finished, 5.0), 'завершился стартовый опрос lab')
        warm = len(self.lab_listings())                 # предзагрузка при старте: неудача без памяти (решение 03.11)
        agent = self.agent(adjust={'provider': [selector, 'dummy']})
        for turn in range(3):
            await self.generate(agent, f'turn {turn}', turn + 1)
        self.assertEqual(warm, 1, 'предзагрузка спросила один раз')
        self.assertEqual(len(self.lab_listings()) - warm, 1, 'неудача генерации помнится свой срок: опрос не повторяется')
        self.assertEqual(len(self.notifications(self.kernel, 'inference.models_discovery_failed')), 1)


class DiscoveryFailureTermTest(DiscoveryFailureTest):
    OVERRIDES = {('knowledge', 'models_failure_ttl_sec'): 0}

    async def test_a_silent_provider_is_asked_once_per_term(self):
        selector = {'provider': 'lab', 'model': {'name': 'lab-big'}}
        agent = self.agent(adjust={'provider': [selector, 'dummy']})
        for turn in range(3):
            await self.generate(agent, f'turn {turn}', turn + 1)
        self.assertGreaterEqual(len(self.lab_listings()), 3, 'нулевой срок — опрос на каждой генерации')


class AcceptedTypesTest(ProviderStandCase):
    """`inference_get_provider_for` говорит, какие типы модель агента ест нативно (стык loop_guard, пломба-картинка
    `FILL_IMAGE`: котик — только модели, которая видит картинки): текст всегда, плюс нативные типы семейства по
    модальностям карточки модели."""
    SETTINGS_TAIL = '[models.dummy-model]\nmodalities = ["text", "image"]\n'

    def provider_for(self, agent):
        with as_module(TESTER):
            return self.kernel.modules.kernel_call_module_function_non_atomic(MODULE, 'inference_get_provider_for',
                                                                             agent)

    async def test_a_seeing_model_accepts_images(self):
        selected = self.provider_for(self.agent())
        self.assertEqual(selected['modalities_source'], 'model')
        self.assertEqual(selected['modalities'], ['text', 'image'])
        types = selected['accepted_types']
        self.assertIn('text/plain', types)
        self.assertIn('image/png', types)


class TextOnlyTypesTest(AcceptedTypesTest):
    SETTINGS_TAIL = ''

    async def test_a_seeing_model_accepts_images(self):
        self.assertEqual(self.provider_for(self.agent())['accepted_types'], ['text/plain'])
