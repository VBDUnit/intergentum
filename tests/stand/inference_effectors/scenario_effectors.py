# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сценарии модуля инференсных эффекторов (арх `inference_effectors`) с настоящим модулем инференса на дамми-провайдере:
служебная комната с одним агентом без роли и прав, промпт и чанки одной операцией, ответ — по публичному событию
инференса, комната снесена; переспросы анализатора в той же ленте; пауза и отказы — ошибка сразу, без модели;
срок ответа; `same_as_target`; сироты после загрузки снимка.

Файл не называется `test_*`: его запускает отдельным интерпретатором обёртка `test_effectors_stand.py` — копии пакетов
модулей в процессе тестов одни, стенд инференса уже занял свою.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import importlib
import json
import os
import unittest

from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL
from kernel.multimodal import EffectorExecutionError
from tests._support import world
from tests.base import ROOT
from tests.stand.inference import _support as inference_stand
from tests.stand.inference._support import InferenceStandCase, as_module

MODULE = 'inference_effectors'
TABLE = {'inference': {'critical': True}, MODULE: {'critical': True}}
CONVERTER = 'converter_any_llm'
ANALYZER = 'analyzer_any_llm_judge'
COMPRESS = 'compress'
SECONDS = 20.0
_COPIED = []


def _module_set():
    folder = inference_stand.module_set()
    if not _COPIED:
        for name in (MODULE, COMPRESS):
            world.copy_tree(os.path.join(ROOT, 'modules', name), os.path.join(folder, name),
                            ignore=world.ignore_patterns('__pycache__', 'tests'))
        with open(_settings_path(), encoding='utf-8') as stream:
            _COPIED.append(stream.read())
    return folder


def _settings_path():
    return os.path.join(inference_stand.module_set(), MODULE, 'settings.toml')


class EffectorsCase(InferenceStandCase):
    SETTINGS_TAIL = '[models.dummy-model]\ncontext_window = 128000\nmax_output = 32000'
    #: Замены в настройках копии модуля эффекторов: «строка → строка» (читаются в `init`).
    EFFECTOR_SETTINGS = {}
    #: Таблица загрузки модулей класса.
    TABLE = TABLE

    async def asyncSetUp(self):
        _module_set()
        text = _COPIED[0]
        for old, new in self.EFFECTOR_SETTINGS.items():
            self.assertIn(old, text)
            text = text.replace(old, new)
        with open(_settings_path(), 'w', encoding='utf-8') as stream:
            stream.write(text)
        await super().asyncSetUp()
        self.addAsyncCleanup(self.kernel.kernel_shutdown_async, 0)
        self.rooms = []
        self.subscribe(self.kernel, 'after_kernel_create_agent_room_atomic', self.rooms.append, module='rooms')

    def load_modules(self):
        self.kernel.modules.kernel_load_modules_non_atomic(_module_set(), self.TABLE)

    async def invoke(self, name, chunks, **parameters):
        with as_module('tester'):
            effector = self.kernel.multimodal.kernel_get_effector_atomic(name)
            return await effector.invoke_async(list(chunks), {'system_prompt': 'Compress the text.', **parameters})

    def text_of_request(self, index=-1):
        return json.dumps(self.request(index), ensure_ascii=False)

    def assert_rooms_gone(self):
        exists = self.acts.kernel_activity_exists_atomic
        served = [payload.activity_id for payload in self.rooms if payload.activity_id != self.room_id]
        self.assertTrue(served, 'служебная комната была')
        self.assertFalse(any(exists(room_id) for room_id in served), 'служебные комнаты снесены')

    def codes(self, severities=('WARNING', 'ERROR', 'CRITICAL')):
        """Коды оповещений WARNING+; доклад ядра об ошибке исполнения эффектора (`errors.reported`) — штатный след
        каждого отказа вызова, его проверяют тесты отказов отдельно."""
        return [notice.code for notice in self.kernel.notifications.ring_snapshot()
                if notice.severity in severities and notice.code != 'errors.reported']


