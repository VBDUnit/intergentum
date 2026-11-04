# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""С3 ТЗ `module_compress`: `compress_feed` — заморозка, машина, атомарное вливание через замену куска с
сохранёнными (Я1, Я1-бис), изменение куска за время сжатия, отбой по смерти цели, сторож длительности (арх справки §6,
§7а, §13; концепт «Транзакционность сжатия», «Исключения»)."""
import os

from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL
from sync.async_floor import AsyncManualResetEvent
from tests.stand.compress import samples
from tests.stand.compress._support import CompressStandCase, as_module, code, module_dir

TEXT = {'assert': 'chunk.is_text_with_length_in_range', 'min': 0, 'max': 2147483647}
COUNT = {'analyzer': 'analyzer_any_constant', 'parameters': {'value': 1}, 'aggregator': {'kind': 'SUM'},
         'overflow_assertion': {'assert': 'num.greater_than', 'value': 1000}}


def _policy(kind='MERGE_TO_ONE', limit=60, **action):
    action = {'kind': kind, 'effector': 'converter_any_llm', 'chunk_assertion': TEXT, 'batch_limits': [COUNT],
              **action}
    return {'meta': {'name': 'feed'}, 'targets': [{'chunk_assertion': TEXT, 'analyzer': 'analyzer_text_length',
                                                    'aggregator': {'kind': 'SUM'}, 'target_value': limit}],
            'phases': [{'max_iterations': 2, 'max_useless_iterations': 1, 'actions': [action]}]}


class FeedStandCase(CompressStandCase):
    MODULES = ('compress',)
    GATED = False

    async def asyncSetUp(self):
        await super().asyncSetUp()
        samples.CALLS.clear()
        samples.GATE.clear()
        samples.GATE['open'] = AsyncManualResetEvent(name='test.compress.gate')
        samples.GATE['entered'] = AsyncManualResetEvent(name='test.compress.entered')
        if not self.GATED:
            samples.GATE['open'].set()
        with as_module('tester'):
            self.kernel.multimodal.kernel_register_effector_atomic(samples.gated_llm())
        self.room_id, self.root = self.room(self.kernel)
        self.acts = self.kernel.activities

    def add(self, text, *, disabled=None, meta=(), module='tester'):
        message = Message((TextChunk(text),) if text is not None else ())
        with as_module(module):
            if disabled is not None:
                message.meta.set(AREA_GLOBAL, 'compress.disable', disabled)
            for key, value in meta:
                message.meta.set(AREA_GLOBAL, key, value)
            return self.acts.kernel_add_message_atomic(self.root, message)

    def texts(self):
        return [''.join(chunk.text for chunk in message.chunks_non_atomic())
                for message in self.acts.kernel_get_feed_messages_non_atomic(self.root)]

    def ids(self):
        return [message.id for message in self.acts.kernel_get_feed_messages_non_atomic(self.root)]

    def start(self, policy, **kwargs):
        return self.kernel_task(code('feed').compress_feed(self.root, policy=policy, **kwargs))

    def kernel_task(self, coroutine):
        import asyncio
        return asyncio.ensure_future(coroutine)

    async def entered(self):
        await samples.GATE['entered'].wait(lambda: True)


class FeedTest(FeedStandCase):
    async def test_whole_feed_is_compressed_and_protected_stay_alive(self):
        self.add('a' * 100)
        wall = self.add('стена роли', disabled=1)
        self.add('b' * 100)
        live_wall = self.acts.kernel_get_message_atomic(self.root, wall)
        report = await code('feed').compress_feed(self.root, policy=_policy())
        self.assertTrue(report['success'], report)
        self.assertEqual(self.texts(), ['summary of 2 chunk(s)', 'стена роли'])
        self.assertIs(self.acts.kernel_get_message_atomic(self.root, wall), live_wall, 'тот же живой объект')

    async def test_llm_actions_get_the_target_agent(self):
        """`same_as_target` (арх inference_effectors §9, v26.142): LLM-действию уходит id агента, чью ленту жмут."""
        samples.PARAMETERS.clear()
        self.add('a' * 100)
        self.add('b' * 100)
        report = await self.start(_policy(model_selector='same_as_target'))
        self.assertTrue(report['success'], report)
        self.assertTrue(samples.PARAMETERS)
        self.assertEqual({p.get('target_activity_id') for p in samples.PARAMETERS}, {self.root.value})
        self.assertEqual({p.get('model_selector') for p in samples.PARAMETERS}, {'same_as_target'})

    async def test_protection_by_scope_is_respected(self):
        """Держатель защиты — скоуп ключа (канон «Исключения»): несжимаемость решает правило ядра, а не число."""
        self.add('a' * 100)
        guarded = self.add('держу скоупом ' + 'g' * 100)
        message = self.acts.kernel_get_message_atomic(self.root, guarded)
        with as_module('tester'):
            with message.meta.scope(AREA_GLOBAL, 'compress.disable'):
                report = await code('feed').compress_feed(self.root, policy=_policy(limit=50))
        self.assertTrue(report['success'], report)
        self.assertEqual(self.texts(), ['summary of 1 chunk(s)', 'держу скоупом ' + 'g' * 100])

    async def test_replace_each_keeps_the_message_and_its_meta(self):
        answer = self.add('t' * 200, meta=(('answer', True),))
        report = await code('feed').compress_feed(self.root, policy=_policy('REPLACE_EACH'))
        self.assertTrue(report['success'], report)
        self.assertEqual(self.ids(), [answer], 'то же сообщение, тот же id')
        message = self.acts.kernel_get_message_atomic(self.root, answer)
        self.assertEqual(message.chunks_non_atomic()[0].text, 'summary of 1 chunk(s)')
        self.assertEqual(message.meta.get(AREA_GLOBAL, 'answer'), True)

    async def test_range_by_anchors_and_policy_failure_leaves_the_feed(self):
        ids = [self.add(text * 50) for text in 'abcd']
        report = await code('feed').compress_feed(self.root, ids[1], ids[2], policy=_policy())
        self.assertTrue(report['success'], report)
        self.assertEqual(self.texts(), ['a' * 50, 'summary of 2 chunk(s)', 'd' * 50])
        before = self.texts()
        failed = await code('feed').compress_feed(self.root, policy=_policy(limit=1))
        self.assertFalse(failed['success'])
        self.assertEqual(self.texts(), before, 'провал политики — лента не тронута')

    async def test_empty_feed(self):
        report = await code('feed').compress_feed(self.root, policy=_policy())
        self.assertTrue(report['success'])


class SpeakersTest(FeedStandCase):
    """ТЗ «Порядок 04.11» §6 (взамен меток `[speakers]` модуля сжатия): компактор получает куски, не сообщения, —
    поэтому куски каждого сообщения слияния берутся публичной функцией инференса `inference_flat_chunks`: метка
    говорящего — отдельным куском впереди; правило подписи — одно, у инференса. Лента не меняется, метки — только во
    входе компактора; в учёт «съеденного» идут исходные куски."""

    EXTRA = ('inference',)
    MERGE = ('meta: { name: merge }\ntargets:\n  - chunk_assertion: '
             '{ assert: chunk.is_text_with_length_in_range, min: 0, max: 2147483647 }\n'
             '    analyzer: analyzer_text_length\n    aggregator: { kind: SUM }\n    target_value: 30\n'
             'phases:\n  - max_iterations: 1\n    actions:\n      - kind: MERGE_TO_ONE\n'
             '        effector: converter_any_llm\n        chunk_assertion: '
             '{ assert: chunk.is_text_with_length_in_range, min: 0, max: 2147483647 }\n'
             '        batch_limits:\n          - analyzer: analyzer_any_constant\n            parameters: { value: 1 }\n'
             '            aggregator: { kind: SUM }\n            overflow_assertion: { assert: num.greater_than, '
             'value: 1000 }\n')

    def put(self, text, author=None, meta=()):
        message = Message((TextChunk(text),), author=author)
        with as_module('tester'):
            for key, value in meta:
                message.meta.set(AREA_GLOBAL, key, value)
            return self.acts.kernel_add_message_atomic(self.root, message)

    def quiet(self, activity_id):
        with as_module('tester'):
            self.acts.kernel_find_activity_atomic(activity_id).meta.set(AREA_GLOBAL, 'inference.disable', 1)

    async def test_every_message_of_a_merge_is_labelled_by_the_inference(self):
        from kernel.entities.activity import AgentActivityParams
        samples.INPUTS.clear()
        self.write('policies/merge.yaml', self.MERGE)
        with as_module('tester'):
            other = self.acts.kernel_create_agent_activity_atomic(self.room_id, AgentActivityParams())
            window = self.acts.kernel_create_agent_activity_atomic(self.room_id, AgentActivityParams())
            self.acts.kernel_find_activity_atomic(window).meta.set(AREA_GLOBAL, 'inference.hide_from', True)
        for activity_id in (self.root, other, window):
            self.quiet(activity_id)
        self.put('my own reply', self.root)
        self.put('a letter', other)
        self.put('typed by the human', window)
        self.put('flagged message', other, (('inference.hide_from', True),))
        self.put('no author')
        self.put('file text', other, (('inference.author_override', 'tool'), ('recognizer.tool', 'read_file')))
        self.put('remark', None, (('inference.from', 'tool-call parser'),))
        before = self.texts()
        report = await code('feed').compress_feed(self.root, policy='merge')
        self.assertTrue(report['success'], report)
        self.assertEqual(samples.INPUTS, [[
            '[you]', 'my own reply', f'[{other.value}]', 'a letter', '[user]', 'typed by the human',
            '[user]', 'flagged message', '[user]', 'no author', '[result of tool read_file]', 'file text',
            '[tool-call parser]', 'remark']])
        self.assertNotEqual(self.texts(), before, 'слито')
        self.assertFalse(any('[you]' in text for text in self.texts()), 'меток в ленте нет')
        self.assertFalse(any('my own reply' in text for text in self.texts()), 'исходные куски съедены')


class SpeakersWithoutInferenceTest(FeedStandCase):
    """Мягкая зависимость (ТЗ «Порядок 04.11» §6 п.8): инференса нет — куски без меток и INFO, раз на прогон."""

    MERGE = SpeakersTest.MERGE

    async def test_bare_chunks_and_one_info(self):
        samples.INPUTS.clear()
        self.write('policies/merge.yaml', self.MERGE)
        for text in ('the first message', 'the second message'):
            with as_module('tester'):
                self.acts.kernel_add_message_atomic(self.root, Message((TextChunk(text),), author=self.root))
        report = await code('feed').compress_feed(self.root, policy='merge')
        self.assertTrue(report['success'], report)
        self.assertEqual(samples.INPUTS, [['the first message', 'the second message']])
        self.assertEqual(len(self.notices('compress.no_speaker_labels')), 1)


class LiveFeedTest(FeedStandCase):
    GATED = True

    async def test_slot_filled_during_compression_keeps_the_answer(self):
        """Н1 ТЗ: тул ответил посреди сжатия — ответ в слоте цел, а не затёрт пустой копией."""
        self.add('вызов тула ' + 'x' * 100)
        slot = self.add(None, disabled=1, meta=(('answer', True),), module='recognizer')
        self.add('q' * 100)
        task = self.start(_policy())
        await self.entered()
        with as_module('forwarding'):                                       # пересылка заполняет слот
            self.acts.kernel_replace_or_add_message_atomic(self.root, slot, Message((TextChunk('ответ тула'),)))
            self.acts.kernel_get_message_atomic(self.root, slot).meta.decrement(AREA_GLOBAL, 'compress.disable')
        samples.GATE['open'].set()
        report = await task
        self.assertTrue(report['success'], report)
        self.assertEqual(self.texts(), ['summary of 2 chunk(s)', 'ответ тула'])

    async def test_added_after_the_range_survive_after_the_result(self):
        self.add('a' * 100)
        self.add('b' * 100)
        task = self.start(_policy())
        await self.entered()
        self.add('пришло за время сжатия')
        samples.GATE['open'].set()
        report = await task
        self.assertTrue(report['success'], report)
        self.assertEqual(self.texts(), ['summary of 2 chunk(s)', 'пришло за время сжатия'])

    async def test_edited_compressible_message_means_compress_again_once(self):
        first = self.add('a' * 100)
        self.add('b' * 100)
        task = self.start(_policy())
        await self.entered()
        with as_module('tester'):
            self.acts.kernel_exchange_message_content_atomic(self.root, first, (TextChunk('A' * 100),))
        samples.GATE['open'].set()
        report = await task
        self.assertTrue(report['success'], report)
        self.assertEqual(len(samples.CALLS), 2, 'пересжато один раз')
        self.assertEqual(len(self.notices('compress.anchor_lost')), 1)
        self.assertEqual(self.texts(), ['summary of 2 chunk(s)'])

    async def test_target_death_cancels_the_operation(self):
        room_id, root = self.room(self.kernel)
        with as_module('tester'):
            self.acts.kernel_add_message_atomic(root, Message((TextChunk('z' * 100),)))
        task = self.kernel_task(code('feed').compress_feed(root, policy=_policy()))
        await self.entered()
        with as_module('tester'):
            self.acts.kernel_delete_room_long_atomic(room_id)
        report = await task
        self.assertEqual(report['outcome'], 'cancelled')
        samples.GATE['open'].set()


class ChangedCancelTest(FeedStandCase):
    GATED = True

    async def asyncSetUp(self):
        path = os.path.join(module_dir(), 'settings.toml')
        with open(path, encoding='utf-8') as stream:
            original = stream.read()
        self.addCleanup(self._restore, path, original)
        with open(path, 'w', encoding='utf-8') as stream:
            stream.write(original.replace('on_lost_anchor = "retry_once"', 'on_lost_anchor = "cancel"')
                         .replace('max_duration_sec = 600', 'max_duration_sec = 1')
                         .replace('pause_resume_grace_sec = 60', 'pause_resume_grace_sec = 0'))
        await super().asyncSetUp()

    @staticmethod
    def _restore(path, text):
        with open(path, 'w', encoding='utf-8') as stream:
            stream.write(text)

    async def test_cancel_leaves_the_feed_and_the_watchdog_warns(self):
        first = self.add('a' * 100)
        self.add('b' * 100)
        task = self.start(_policy())
        await self.entered()
        ok = await self.wait_for(lambda: self.notices('compress.duration_exceeded'), 10)
        self.assertTrue(ok, 'сторож длительности предупредил, операция продолжается')
        self.assertFalse(task.done())
        with as_module('tester'):
            self.acts.kernel_exchange_message_content_atomic(self.root, first, (TextChunk('A' * 100),))
        samples.GATE['open'].set()
        report = await task
        self.assertEqual(report['outcome'], 'changed')
        self.assertEqual(self.texts(), ['A' * 100, 'b' * 100], 'лента не тронута')
