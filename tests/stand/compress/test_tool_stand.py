# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""С4 ТЗ `module_compress`: тул `compress_context` (арх §7, решение архитектора 27.10), пункт меню GUI «Сжать
контекст» (арх §7а; договор gui §8) и рестарт тула после снимка."""
import asyncio
import dataclasses

from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL
from kernel.snapshots.settings import LoadParams, MergeRules
from sync.async_floor import AsyncManualResetEvent
from tests.contract.kernel.snapshots._support import _SnapshotsMixin
from tests.stand.compress import samples
from tests.stand.compress._support import CompressStandCase, as_module, code

TEXT = {'assert': 'chunk.is_text_with_length_in_range', 'min': 0, 'max': 2147483647}
BEFORE_DELETE = 'before_kernel_delete_activity_atomic'


class ToolStandCase(CompressStandCase):
    MODULES = ('compress',)

    async def asyncSetUp(self):
        await super().asyncSetUp()
        samples.CALLS.clear()
        samples.GATE.clear()
        samples.GATE['open'] = AsyncManualResetEvent(name='test.compress.gate')
        samples.GATE['open'].set()
        with as_module('tester'):
            self.kernel.multimodal.kernel_register_effector_atomic(samples.gated_llm())
        self.room_id, self.root = self.room(self.kernel)
        self.acts = self.kernel.activities
        self.policy = self.write('policies/tiny.yaml', 'meta: { name: tiny }\ntargets:\n  - chunk_assertion: '
                                 '{ assert: chunk.is_text_with_length_in_range, min: 0, max: 2147483647 }\n'
                                 '    analyzer: analyzer_text_length\n    aggregator: { kind: SUM }\n'
                                 '    target_value: 60\nphases:\n  - max_iterations: 1\n    actions:\n'
                                 '      - kind: MERGE_TO_ONE\n        effector: converter_any_llm\n'
                                 '        chunk_assertion: { assert: chunk.is_text_with_length_in_range, min: 0, '
                                 'max: 2147483647 }\n        batch_limits:\n          - analyzer: analyzer_any_constant\n'
                                 '            parameters: { value: 1 }\n            aggregator: { kind: SUM }\n'
                                 '            overflow_assertion: { assert: num.greater_than, value: 1000 }\n')

    def fill(self, count=4, size=100):
        with as_module('tester'):
            for index in range(count):
                self.acts.kernel_add_message_atomic(self.root, Message((TextChunk(chr(97 + index) * size),)))

    async def call(self, emitter, **arguments):
        """Запустить тул и вернуть его последнее сообщение — ответ (пересылки на стенде нет)."""
        answers = {}
        launched = []

        def grab(payload):
            if launched and payload.activity_id == launched[0]:
                answers['text'] = self.texts(self.kernel, payload.activity_id)[-1]
        self.subscribe(self.kernel, BEFORE_DELETE, grab, module=f'grab-{len(samples.CALLS)}-{id(arguments)}')
        activity = self.launch(self.kernel, emitter, 'compress_context', tuple(arguments.items()))
        launched.append(activity)
        await self.wait_gone(self.kernel, activity)
        return answers.get('text')

    def feed_texts(self):
        return [''.join(chunk.text for chunk in message.chunks_non_atomic())
                for message in self.acts.kernel_get_feed_messages_non_atomic(self.root)]


class ToolTest(ToolStandCase):
    async def test_registered_as_external_with_its_timeout(self):
        info = self.kernel.tools.kernel_get_tool_info_atomic('compress_context')
        self.assertTrue(info.external)
        self.assertEqual(info.default_timeout, 900)

    async def test_agent_compresses_its_own_feed(self):
        self.fill()
        answer = await self.call(self.root, policy='tiny')
        self.assertIn('→', answer)
        self.assertEqual(self.feed_texts(), ['summary of 4 chunk(s)'])

    async def test_target_by_id_and_refusals(self):
        self.fill()
        _other_room, other = self.room(self.kernel)
        answer = await self.call(other, target_activity_id=self.root.value, policy='tiny')
        self.assertIn('→', answer)
        self.assertIn('is not valid', await self.call(other, target_activity_id='чушь'), 'язык системы стенда — en')
        self.assertIn('policy is not usable', await self.call(other, policy='nope'))

    async def test_restart_after_snapshot_compresses_again(self):
        self.fill()

        @dataclasses.dataclass
        class Restored:
            arguments: tuple

        arguments = (('target_activity_id', self.root.value), ('policy', 'tiny'))
        body = code('main').restore_tool_state(self.ctx, Restored(arguments), None, (), None)
        answer = await body()
        self.assertIn('→', answer, 'тело прерванного снимком вызова стартует заново с теми же аргументами')
        self.assertEqual(self.feed_texts(), ['summary of 4 chunk(s)'])


class SecondRunTest(ToolStandCase):
    """ТЗ контракта вызова §4 (трасса yukon: четыре запуска с шагом 5 с — четыре служебные комнаты): пока ленту жмут,
    тул отвечает «сжатие уже идёт» и второго не запускает; решение неделимо со счётчиком идущих."""

    async def test_the_tool_refuses_while_the_same_feed_is_compressed(self):
        self.fill()
        samples.GATE['open'].clear()
        first = asyncio.ensure_future(self.call(self.root, policy='tiny'))
        self.assertTrue(await self.wait_for(lambda: len(samples.CALLS) == 1, 5), 'первое сжатие дошло до модели')
        second = await self.call(self.root, policy='tiny')
        self.assertIn('is already running — a second one is not started', second)
        self.assertEqual(len(samples.CALLS), 1, 'второе не дошло до модели')
        samples.GATE['open'].set()
        self.assertIn('→', await first)
        self.assertFalse(code('state').RUNNING.try_get(self.root)[0], 'после первого — снова можно')

    async def test_the_claim_is_taken_before_any_wait(self):
        """Два вызова подряд, без единого шага цикла между ними: второй уже видит первый."""
        self.fill()
        samples.GATE['open'].clear()
        feed = code('feed')
        first = asyncio.ensure_future(feed.compress_feed(self.root, policy='tiny', exclusive=True))
        await asyncio.sleep(0)
        with self.assertRaises(feed.CompressionRunningError):
            await feed.compress_feed(self.root, policy='tiny', exclusive=True)
        samples.GATE['open'].set()
        await first
        self.assertFalse(code('state').RUNNING.try_get(self.root)[0], 'счётчик вернулся к нулю')


class MenuTest(ToolStandCase):
    async def test_state_only_for_agents_and_disabled_while_short_or_running(self):
        gui = code('public.gui')
        state = await gui.gui_activity_menu_state(self.root, ('compress_context',), {})
        self.assertEqual(state['items']['compress_context']['enabled'], False, 'лента короткая')
        self.fill()
        state = await gui.gui_activity_menu_state(self.root, ('compress_context',), {})
        self.assertEqual(state['items']['compress_context'], {'visible': True, 'enabled': True, 'note': None})
        activity = self.kernel.activities.kernel_get_activity_atomic(self.root)
        code('state').RUNNING.set(self.root, (activity, 1))
        state = await gui.gui_activity_menu_state(self.root, ('compress_context',), {})
        self.assertFalse(state['items']['compress_context']['enabled'])
        code('state').RUNNING.update_or_remove(self.root, lambda found, count: (False, None))
        tool_activity = self.launch(self.kernel, self.root, 'compress_context', (('policy', 'nope'),))
        state = await gui.gui_activity_menu_state(tool_activity, ('compress_context',), {})
        self.assertFalse(state['items']['compress_context']['visible'], 'тулу пункта нет')

    async def test_click_calls_the_tool_for_the_agent(self):
        self.fill()
        calls = []

        class Action:
            async def run_tool_async(inner, tool, arguments):
                calls.append((tool, arguments))
                return {'status': 'done', 'reason': None, 'text': 'ok', 'activity': None}
        error = await code('public.gui').gui_activity_menu_click(self.root, 'compress_context', {}, action=Action())
        self.assertIsNone(error)
        self.assertEqual(calls, [('compress_context', {'target_activity_id': self.root.value})])

    async def test_running_counter_returns_to_zero(self):
        self.fill()
        await code('feed').compress_feed(self.root, policy='tiny')
        self.assertFalse(code('state').RUNNING.try_get(self.root)[0])

    async def test_running_mark_stands_while_the_feed_is_compressed(self):
        """Метка `compress.running` на активности — пока жмут (решение владельца 02.11), снята после."""
        from kernel.entities.meta import AREA_GLOBAL
        meta = self.acts.kernel_get_activity_atomic(self.root).meta
        self.fill()
        samples.GATE['open'].clear()
        run = asyncio.ensure_future(code('feed').compress_feed(self.root, policy='tiny'))
        self.assertTrue(await self.wait_for(lambda: meta.try_get(AREA_GLOBAL, 'compress.running') == (True, True), 5),
                        'метка стоит, пока модель отвечает')
        samples.GATE['open'].set()
        await run
        self.assertFalse(meta.try_get(AREA_GLOBAL, 'compress.running')[0], 'снята после сжатия')


class GuiFilesTest(ToolStandCase):
    async def test_menu_and_rights_match_the_tool(self):
        import os
        import tomllib
        from tests.stand.compress._support import module_dir
        with open(os.path.join(module_dir(), '.gui', 'activity_menu', 'compress.toml'), 'rb') as stream:
            menu = tomllib.load(stream)
        self.assertEqual([(item['id'], item['for']) for item in menu['item']], [('compress_context', ['agent'])])
        with open(os.path.join(module_dir(), '.gui', 'rights', 'compress.yaml'), encoding='utf-8') as stream:
            rights = self.ctx.kernel_load_yaml_non_atomic(stream.read())
        info = self.kernel.tools.kernel_get_tool_info_atomic('compress_context')
        self.assertEqual([right['tool'] for right in rights], ['compress_context'])
        self.assertEqual(set(rights[0]['arguments']), {argument.name for argument in info.arguments},
                         'у каждого аргумента — ограничение (навык tool-rights)')


class SnapshotRecoveryTest(ToolStandCase, _SnapshotsMixin):
    async def test_restored_tool_has_priority_and_old_commit_cannot_touch_new_feed(self):
        self.fill()
        gate = samples.GATE['open']
        gate.clear()
        previous = self.acts.kernel_get_activity_atomic(self.root)
        tool = self.launch(self.kernel, self.root, 'compress_context', (('policy', 'tiny'),))
        self.assertTrue(await self.wait_for(lambda: len(samples.CALLS) == 1, 5))
        frame = self.snapshot_i(self.kernel)
        self.addCleanup(frame.release)

        params = LoadParams(mode='add', merge=MergeRules(changed='new'), jitter_threshold=0, jitter_factor=0.2)
        await self.load_world(self.kernel, frame, params=params)
        current = self.acts.kernel_get_activity_atomic(self.root)
        self.assertIsNot(current, previous)

        feed = code('feed')
        outcome = await feed.compress_feed(self.root, policy='tiny', exclusive=True, expected_activity=current)
        self.assertEqual(outcome['outcome'], 'cancelled')
        self.assertTrue(await self.wait_for(lambda: len(samples.CALLS) == 2, 5))
        self.assertIs(current.meta.try_get(AREA_GLOBAL, feed.RUNNING_KEY)[1], True)

        messages = self.acts.kernel_get_feed_messages_non_atomic(self.root)
        generation = self.acts.kernel_get_feed_generation_atomic(self.root)
        with as_module('tester'):
            applied = self.ctx.kernel_call_module_function_atomic(
                'compress', 'compress_apply_if_current', previous, generation, messages[0].id,
                messages[-1].id, [Message((TextChunk('old result'),))])
            self.ctx.kernel_call_module_function_atomic('compress', 'compress_update_running', previous, -1)
        self.assertFalse(applied)
        self.assertEqual(self.acts.kernel_get_feed_messages_non_atomic(self.root), messages)
        self.assertIs(current.meta.try_get(AREA_GLOBAL, feed.RUNNING_KEY)[1], True)

        gate.set()
        await self.wait_gone(self.kernel, tool)
        self.assertFalse(current.meta.try_get(AREA_GLOBAL, feed.RUNNING_KEY)[0])
        self.assertEqual(self.feed_texts(), ['summary of 4 chunk(s)'])

    async def test_add_restored_mark_does_not_disturb_a_live_compression(self):
        from kernel.entities.activity import AgentActivityParams

        self.fill()
        gate = samples.GATE['open']
        gate.clear()
        worker = asyncio.ensure_future(code('feed').compress_feed(self.root, policy='tiny'))
        self.addCleanup(gate.set)
        self.assertTrue(await self.wait_for(lambda: len(samples.CALLS) == 1, 5))
        live = self.acts.kernel_get_activity_atomic(self.root)
        with as_module('tester'):
            orphan = self.acts.kernel_create_agent_activity_atomic(self.room_id, AgentActivityParams())
            self.acts.kernel_get_activity_atomic(orphan).meta.set(AREA_GLOBAL, 'compress.running', True)
        frame = self.snapshot_i(self.kernel)
        self.addCleanup(frame.release)
        with as_module('tester'):
            self.acts.kernel_delete_activity_atomic(orphan)
        await self.load_world(self.kernel, frame, params=LoadParams(mode='add', merge=MergeRules()))
        self.assertIs(self.acts.kernel_get_activity_atomic(self.root), live)
        restored = self.acts.kernel_get_activity_atomic(orphan)
        self.assertTrue(await self.wait_for(lambda: not restored.meta.try_get(AREA_GLOBAL, 'compress.running')[0], 5))
        self.assertIs(live.meta.try_get(AREA_GLOBAL, 'compress.running')[1], True)
        gate.set()
        self.assertTrue((await worker)['success'])