class LoadTest(EffectorsCase):
    async def test_two_effectors_registered_universal_and_not_routable(self):
        multimodal = self.kernel.multimodal
        for name in (CONVERTER, ANALYZER):
            effector = multimodal.kernel_get_effector_atomic(name)
            self.assertFalse(effector.routable)
            self.assertEqual(effector.universality, 'universal_binary_and_text')
        self.assertEqual(multimodal.kernel_get_effector_atomic(CONVERTER).output_types, ('text/plain',))
        self.assertEqual(multimodal.kernel_get_effector_atomic(CONVERTER).pairs, ())
        self.assertEqual(self.codes(), [])

    async def test_unload_leaves_nothing_behind(self):
        await self.invoke(CONVERTER, [TextChunk('x')])
        await self.kernel.kernel_shutdown_async(0)
        self.assertFalse(self.kernel.multimodal.kernel_effector_exists_atomic(CONVERTER))
        self.assertNotIn('modules.registration_auto_removed', self.codes())
        self.assertEqual(self.codes(), [])


class ConverterTest(EffectorsCase):
    SCRIPT = ([{'content': 'the short version'}],)

    async def test_answer_is_a_text_chunk_and_the_room_is_gone(self):
        result = await self.invoke(CONVERTER, [TextChunk('a very long text')])
        self.assertEqual((result.text, result.type_hint), ('the short version', 'text/plain'))
        request = self.request()
        self.assertIn('Compress the text.', request['system'], 'промпт — в системной части запроса')
        self.assertIn('a very long text', self.text_of_request())
        self.assertEqual(request.get('tools') or [], [], 'агенту служебной комнаты — ни одного тула')
        self.assertNotIn('From:', self.text_of_request(), 'вход — задание, а не реплика собеседника (ТЗ 04.11 §6)')
        self.assertEqual(len(self.requests), 1)
        self.assertTrue(await self.wait_for(lambda: not any(
            self.acts.kernel_activity_exists_atomic(p.activity_id) for p in self.rooms
            if p.activity_id != self.room_id), SECONDS))
        self.assert_rooms_gone()
        self.assertEqual(self.codes(), [])

    async def test_room_is_marked_service_at_creation(self):
        from kernel.entities.meta import AREA_SEMILOCAL
        marks = []

        def keep(payload):
            if payload.activity_id != self.room_id:
                room = self.acts.kernel_find_activity_atomic(payload.activity_id)
                marks.append({name: room.meta.try_get(area, name)[1]
                              for area, name in ((AREA_GLOBAL, 'service_room'), (AREA_SEMILOCAL, 'effector_service'))})
        self.subscribe(self.kernel, 'after_kernel_create_agent_room_atomic', keep, module='marks')
        await self.invoke(CONVERTER, [TextChunk('x')])
        self.assertEqual(len(marks), 1)
        self.assertIs(marks[0].get('service_room'), True)
        self.assertIs(marks[0].get('effector_service'), True)

    async def test_many_chunks_go_in_one_request_in_order(self):
        chunks = [TextChunk(f'part-{index:02d}') for index in range(20)]
        await self.invoke(CONVERTER, chunks)
        text = self.text_of_request()
        positions = [text.index(f'part-{index:02d}') for index in range(20)]
        self.assertEqual(positions, sorted(positions), 'чанки в запросе — по порядку входа')
        self.assertEqual(len(self.requests), 1, 'одна генерация: все сообщения легли разом')

    async def test_guarded_converter_transmits_input_and_uses_model_budget(self):
        text = 'START ' + ('word ' * 30000) + ' END'
        result = await self.invoke(CONVERTER, [TextChunk(text)], fit_context_window=True)
        self.assertEqual(result.text, 'the short version')
        self.assertIn(text, self.text_of_request())
        self.assertEqual(self.request()['max_tokens'], 32000)

    async def test_guarded_converter_honors_an_explicit_budget(self):
        await self.invoke(CONVERTER, [TextChunk('Input')], fit_context_window=True,
                          model_selector={'max_tokens_per_answer': 9000})
        self.assertEqual(self.request()['max_tokens'], 9000)

    async def test_guarded_converter_counts_the_assembled_prompt_and_content(self):
        await self.invoke(CONVERTER, [TextChunk('word ' * 90000)], fit_context_window=True,
                          system_prompt='instructions ' * 4000)
        request = self.request()
        parts = (request['system'], *(item['content'] for item in request['messages']))
        with as_module('tester'):
            count = sum(self.kernel.multimodal.kernel_get_chunk_tokens_non_atomic(TextChunk(part), upper_bound=True)
                        for part in parts)
        remainder = 128000 - count - 512 - 8 * len(request['messages'])
        self.assertGreater(remainder, 0)
        self.assertLess(remainder, 32000)
        self.assertEqual(request['max_tokens'], remainder)

    async def test_guarded_converter_refuses_oversized_single_input(self):
        text = 'START ' + ('word ' * 170000) + ' END'
        with self.assertRaises(EffectorExecutionError) as error:
            await self.invoke(CONVERTER, [TextChunk(text)], fit_context_window=True)
        self.assertEqual(error.exception.reason, 'context_window')
        self.assertEqual(self.requests, [])
        self.assert_rooms_gone()

    async def test_guarded_converter_does_not_send_overflowing_batch(self):
        chunks = [TextChunk('word ' * 85000) for _ in range(2)]
        with self.assertRaises(EffectorExecutionError):
            await self.invoke(CONVERTER, chunks, fit_context_window=True)
        self.assertEqual(self.requests, [])
        self.assert_rooms_gone()

    async def test_empty_prompt_is_refused_without_a_room(self):
        with self.assertRaises(EffectorExecutionError):
            await self.invoke(CONVERTER, [TextChunk('x')], system_prompt='  ')
        self.assertEqual(len(self.requests), 0)
        self.assertEqual([p for p in self.rooms if p.activity_id != self.room_id], [])


