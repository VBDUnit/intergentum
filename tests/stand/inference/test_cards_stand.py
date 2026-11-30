# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Карточная база моделей: рекомендованная выборка производителя (арх инференса §4.1, §7.1а, §8, §13; ТЗ 2.2в §2).

Слои базы параметра выборки: регулировка агента → `[providers.*].sampling` → запись оператора `[models.<имя>]` →
общая настройка локальных провайдеров → карточка (первая подошедшая) → не передаётся. Надбавка — поверх действующего
значения, кламп — результата."""
import os
import tempfile
import tomllib

from kernel.modules.errors import ModuleLoadError
from tests._support.module_packages import load_modules
from tests.stand.inference._support import (InferenceStandCase, MODULE, SOURCE_DIR, TESTER, as_module, module_set,
                                            toml_value)

FAST = {('generation', 'retry_backoff_sec'): 0.01}
GENERAL = {'match': ['standcard*'], 'source': 'https://example.org/standcard',
           'sampling': {'temperature': 0.55, 'top_k': 23}}
CODER = {'match': ['standcard-coder*'], 'source': 'https://example.org/standcard-coder',
         'sampling': {'temperature': 0.3, 'top_p': 0.6, 'min_p': 0.05}}
#: Частное выше общего: порядок дописывания в конец встроенной базы.
CARDS = (CODER, GENERAL)
_FOLDER = tempfile.mkdtemp(prefix='fmaos-cards-')


def _user_file(name, *cards):
    """Пользовательский файл карточек во временной папке теста → абсолютный путь."""
    path = os.path.join(_FOLDER, name)
    lines = []
    for card in cards:
        lines.append('[[cards]]')
        lines += [f'{key} = {toml_value(value)}' for key, value in card.items()]
        lines.append('')
    with open(path, 'w', encoding='utf-8') as stream:
        stream.write('\n'.join(lines))
    return path


class CardsStandCase(InferenceStandCase):
    OVERRIDES = FAST
    CARDS = CARDS

    def effective(self, agent):
        with as_module(TESTER):
            return self.kernel.modules.kernel_call_module_function_non_atomic(MODULE, 'inference_get_effective', agent)

    async def generate(self, agent, text='hi', answers=1):
        self.add(agent, text)
        await self.settle(agent, answers)
        return self.request()


class CardOnlyTest(CardsStandCase):
    MODEL = 'StandCard-Base-7B'                         # регистр имени не важен
    CURRENT = '''
default_provider = "cloud_test"

[providers.cloud_test]
family = "DUMMY"
dialect = "dummy"
placement = "cloud"
default_model = "StandCard-Base-7B"
token = "stand-token"
extra = { mode = "script" }
'''

    async def test_the_cloud_provider_still_uses_its_model_card(self):
        request = await self.generate(self.agent(adjust={'provider': 'cloud_test'}))
        self.assertEqual(request['sampling'], {'temperature': 0.55, 'top_k': 23})

    async def test_sources_are_card_and_none(self):
        effective = self.effective(self.agent(adjust={'provider': 'cloud_test'}))
        self.assertEqual(effective['sampling.temperature'], (0.55, 'card'))
        self.assertEqual(effective['sampling.top_p'], (None, 'none'), 'нет в карточке — не передаётся')


class NoCardTest(CardsStandCase):
    SETTINGS_TAIL = '''
[providers.generic_test]
family = "DUMMY"
dialect = "generic"
placement = "local"
default_model = "generic-model"
extra = { mode = "script" }
'''

    async def test_an_unknown_local_model_gets_the_shared_defaults(self):
        request = await self.generate(self.agent())
        self.assertEqual(request['sampling'], {'temperature': 1.0, 'top_k': 20})

    async def test_top_k_is_not_sent_automatically_to_an_unconfirmed_dialect(self):
        request = await self.generate(self.agent(adjust={'provider': 'generic_test'}))
        self.assertEqual(request['sampling'], {'temperature': 1.0})

    async def test_gui_shows_the_local_default_as_the_base(self):
        with as_module('gui'):
            top_k = await self.kernel.modules.kernel_call_module_function_async(
                MODULE, 'gui_activity_setting_get', self.agent(), 'inference', 'sampling.top_k', {'language': 'ru'})
        self.assertEqual((top_k['value'], top_k['source'], top_k['base']), (20, 'base', 20))


class LayersTest(CardsStandCase):
    MODEL = 'standcard-coder-7b'
    PROVIDER = 'sampling = { temperature = 0.7 }'
    SETTINGS_TAIL = '[models."standcard-coder-7b"]\nsampling = { temperature = 0.4, top_p = 0.5, top_k = 32 }\n'

    async def test_provider_beats_model_beats_card(self):
        request = await self.generate(self.agent())
        self.assertEqual(request['sampling']['temperature'], 0.7, 'провайдер — явный выбор оператора')
        self.assertEqual(request['sampling']['top_p'], 0.5, 'запись оператора про модель бьёт карточку')
        self.assertEqual(request['sampling']['min_p'], 0.05, 'карточка')
        self.assertEqual(request['sampling']['top_k'], 32, 'запись оператора про модель бьёт общую настройку')

    async def test_a_regulation_beats_all_and_a_delta_rides_on_the_card(self):
        agent = self.agent(adjust={'sampling.top_p': 0.9, 'sampling.top_k': 12, 'sampling.min_p_delta': 0.1})
        request = await self.generate(agent)
        self.assertEqual(request['sampling']['top_p'], 0.9)
        self.assertEqual(request['sampling']['top_k'], 12)
        self.assertAlmostEqual(request['sampling']['min_p'], 0.15, msg='надбавка поверх значения карточки')

    async def test_sources_of_every_layer(self):
        effective = self.effective(self.agent())
        self.assertEqual(effective['sampling.temperature'], (0.7, 'provider'))
        self.assertEqual(effective['sampling.top_p'], (0.5, 'model'))
        self.assertEqual(effective['sampling.min_p'], (0.05, 'card'))
        self.assertEqual(effective['sampling.top_k'], (32, 'model'))

    async def test_gui_shows_the_card_as_the_base(self):
        agent = self.agent()
        with as_module('gui'):
            min_p = await self.kernel.modules.kernel_call_module_function_async(
                MODULE, 'gui_activity_setting_get', agent, 'inference', 'sampling.min_p',
                {'language': 'ru', 'gui': 'gui', 'user': None, 'session': None, 'frontend': None, 'operator': {}})
        self.assertEqual((min_p['value'], min_p['source'], min_p['base']), (0.05, 'base', 0.05))


class UserFileTest(CardsStandCase):
    MODEL = 'standcard-coder-7b'
    OVERRIDES = {**FAST, ('knowledge', 'card_files'): [_user_file(
        'user.toml', {'match': ['standcard-coder*'], 'source': 'https://example.org/mine',
                      'sampling': {'min_p': 0.09}})]}

    async def test_a_user_file_stands_before_the_builtin_base(self):
        request = await self.generate(self.agent())
        self.assertEqual(request['sampling'], {'temperature': 1.0, 'top_k': 20, 'min_p': 0.09})


class BrokenCardTest(CardsStandCase):
    """Битая карточка — модуль не грузится (ядро в процессе одно, загрузка — одна на ядро: случай — тест)."""

    def load_modules(self):
        pass                                             # загрузка — в самом тесте, с битой карточкой

    def assert_broken(self, name, card):
        self.write_settings(self.SCRIPT, overrides={**FAST, ('knowledge', 'card_files'): [_user_file(name, card)]})
        with self.assertRaises((ModuleLoadError, ValueError), msg=card) as caught:   # строгий режим стенда — как есть
            load_modules(self.kernel, module_set(), {MODULE: {'critical': True}})
        self.assertIn(name, str(caught.exception), 'причина называет файл карточки')

    async def test_a_value_out_of_range(self):
        self.assert_broken('range.toml', {'match': ['x*'], 'source': 'https://example.org/x', 'sampling': {'min_p': 5.0}})

    async def test_no_source(self):
        self.assert_broken('source.toml', {'match': ['x*'], 'sampling': {'min_p': 0.1}})

    async def test_an_unknown_parameter(self):
        self.assert_broken('parameter.toml', {'match': ['x*'], 'source': 'https://example.org/x',
                                              'sampling': {'no_such': 0.1}})

    async def test_an_unknown_field(self):
        self.assert_broken('field.toml', {'match': ['x*'], 'source': 'https://example.org/x', 'colour': 'red'})

    async def test_an_empty_match(self):
        self.assert_broken('match.toml', {'match': [], 'source': 'https://example.org/x'})


class BuiltinBaseTest(CardsStandCase):
    def test_every_builtin_card_has_a_source_and_values_in_range(self):
        with open(os.path.join(SOURCE_DIR, 'data', 'models.toml'), 'rb') as stream:
            cards = tomllib.load(stream)['cards']
        with open(os.path.join(SOURCE_DIR, 'data', 'sampling.toml'), 'rb') as stream:
            ranges = tomllib.load(stream)
        self.assertTrue(cards, 'база не пуста')
        for index, card in enumerate(cards):
            self.assertTrue(card['source'].startswith('https://'), index)
            self.assertTrue(card['match'], index)
            for pattern in card['match']:
                self.assertEqual(pattern, pattern.lower(), index)
            for name, value in card.get('sampling', {}).items():
                self.assertIn(name, ranges, index)
                self.assertTrue(ranges[name]['min'] <= value <= ranges[name]['max'], (index, name))


class BuiltinMatchTest(CardsStandCase):
    def test_explicit_live_modalities_win_over_builtin_vision_card(self):
        from modules.inference import state
        from modules.inference.providers.knowledge import model_info
        from modules.inference.providers.families.catalogs import ModelFacts

        def info(name, live=None):
            return model_info(state.SETTINGS, state.DIALECTS['openai'], name, state.CARDS, live)

        self.assertIn('image', info('gpt-4o').modalities)
        self.assertEqual(info('gpt-4o').modalities_source, 'card')
        self.assertEqual(info('gpt-4o', ModelFacts('gpt-4o', modalities=('text',))).modalities, ('text',))
        self.assertEqual(info('unknown-model').modalities_source, '')

    MODEL = 'Qwen/Qwen3-Coder-30B-A3B-Instruct'      # так модель называют поставщики (LM Studio, OpenRouter)

    async def test_local_defaults_override_two_parameters_of_the_builtin_card(self):
        effective = self.effective(self.agent())
        self.assertEqual(effective['sampling.repetition_penalty'], (1.05, 'card'), 'частная карточка Qwen3-Coder')
        self.assertEqual(effective['sampling.temperature'], (1.0, 'local_default'))
        self.assertEqual(effective['sampling.top_k'], (20, 'local_default'))
