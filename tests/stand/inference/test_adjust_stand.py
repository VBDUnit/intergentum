# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Индивидуальные настройки агента — регулировки инференса в ленте (концепт инференса «Индивидуальные настройки агента
— регулировки в ленте», арх §7.1а, §8, §13, §15; канон v26.57–v26.59; ТЗ 2.2б §2).

Регулировка — сообщение с меткой `inference.adjust` и словарём `inference.adjust.values`; текст — проза по шаблону.
Пишет только инференс (`inference_adjust` / `inference_reset`); действующее — ближайшая снизу вверх, наследуемые — по
родословной в пределах комнаты; надбавка затухает вычислением; мету агента для настроек модуль не читает."""
from kernel.entities.activity import AgentActivityParams
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL, AREA_SEMILOCAL
from kernel.notifications import SEVERITY_WARNING
from tests.stand.inference._support import InferenceStandCase, MODULE, TESTER, as_activity, as_module

FAST = {('generation', 'retry_backoff_sec'): 0.01}


class AdjustStandCase(InferenceStandCase):
    OVERRIDES = FAST

    def adjust(self, agent, changes):
        with as_module(TESTER):
            return self.kernel.modules.kernel_call_module_function_atomic(MODULE, 'inference_adjust', agent, changes)

    def reset(self, agent, names, mode):
        with as_module(TESTER):
            return self.kernel.modules.kernel_call_module_function_atomic(MODULE, 'inference_reset', agent, names, mode)

    def effective(self, agent):
        with as_module(TESTER):
            return self.kernel.modules.kernel_call_module_function_non_atomic(MODULE, 'inference_get_effective', agent)

    def regulations(self, agent):
        return [m for m in self.feed(agent) if self.meta_of(m).get('inference.adjust') is True]

    async def generate(self, agent, text='hi', answers=1):
        self.add(agent, text)
        await self.settle(agent, answers)
        return self.request()


class EmptyFeedTest(AdjustStandCase):
    async def test_nothing_in_the_feed_means_module_settings(self):
        agent = self.agent()
        effective = self.effective(agent)
        self.assertEqual(effective['max_tokens_per_answer'], (None, 'none'))
        self.assertEqual(self.regulations(agent), [])


class WriteTest(AdjustStandCase):
    async def test_a_regulation_lands_at_the_end_with_marks_and_prose(self):
        agent = self.agent()
        self.add(agent, 'hello')
        await self.settle(agent)
        before = len(self.requests)
        message_id = self.adjust(agent, {'max_tokens_per_answer': 905})
        await self.quiet()
        self.assertEqual(len(self.requests), before, 'регулировка генерацию не запускает')
        message = self.feed(agent)[-1]
        self.assertEqual(message.id, message_id, 'в конце ленты')
        meta = self.meta_of(message)
        self.assertEqual(meta['inference.adjust.values'], {'max_tokens_per_answer': 905})
        self.assertIs(meta['no_forward'], True)
        self.assertEqual(meta['compress.disable'], 1)
        self.assertIn('905', self.text_of(message), 'проза несёт значение')
        self.assertEqual(self.effective(agent)['max_tokens_per_answer'], (905, 'agent'))

    async def test_a_bad_value_writes_nothing(self):
        agent = self.agent()
        for changes in ({'max_tokens_per_answer': 0}, {'no_such': 1}, {'sampling.no_such': 1.0}):
            with self.assertRaises(ValueError, msg=changes):
                self.adjust(agent, changes)
        self.assertEqual(self.regulations(agent), [])


class LatestWinsTest(AdjustStandCase):
    async def test_the_nearest_from_below_wins_and_history_stays(self):
        agent = self.agent()
        self.adjust(agent, {'max_tokens_per_answer': 192})
        self.adjust(agent, {'max_tokens_per_answer': 905})
        self.assertEqual(len(self.regulations(agent)), 2, 'старая на месте')
        request = await self.generate(agent)
        self.assertEqual(request['max_tokens'], 905)


class InheritanceTest(AdjustStandCase):
    async def test_inheritable_params_come_from_ancestors_within_the_room(self):
        parent = self.agent()
        self.adjust(parent, {'max_tokens_per_answer': 905, 'economy_level': 2, 'sampling.temperature_delta': 0.3})
        with as_activity(TESTER, parent, self.room_id):
            child = self.agent()
        effective = self.effective(child)
        self.assertEqual(effective['max_tokens_per_answer'], (905, 'ancestor'))
        self.assertEqual(effective['economy_level'], (2, 'ancestor'))
        self.assertNotIn('sampling.temperature_delta', {k for k, v in effective.items() if v[1] != 'none'},
                         'надбавка не наследуется')

    async def test_the_room_is_a_border(self):
        parent = self.agent()
        self.adjust(parent, {'max_tokens_per_answer': 905})
        with as_module(TESTER):
            room = self.acts.kernel_create_agent_room_atomic(parent, AgentActivityParams())
            inner = self.acts.kernel_find_activity_atomic(room).root_id
        self.assertEqual(self.effective(inner)['max_tokens_per_answer'], (None, 'none'))


class DeltaDecayTest(AdjustStandCase):
    PROVIDER = 'sampling = { temperature = 0.5 }'
    OVERRIDES = {**FAST, ('sampling', 'delta_decay'): 0.5}

    async def test_the_boost_fades_by_answers_below_it(self):
        agent = self.agent()
        self.adjust(agent, {'sampling.temperature_delta': 0.4})
        first = await self.generate(agent, 'one')
        self.assertAlmostEqual(first['sampling']['temperature'], 0.9)
        second = await self.generate(agent, 'two', answers=2)
        self.assertAlmostEqual(second['sampling']['temperature'], 0.7, msg='один ответ ниже — ×0.5')
        with as_module(TESTER):
            activity = self.acts.kernel_get_activity_atomic(agent)
        self.assertEqual([key.name for key in activity.meta.keys() if 'sampling' in key.name], [],
                         'в мету агента ничего не пишется')


class EditTest(AdjustStandCase):
    def edit(self, agent, message_id, text):
        with as_module(TESTER):
            self.acts.kernel_replace_message_content_atomic(agent, message_id, Message((TextChunk(text),)), 'keep_meta')

    async def test_an_edit_to_another_template_changes_the_value(self):
        agent = self.agent()
        message_id = self.adjust(agent, {'max_tokens_per_answer': 192})
        text = self.text_of(self.feed(agent)[-1])
        self.edit(agent, message_id, text.replace('192', '905'))
        self.assertEqual(self.effective(agent)['max_tokens_per_answer'], (905, 'agent'))

    async def test_garbage_drops_the_mark_and_the_one_above_rules(self):
        agent = self.agent()
        self.adjust(agent, {'max_tokens_per_answer': 192})
        message_id = self.adjust(agent, {'max_tokens_per_answer': 905})
        self.edit(agent, message_id, 'whatever, write as you like')
        self.assertEqual(self.effective(agent)['max_tokens_per_answer'], (192, 'agent'))
        self.assertNotIn('inference.adjust', self.meta_of(self.feed(agent)[-1]))
        broken = self.notifications(self.kernel, 'inference.adjust_broken')
        self.assertEqual([n.severity for n in broken], [SEVERITY_WARNING])


class PlainTextTest(AdjustStandCase):
    async def test_plain_prose_changes_nothing(self):
        agent = self.agent()
        self.add(agent, 'Please answer in at most 905 tokens')
        await self.settle(agent)
        self.assertEqual(self.effective(agent)['max_tokens_per_answer'], (None, 'none'))


class ResetTest(AdjustStandCase):
    async def test_delete_removes_the_parameter(self):
        agent = self.agent()
        self.adjust(agent, {'max_tokens_per_answer': 905, 'economy_level': 2})
        self.reset(agent, ['max_tokens_per_answer'], 'delete')
        self.assertEqual(self.effective(agent)['max_tokens_per_answer'], (None, 'none'))
        self.assertEqual(self.effective(agent)['economy_level'], (2, 'agent'), 'соседний параметр цел')
        self.reset(agent, ['economy_level'], 'delete')
        self.assertEqual(self.regulations(agent), [], 'последний параметр — сообщение удалено')

    async def test_default_pins_the_current_default(self):
        agent = self.agent()
        self.reset(agent, ['economy_level'], 'default')
        value, source = self.effective(agent)['economy_level']
        self.assertEqual(source, 'agent', 'закрепление — явная регулировка')


class GlobalsTest(AdjustStandCase):
    async def test_values_pass_global_substitution(self):
        agent = self.agent()
        with as_module(TESTER):
            self.kernel.globals.kernel_global_set_atomic('my_limit', '905')
        self.adjust(agent, {'max_tokens_per_answer': 1, 'target_model': '{{global.my_limit}}'})
        request = await self.generate(agent)
        self.assertEqual(request['model'], '905', 'подстановка в момент применения')


class OldMetaIgnoredTest(AdjustStandCase):
    async def test_agent_meta_is_not_read(self):
        agent = self.agent(meta=((AREA_GLOBAL, 'inference.max_tokens_per_answer', 905),))
        request = await self.generate(agent)
        self.assertNotIn('max_tokens', request, 'мета агента для настроек не читается')


class InRequestTest(AdjustStandCase):
    async def test_a_regulation_is_a_user_turn_in_place(self):
        agent = self.agent()
        self.add(agent, 'hello')
        await self.settle(agent)
        head = [dict(m) for m in self.request()['messages']]
        self.adjust(agent, {'economy_level': 3})
        request = await self.generate(agent, 'again', answers=2)
        self.assertEqual(request['messages'][:len(head)], head, 'начало запроса то же — кеш промпта цел')
        self.assertEqual(request['messages'][-2]['role'], 'user')


class TellSelfTest(AdjustStandCase):
    OVERRIDES = {**FAST, ('agents', 'tell_self'): True}

    async def test_self_info_once_per_model(self):
        agent = self.agent()
        await self.generate(agent, 'one')
        await self.generate(agent, 'two', answers=2)
        infos = [m for m in self.feed(agent) if self.meta_of(m).get('inference.self_info') is True]
        self.assertEqual(len(infos), 1, 'модель та же — справка одна')
        self.assertIn('dummy-model', self.text_of(infos[0]))
        self.assertIs(self.meta_of(infos[0]).get('no_forward'), True)


class ImprintTest(AdjustStandCase):
    OVERRIDES = {**FAST, ('agents', 'imprint_on_birth'): True}

    async def test_birth_prints_the_effective_parameters(self):
        agent = self.agent()
        regulations = self.regulations(agent)
        self.assertEqual(len(regulations), 1)
        self.assertIn('economy_level', self.meta_of(regulations[0])['inference.adjust.values'])


class GuiTest(AdjustStandCase):
    async def test_gui_set_writes_a_regulation(self):
        agent = self.agent()
        with as_module('gui'):
            out = await self.kernel.modules.kernel_call_module_function_async(
                MODULE, 'gui_activity_settings_set', agent, 'inference', {'limits.max_tokens_per_answer': 905}, (), {})
        self.assertEqual(out, {'limits.max_tokens_per_answer': None})
        self.assertEqual(self.effective(agent)['max_tokens_per_answer'], (905, 'agent'))
        with as_module(TESTER):
            activity = self.acts.kernel_get_activity_atomic(agent)
        self.assertFalse(any(key.name.startswith('inference.max') for key in activity.meta.keys()), 'меты GUI не пишет')


class EconomyAboveLastTextTest(AdjustStandCase):
    """Вердикт 20.10, вопрос 2 (б): уровень выше последнего текста пишется последним текстом; правка, оставившая этот
    текст, уровень не роняет — значение в мете остаётся прежним."""
    edit = EditTest.edit

    async def test_an_edit_keeping_the_last_text_keeps_the_level(self):
        agent = self.agent()
        message_id = self.adjust(agent, {'economy_level': 5, 'max_tokens_per_answer': 192})
        text = self.text_of(self.feed(agent)[-1])
        self.edit(agent, message_id, text.replace('192', '905'))
        effective = self.effective(agent)
        self.assertEqual(effective['economy_level'], (5, 'agent'), 'последний текст — прежний уровень выше него')
        self.assertEqual(effective['max_tokens_per_answer'], (905, 'agent'))

    async def test_an_edit_to_a_lower_text_lowers_it(self):
        agent = self.agent()
        message_id = self.adjust(agent, {'economy_level': 5})
        self.edit(agent, message_id, 'Please write shorter.')
        self.assertEqual(self.effective(agent)['economy_level'], (1, 'agent'))