class ConverterEmptyAnswerTest(EffectorsCase):
    SCRIPT = ([{'content': ''}],)

    async def test_empty_answer_is_an_error(self):
        with self.assertRaises(EffectorExecutionError) as caught:
            await self.invoke(CONVERTER, [TextChunk('x')])
        self.assertIn('пусто', str(caught.exception))
        self.assert_rooms_gone()


class JudgeOneNumberTest(EffectorsCase):
    SCRIPT = ([{'content': 'Importance: 42.'}],)

    async def test_one_number_is_the_value(self):
        self.assertEqual(await self.invoke(ANALYZER, [TextChunk('x')]), {'value': 42})
        self.assertEqual(len(self.requests), 1)
        self.assert_rooms_gone()


class JudgeReaskTest(EffectorsCase):
    SCRIPT = ([{'content': 'maybe 80, or 100'}], [{'content': 'nothing to say'}], [{'content': '7,5'}])

    async def test_reasks_in_the_same_feed_until_one_number(self):
        self.assertEqual(await self.invoke(ANALYZER, [TextChunk('x')]), {'value': 7.5})
        self.assertEqual(len(self.requests), 3)
        last = self.text_of_request()
        self.assertIn('maybe 80, or 100', last, 'переспрос — в той же ленте: прошлые ответы видны')
        self.assertIn('80, 100', last, 'переспрос «какое из них» перечисляет найденные числа')
        self.assertNotIn('From:', last, 'переспрос — тоже задание, не реплика собеседника (ТЗ 04.11 §6)')
        self.assert_rooms_gone()
        self.assertEqual(self.codes(), [])


class JudgeExhaustedTest(EffectorsCase):
    SCRIPT = ([{'content': 'no idea at all'}],)
    EFFECTOR_SETTINGS = {'max_reasks = 3': 'max_reasks = 2'}

    async def test_no_number_after_all_reasks_is_an_error_and_a_warning(self):
        with self.assertRaises(EffectorExecutionError):
            await self.invoke(ANALYZER, [TextChunk('x')])
        self.assertEqual(len(self.requests), 3, 'первый вопрос и два переспроса')
        self.assertEqual(self.codes(), ['inference_effectors.reasks_exhausted'])
        self.assert_rooms_gone()


class RefusalsTest(EffectorsCase):
    async def test_call_made_on_pause_waits_for_resume(self):
        """Шаги эффекторов на паузе замирают на границе шага (ядро 043): вызов, сделанный на паузе, не создаёт комнату
        и не зовёт модель до снятия паузы, потом отвечает."""
        import asyncio
        self.kernel.globals.kernel_pause_world_atomic()
        try:
            task = asyncio.ensure_future(self.invoke(CONVERTER, [TextChunk('x')]))
            await self.quiet(0.5)
            self.assertFalse(task.done())
            self.assertEqual(len(self.requests), 0, 'модель не звали')
            self.assertEqual([p for p in self.rooms if p.activity_id != self.room_id], [], 'комнаты нет')
        finally:
            self.kernel.globals.kernel_resume_world_atomic()
        self.assertEqual((await asyncio.wait_for(task, SECONDS)).text, 'ok')
        self.assert_rooms_gone()

    async def test_bad_model_selector_refuses_and_the_room_is_gone(self):
        with self.assertRaises(EffectorExecutionError):
            await self.invoke(CONVERTER, [TextChunk('x')], model_selector={'no_such_regulation': 1})
        self.assertEqual(len(self.requests), 0)
        self.assert_rooms_gone()


