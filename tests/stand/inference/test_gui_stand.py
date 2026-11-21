# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Договор инференса с GUI на стенде (арх GUI §8 «Договор с модулями»; письмо писателя GUI `gui_to_inference.md` §1–§5;
ТЗ 2.2 §2.12): шаблон вкладки разбирается, тексты на ru и en; `get` отдаёт каждый путь шаблона значением того же типа;
модель и провайдер — только чтение с пояснением на языке окна; `set` пишет базу агента в мету, `reset` её удаляет;
диапазон и белый список диалекта — текстом ошибки; подстановка `{{global.*}}` — только чтение; дельты — строкой."""
import os
import tomllib

from kernel.entities.meta import AREA_GLOBAL, AREA_LOCAL
from tests.stand.inference._support import InferenceStandCase, MODULE, TESTER, as_module, module_set

TAB = 'inference'
RU = {'language': 'ru', 'gui': 'gui', 'user': None, 'session': None, 'frontend': None, 'operator': {}}
EN = {**RU, 'language': 'en'}


def template():
    path = os.path.join(module_set(), MODULE, '.gui', 'activity_settings', 'inference.toml')
    with open(path, 'rb') as stream:
        return tomllib.load(stream)


def template_paths(table, prefix=''):
    out = {}
    for key, value in table.items():
        path = f'{prefix}{key}'
        if isinstance(value, dict) and key != 'logit_bias':
            out.update(template_paths(value, path + '.'))
        else:
            out[path] = value
    return out


class GuiStandCase(InferenceStandCase):
    PROVIDER = 'sampling = { temperature = 0.7, top_p = 0.9 }'

    async def get(self, agent, context=RU):
        with as_module('gui'):
            return await self.kernel.modules.kernel_call_module_function_async(
                MODULE, 'gui_activity_settings_get', agent, TAB, context)

    async def get_one(self, agent, key, context=RU):
        with as_module('gui'):
            return await self.kernel.modules.kernel_call_module_function_async(
                MODULE, 'gui_activity_setting_get', agent, TAB, key, context)

    async def set(self, agent, changes=None, reset=(), context=RU):
        with as_module('gui'):
            return await self.kernel.modules.kernel_call_module_function_async(
                MODULE, 'gui_activity_settings_set', agent, TAB, changes or {}, list(reset), context)

    def agent_meta(self, agent, key):
        """Своя регулировка агента по имени прежнего ключа меты (`inference.X` → параметр `X`) либо `None`."""
        with as_module(TESTER):
            value, source = self.kernel.modules.kernel_call_module_function_non_atomic(
                MODULE, 'inference_get_effective', agent)[key[len('inference.'):]]
        return value if source == 'agent' else None


class TemplateTest(GuiStandCase):
    async def test_the_tab_template_parses_and_has_a_header(self):
        path = os.path.join(module_set(), MODULE, '.gui', 'activity_settings', 'inference.toml')
        with open(path, encoding='utf-8') as stream:
            text = stream.read()
        self.assertTrue(text.splitlines()[2].startswith('#@ title = { ru = "Инференс", en = "Inference" }'),
                        'шапка — первый блок #@ (после SPDX-заголовка)')
        self.assertIn('#@ for = ["agent"]', text)
        paths = template_paths(template())
        for path in ('model.provider', 'model.target_model', 'model.economy_level', 'limits.max_tokens_per_answer',
                     'sampling.temperature', 'sampling.drift', 'sampling.dry.multiplier', 'bias.mode',
                     'bias.logit_bias'):
            self.assertIn(path, paths)

    async def test_every_text_has_both_languages(self):
        path = os.path.join(module_set(), MODULE, '.gui', 'activity_settings', 'inference.toml')
        with open(path, encoding='utf-8') as stream:
            for line in stream:
                if line.startswith('#@ title = {') or line.startswith('#@ labels.'):
                    self.assertIn('ru = ', line)
                    self.assertIn('en = ', line)
        texts = os.path.join(module_set(), MODULE, '.gui', 'texts.toml')
        with open(texts, 'rb') as stream:
            for key, value in tomllib.load(stream).items():
                self.assertTrue(key.startswith('inference.'), key)
                self.assertTrue(value.get('ru') and value.get('en'), key)

    async def test_three_functions_are_async(self):
        with as_module(TESTER):
            declared = {info.name: info.function_class
                        for info in self.kernel.modules.kernel_get_module_public_functions_atomic(MODULE)}
        for name in ('gui_activity_settings_get', 'gui_activity_setting_get', 'gui_activity_settings_set'):
            self.assertEqual(declared.get(name), 'async', name)


class GetTest(GuiStandCase):
    async def test_every_path_comes_with_the_template_type(self):
        agent = self.agent()
        settings = await self.get(agent)
        for path, default in template_paths(template()).items():
            self.assertIn(path, settings, path)
            self.assertIs(type(settings[path]['value']), type(default), f'{path}: тип как в шаблоне')

    async def test_model_and_provider_are_editable_with_the_cache_cost_note(self):
        agent = self.agent()
        ru = await self.get(agent, RU)
        en = await self.get(agent, EN)
        for path in ('model.provider', 'model.target_model', 'model.economy_level'):
            self.assertNotIn('readonly', ru[path], 'канон v26.59: правятся регулировкой')
            self.assertIn('кеш', ru[path]['note'])
            self.assertIn('cache', en[path]['note'])
        self.assertEqual(ru['model.provider']['value'], 'dummy')
        self.assertIn('dummy', [option['value'] for option in ru['model.provider']['options']])

    async def test_sampling_shows_the_base_of_the_provider(self):
        agent = self.agent()
        temperature = await self.get_one(agent, 'sampling.temperature')
        self.assertEqual((temperature['value'], temperature['source'], temperature['base']), (0.7, 'base', 0.7))

    async def test_the_drift_is_a_line_of_deltas(self):
        agent = self.agent(adjust={'sampling.temperature_delta': 0.12})
        drift = await self.get_one(agent, 'sampling.drift')
        self.assertEqual(drift['value'], 'temperature +0.12')
        self.assertIs(drift['readonly'], True)

    async def test_a_global_substitution_is_shown_resolved_and_read_only(self):
        with as_module(TESTER):
            self.kernel.globals.kernel_global_set_atomic('team_temperature', 0.95)
        agent = self.agent(adjust={'sampling.temperature': '{{global.team_temperature}}'})
        temperature = await self.get_one(agent, 'sampling.temperature')
        self.assertEqual(temperature['value'], 0.95)
        self.assertIs(temperature['readonly'], True)
        self.assertIn('глобальн', temperature['note'])

    async def test_a_wrong_tab_is_an_error(self):
        agent = self.agent()
        with as_module('gui'), self.assertRaises(ValueError):
            await self.kernel.modules.kernel_call_module_function_async(
                MODULE, 'gui_activity_settings_get', agent, 'other', RU)


class SetTest(GuiStandCase):
    async def test_set_writes_the_agent_base_and_reset_removes_it(self):
        agent = self.agent()
        answer = await self.set(agent, {'sampling.temperature': 1.2, 'limits.max_tokens_per_answer': 905})
        self.assertEqual(answer, {'sampling.temperature': None, 'limits.max_tokens_per_answer': None})
        self.assertEqual(self.agent_meta(agent, 'inference.sampling.temperature'), 1.2)
        self.assertEqual(self.agent_meta(agent, 'inference.max_tokens_per_answer'), 905)
        temperature = await self.get_one(agent, 'sampling.temperature')
        self.assertEqual((temperature['value'], temperature['source']), (1.2, 'own'))
        answer = await self.set(agent, reset=['sampling.temperature'])
        self.assertEqual(answer, {'sampling.temperature': None})
        self.assertIsNone(self.agent_meta(agent, 'inference.sampling.temperature'))
        self.assertEqual((await self.get_one(agent, 'sampling.temperature'))['source'], 'base')

    async def test_the_answer_limit_is_empty_by_default_and_zero_removes_it(self):
        """Решение владельца 30.10: предела ответа по умолчанию нет (0 — «без предела»: решают провайдер и модель;
        локальным моделям часто нужно долго думать). Ноль в поле снимает своё значение агента, а не пишет «0»."""
        agent = self.agent()
        limit = await self.get_one(agent, 'limits.max_tokens_per_answer')
        self.assertEqual(limit['value'], 0, 'без предела, а не 8192')
        await self.set(agent, {'limits.max_tokens_per_answer': 905})
        answer = await self.set(agent, {'limits.max_tokens_per_answer': 0})
        self.assertEqual(answer, {'limits.max_tokens_per_answer': None})
        self.assertIsNone(self.agent_meta(agent, 'inference.max_tokens_per_answer'))
        self.assertEqual((await self.get_one(agent, 'limits.max_tokens_per_answer'))['value'], 0)

    async def test_out_of_range_is_a_text_and_nothing_is_written(self):
        agent = self.agent()
        answer = await self.set(agent, {'sampling.temperature': 19.0, 'sampling.top_p': 0.5}, context=EN)
        self.assertIsInstance(answer['sampling.temperature'], str)
        self.assertIn('0', answer['sampling.temperature'])
        self.assertIsNone(answer['sampling.top_p'], 'частично принятая пачка — норма')
        self.assertIsNone(self.agent_meta(agent, 'inference.sampling.temperature'))
        self.assertEqual(self.agent_meta(agent, 'inference.sampling.top_p'), 0.5)

    async def test_model_and_provider_are_set_by_a_regulation(self):
        agent = self.agent()
        await self.quiet()                                # рождение агента — короткий круг гейта: не «идёт генерация»
        answer = await self.set(agent, {'model.provider': 'other', 'model.target_model': 'm', 'model.economy_level': 3})
        self.assertIsInstance(answer['model.provider'], str, 'неизвестный провайдер — текст ошибки')
        self.assertEqual((answer['model.target_model'], answer['model.economy_level']), (None, None))
        self.assertEqual(self.agent_meta(agent, 'inference.target_model'), 'm')
        self.assertEqual(self.agent_meta(agent, 'inference.economy_level'), 3)

    async def test_dry_and_bias_map_to_their_meta(self):
        agent = self.agent()
        answer = await self.set(agent, {'sampling.dry.multiplier': 0.8, 'bias.mode': 'replace',
                                        'bias.logit_bias': {'95': -1.0}})
        self.assertEqual(set(answer.values()), {None})
        self.assertEqual(self.agent_meta(agent, 'inference.sampling.dry_multiplier'), 0.8)
        self.assertEqual(self.agent_meta(agent, 'inference.logit_bias_mode'), 'replace')
        self.assertEqual(self.agent_meta(agent, 'inference.logit_bias'), {'95': -1.0})

    async def test_unknown_keys_and_bad_values_are_texts(self):
        agent = self.agent()
        answer = await self.set(agent, {'sampling.nothing': 1, 'bias.mode': 'merge', 'sampling.top_k': 'many'})
        self.assertTrue(all(isinstance(text, str) for text in answer.values()), answer)

    async def test_an_accepted_change_applies_to_the_next_generation(self):
        agent = self.agent()
        await self.set(agent, {'sampling.temperature': 1.5})
        self.add(agent, 'hi')
        await self.settle(agent)
        self.assertEqual(self.request()['sampling']['temperature'], 1.5)


class WhitelistGuiTest(GuiStandCase):
    DIALECTS = {'dummy_strict': {'field_whitelist': ['temperature']}}

    def write_settings(self, script=(), **kwargs):
        kwargs['dialect'] = 'dummy_strict'
        super().write_settings(script, **kwargs)

    async def test_a_parameter_the_dialect_does_not_take(self):
        agent = self.agent()
        min_p = await self.get_one(agent, 'sampling.min_p', EN)
        self.assertIs(min_p['readonly'], True)
        self.assertIn('min_p', min_p['note'])
        answer = await self.set(agent, {'sampling.min_p': 0.05}, context=EN)
        self.assertIn('min_p', answer['sampling.min_p'])


class StopMenuTest(GuiStandCase):
    """Пункт меню агента «Остановить генерацию» (решение владельца 02.11): виден, только пока агент генерирует;
    нажатие останавливает генерацию той же ручкой, что `inference_abort_generation`; ответ модели не повторяется."""
    SCRIPT = ([{'content': 'one two three four five six seven eight nine ten'}],)
    EXTRA = {'portion_delay_sec': 0.1}
    OVERRIDES = {('generation', 'chunk_tokens'): 1}

    async def state(self, agent):
        with as_module('gui'):
            return await self.kernel.modules.kernel_call_module_function_async(
                MODULE, 'gui_activity_menu_state', agent, ['stop'], RU)

    async def click(self, agent):
        with as_module('gui'):
            return await self.kernel.modules.kernel_call_module_function_async(
                MODULE, 'gui_activity_menu_click', agent, 'stop', RU)

    async def test_the_menu_file_parses(self):
        path = os.path.join(module_set(), MODULE, '.gui', 'activity_menu', 'generation.toml')
        with open(path, 'rb') as stream:
            items = tomllib.load(stream)['item']
        self.assertEqual([(item['id'], item['for']) for item in items], [('stop', ['agent'])])
        self.assertTrue(all(items[0]['title'].get(language) for language in ('ru', 'en')))

    async def test_the_item_is_seen_only_while_generating_and_stops_it(self):
        agent = self.agent()
        self.assertFalse((await self.state(agent))['items']['stop']['visible'], 'агент молчит — пункта нет')
        self.add(agent, 'hi')
        await self.wait_for(lambda: self.answers(agent) and self.answers(agent)[0].chunks)
        self.assertTrue((await self.state(agent))['items']['stop']['visible'], 'генерирует — пункт виден')
        self.assertIsNone(await self.click(agent))
        meta = self.meta_of(self.answers(agent)[0])
        self.assertIs(meta.get('inference.interrupted'), True, 'написанное осталось, помечено прерванным')
        self.assertFalse((await self.state(agent))['items']['stop']['visible'], 'остановлен — пункта нет')
        await self.quiet()
        self.assertEqual(len(self.requests), 1, 'остановка — воля человека: повтора нет')
        self.add(agent, 'go on')
        self.assertTrue(await self.wait_for(lambda: len(self.requests) == 2), 'новое сообщение — агент отвечает снова')

    async def test_a_click_without_a_generation_is_a_refusal_text(self):
        agent = self.agent()
        text = await self.click(agent)
        self.assertIn('не генерирует', text)


class GenerationSpeedTest(GuiStandCase):
    KERNEL_CLOCK_PERIOD_MS = 1000  # шаг грубых часов в поставке
    SCRIPT = ([{'content': 'one'}, {'content': 'two'}, {'stall': 0.6}, {'content': 'three'}],
              [{'stall': 0.8}, {'content': 'four'}, {'content': 'five'}, {'content': 'six'}])
    EXTRA = {'portion_delay_sec': 0.08}

    async def test_speed_history_survives_tool_and_world_restore(self):
        from modules.inference.metrics.speed import HISTORY_KEY
        release_tool = []

        async def waiting(**kwargs):
            await self.wait_for(lambda: release_tool, 5.0)
            return 'tool result'

        def has_history():
            with as_module(MODULE):
                return self.acts.kernel_get_activity_atomic(agent).meta.has(AREA_LOCAL, HISTORY_KEY)

        self.register_tool('waiting', waiting)
        path = 'metrics.generation_speed'
        agent = self.agent()
        idle = await self.get_one(agent, path, RU)
        self.assertTrue(idle['readonly'])
        self.assertEqual(idle['viewer_data']['points'], [])
        self.add(agent, 'answer')
        self.assertTrue(await self.wait_for(has_history, 4.0))
        live = await self.get_one(agent, path, RU)
        self.assertEqual(live['viewer_data']['status'], 'receiving')
        self.assertEqual(live['viewer_data']['limit'], 128)
        self.assertIn('Токенов/с', live['value'])
        await self.settle(agent)
        finished = await self.get_one(agent, path, EN)
        self.assertIn('Tokens/s', finished['value'])
        first = finished['viewer_data']['points']
        self.assertEqual(len(first), 2)

        tool = self.launch(agent, 'waiting')
        self.put_slot(agent, tool, tool='waiting')
        self.add(agent, 'continue after the tool')
        self.assertEqual((await self.get_one(agent, path))['viewer_data']['points'], first)
        release_tool.append(True)
        self.assertTrue(await self.wait_for(lambda: len(self.requests) == 2))
        self.assertEqual((await self.get_one(agent, path))['viewer_data']['points'], first)
        await self.settle(agent, answers=2)
        second = (await self.get_one(agent, path))['viewer_data']
        self.assertEqual(second['points'][:2], first)
        self.assertEqual(len(second['points']), 4)
        self.assertEqual(second['boundaries'], [2])

        frame = self.snapshot_i(self.kernel)
        await self.load_world(self.kernel, frame)
        restored = (await self.get_one(agent, path))['viewer_data']
        self.assertEqual(restored, second)
        self.assertIsNotNone((await self.set(agent, {path: 'x'}))[path])
        self.assertIsNotNone((await self.set(agent, reset=(path,)))[path])