class TimeoutTest(EffectorsCase):
    SCRIPT = ([{'stall': 30}, {'content': 'late'}],)
    EFFECTOR_SETTINGS = {'answer_timeout_sec = 300': 'answer_timeout_sec = 1'}

    async def test_no_answer_in_time_is_an_error_and_the_room_is_gone(self):
        with self.assertRaises(EffectorExecutionError) as caught:
            await self.invoke(CONVERTER, [TextChunk('x')])
        self.assertIn('не ответила', str(caught.exception))
        self.assert_rooms_gone()


class SameAsTargetTest(EffectorsCase):
    async def test_model_of_the_target_agent(self):
        target = self.agent(adjust={'target_model': 'target-model'})
        await self.invoke(CONVERTER, [TextChunk('x')], model_selector='same_as_target',
                          target_activity_id=target.value)
        self.assertEqual(self.requests[-1][3], 'target-model', 'модель цели')

    async def test_no_target_means_inference_default(self):
        await self.invoke(CONVERTER, [TextChunk('x')], model_selector='same_as_target')
        self.assertEqual(self.requests[-1][3], 'dummy-model')


class OrphansTest(EffectorsCase):
    async def test_restored_service_room_is_dropped_after_load(self):
        from kernel.entities.activity import AgentActivityParams
        from kernel.entities.meta import AREA_SEMILOCAL
        ctx = importlib.import_module(f'modules.{MODULE}.state').CTX
        orphan = ctx.kernel_create_agent_room_atomic(None, AgentActivityParams(), 'local',
                                                     ((AREA_GLOBAL, 'service_room', True),
                                                      (AREA_SEMILOCAL, 'effector_service', True)))
        other = ctx.kernel_create_agent_room_atomic(None, AgentActivityParams(), 'local',
                                                    ((AREA_GLOBAL, 'service_room', True),))
        frame = self.snapshot_i(self.kernel)
        await self.load_world(self.kernel, frame)
        exists = self.acts.kernel_activity_exists_atomic
        self.assertTrue(await self.wait_for(lambda: not exists(orphan), SECONDS), 'сирота снесена')
        self.assertTrue(exists(other), 'чужая служебная комната цела')
        infos = [n.code for n in self.kernel.notifications.ring_snapshot()]
        self.assertEqual(infos.count('inference_effectors.orphan_dropped'), 1)


class StockCompressionTest(EffectorsCase):
    SCRIPT = ([{'content': 'The short version'}],)
    TABLE = {**TABLE, COMPRESS: {'critical': True}}

    async def test_texts_above_the_old_batch_limit_reach_the_model_together(self):
        api = importlib.import_module(f'modules.{COMPRESS}.public.api')
        first = TextChunk('FIRST ' + ('word ' * 30000))
        second = TextChunk('SECOND ' + ('word ' * 10000) + ' END')
        with as_module('tester'):
            second.meta.set(AREA_GLOBAL, 'result_prompt', 'Keep the point')
        out, report = await api.compress_messages((Message((first,)), Message((second,))))
        self.assertTrue(report['success'], report)
        self.assertEqual(out[0].chunks_non_atomic()[0].text, 'The short version')
        self.assertEqual(len(self.requests), 1)
        request = self.text_of_request()
        positions = [request.index(text) for text in ('FIRST', 'Keep the point', 'SECOND', ' END')]
        self.assertEqual(positions, sorted(positions))
        _name, _before, limit = report['metrics_before'][0]
        self.assertIn(f'within {limit} tokens', self.request()['system'])
        self.assertNotIn('compress.missing_entity', self.codes())
        self.assert_rooms_gone()


class StockOverflowTest(EffectorsCase):
    SETTINGS_TAIL = '[models.dummy-model]\ncontext_window = 65536\nmax_output = 32000'
    SCRIPT = ([{'content': 'Digest'}],)
    TABLE = {**TABLE, COMPRESS: {'critical': True}}

    async def test_stock_policy_splits_overflow_once_at_message_boundaries(self):
        api = importlib.import_module(f'modules.{COMPRESS}.public.api')
        messages = tuple(Message((TextChunk(f'{label} ' + ('word ' * 38000)),)) for label in ('FIRST', 'SECOND'))
        out, report = await api.compress_messages(messages)
        self.assertTrue(report['success'], report)
        self.assertEqual([message.chunks_non_atomic()[0].text for message in out], ['Digest', 'Digest'])
        self.assertEqual(len(self.requests), 2)
        self.assertEqual(len(self.rooms), 3, 'одна проверка полной пачки и две отправки')
        self.assertIn('FIRST', self.text_of_request(0))
        self.assertNotIn('SECOND', self.text_of_request(0))
        self.assertIn('SECOND', self.text_of_request(1))
        self.assertNotIn('FIRST', self.text_of_request(1))
        _name, _before, limit = report['metrics_before'][0]
        self.assertIn(f'within {limit // 2} tokens', self.request(0)['system'])
        self.assertIn(f'within {limit - limit // 2} tokens', self.request(1)['system'])
        self.assert_rooms_gone()


class GuardedOutputLimitTest(EffectorsCase):
    SCRIPT = ([{'content': 'Partial digest'}, {'finish': 'length'}],)

    async def test_partial_response_is_rejected_and_room_is_removed(self):
        with self.assertRaises(EffectorExecutionError) as error:
            await self.invoke(CONVERTER, [TextChunk('Input')], fit_context_window=True)
        self.assertEqual(error.exception.reason, 'output_limit_reached')
        self.assertEqual(len(self.requests), 1)
        self.assert_rooms_gone()


class UnknownWindowTest(EffectorsCase):
    SETTINGS_TAIL = ''

    async def test_unconfigured_window_has_its_own_refusal(self):
        with self.assertRaises(EffectorExecutionError) as error:
            await self.invoke(CONVERTER, [TextChunk('Input')], fit_context_window=True)
        self.assertEqual(error.exception.reason, 'context_window_unknown')
        self.assertEqual(self.requests, [])
        self.assert_rooms_gone()


class CompressFromToolTest(EffectorsCase):
    """Сквозной: «Сжать контекст» — тул `compress_context`, т. е. сжатие из тела тула. Служебная комната LLM-шага —
    ничья, а ядро разрешает такую только коду модуля, не телу тула: машину ставит раздатчик модуля сжатия (решение
    владельца 02.11). Прежде тул падал на первом LLM-шаге (`ActivityParamsError`), до модели запрос не доходил."""
    SCRIPT = ([{'content': '## Point\nthe short version'}],)
    TABLE = {**TABLE, COMPRESS: {'critical': True}}

    async def test_tool_reaches_the_model_and_compresses(self):
        self.add(self.root, 'word ' * 30000)
        tool = self.launch(self.root, 'compress_context', (('target_activity_id', self.root.value),))
        self.assertTrue(await self.wait_for(lambda: not self.acts.kernel_activity_exists_atomic(tool), SECONDS),
                        'тул сжатия закончил')
        self.assertGreaterEqual(len(self.requests), 1, 'запрос дошёл до модели')
        self.assertTrue(any('the short version' in self.text_of(message) for message in self.feed(self.root)),
                        'лента сжата выжимкой модели')
        notices = self.kernel.notifications.ring_snapshot()
        self.assertFalse([n for n in notices if n.code == 'errors.reported'], 'без ошибок исполнения')
        self.assert_rooms_gone()

    async def test_marked_tool_answer_is_compressed_by_the_model(self):
        """Сжатие ответа тула по пометке `compress.result_prompt` — обёртка над телом тула, тоже из тела тула."""
        async def body(**kwargs):
            return 'word ' * 30000
        self.register_tool('search_big', body, meta=(('compress.result_prompt', 'Keep the point'),))
        tool = self.launch(self.root, 'search_big')
        self.assertTrue(await self.wait_for(lambda: not self.acts.kernel_activity_exists_atomic(tool), SECONDS))
        self.assertGreaterEqual(len(self.requests), 1, 'запрос дошёл до модели')
        notices = self.kernel.notifications.ring_snapshot()
        self.assertFalse([n for n in notices if n.code == 'errors.reported'], 'без ошибок исполнения')
        self.assert_rooms_gone()

if __name__ == '__main__':
    unittest.main()
