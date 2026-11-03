# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""С5 ТЗ `module_compress`: сжатие ответов тулов по пометке `compress.result_prompt` (арх §8; 044 §5) — обёртка тела
через подмену в событиях запуска и воскрешения тула (Я2, решение архитектора 28.10)."""
import dataclasses

from kernel.tools import ToolArgument
from sync.async_floor import AsyncManualResetEvent
from tests.stand.compress import samples
from tests.stand.compress._support import CompressStandCase, as_module, code

BEFORE_DELETE = 'before_kernel_delete_activity_atomic'
#: Ответ больше цели стоковой политики (20 000 токенов текста) — фаза выжимки его берёт.
BIG = ' '.join(f'line{index}' for index in range(60000))


def _argument(name, *, secret=False):
    return ToolArgument(name, 'text', {'ru': name, 'en': name}, optional=True, secret=secret)


class ResultsStandCase(CompressStandCase):
    MODULES = ('compress',)

    async def asyncSetUp(self):
        await super().asyncSetUp()
        samples.CALLS.clear()
        samples.PARAMETERS.clear()
        samples.GATE.clear()
        samples.GATE['open'] = AsyncManualResetEvent(name='test.compress.gate')
        samples.GATE['open'].set()
        with as_module('tester'):
            self.kernel.multimodal.kernel_register_effector_atomic(samples.gated_llm())
        self.room_id, self.root = self.room(self.kernel)

    def tool(self, name, prompt=None, answer=BIG, arguments=(_argument('query'), _argument('token', secret=True))):
        async def body(**kwargs):
            return answer
        meta = (('compress.result_prompt', prompt),) if prompt is not None else ()
        self.register(self.kernel, name, body, arguments, meta=meta)

    async def answer(self, name, **arguments):
        answers = {}
        launched = []

        def grab(payload):
            if launched and payload.activity_id == launched[0]:
                answers['text'] = self.texts(self.kernel, payload.activity_id)[-1]
        self.subscribe(self.kernel, BEFORE_DELETE, grab, module=f'grab-{name}')
        activity = self.launch(self.kernel, self.root, name, tuple(arguments.items()))
        launched.append(activity)
        await self.wait_gone(self.kernel, activity)
        return answers['text']


class ResultsTest(ResultsStandCase):
    async def test_marked_answer_is_compressed_with_the_rendered_prompt(self):
        self.tool('search_big', 'Keep what answers: {{query}}; token {{token}}')
        text = await self.answer('search_big', query='where is main', token='s3cr3t')
        self.assertTrue(text.startswith('summary of 1 chunk(s)'), text[:80])
        prompt = samples.PARAMETERS[0]['system_prompt']
        self.assertIn('Keep what answers: where is main', prompt, 'промпт ответа дошёл до LLM')
        self.assertNotIn('s3cr3t', prompt, 'секретный аргумент — заглушкой')

    async def test_unmarked_answer_is_left_as_is(self):
        self.tool('plain')
        self.assertEqual(await self.answer('plain', query='x'), BIG)
        self.assertEqual(samples.CALLS, [])

    async def test_empty_mark_takes_the_default_prompt(self):
        self.tool('defaulted', '')
        await self.answer('defaulted', query='x')
        self.assertIn('Keep what is needed for: the purpose of the call', samples.PARAMETERS[0]['system_prompt'])

    async def test_bad_own_template_warns_once_and_answers_as_is(self):
        self.tool('broken', 'Keep {{no_such_argument}}')
        self.assertEqual(await self.answer('broken', query='x'), BIG)
        self.assertEqual(await self.answer('broken', query='y'), BIG)
        self.assertEqual(len(self.notices('compress.result_prompt_bad_template')), 1)

    async def test_small_answer_stays_as_is(self):
        self.tool('small', 'Keep {{query}}', answer='short answer')
        self.assertEqual(await self.answer('small', query='x'), 'short answer')

    def _message_answer(self, **meta):
        from kernel.entities.chunks import TextChunk
        from kernel.entities.message import Message
        from kernel.entities.meta import AREA_GLOBAL

        async def body(**kwargs):
            message = Message((TextChunk(BIG),))
            for key, value in meta.items():
                message.meta.set(AREA_GLOBAL, key, value)
            return message
        return body

    async def _last(self, name, **arguments):
        found = {}
        launched = []

        def grab(payload):
            if launched and payload.activity_id == launched[0]:
                last = self.kernel.activities.kernel_get_feed_snapshot_non_atomic(payload.activity_id).messages[-1]
                found['text'] = ''.join(getattr(chunk, 'text', '') for chunk in last.chunks)
                found['meta'] = {key.name: value for key, value in last.meta}
        self.subscribe(self.kernel, BEFORE_DELETE, grab, module=f'grab-{name}')
        activity = self.launch(self.kernel, self.root, name, tuple(arguments.items()))
        launched.append(activity)
        await self.wait_gone(self.kernel, activity)
        return found

    async def test_message_answer_keeps_its_provenance_marks(self):
        """Решение владельца 03.11: ответ-сообщение с метками происхождения жмётся, метки переезжают на сжатый."""
        self.register(self.kernel, 'fetch_like', self._message_answer(**{'import': 'url;file', 'source': 'a;b'}),
                      (_argument('query'),), meta=(('compress.result_prompt', 'Keep {{query}}'),))
        found = await self._last('fetch_like', query='x')
        self.assertTrue(found['text'].startswith('summary of 1 chunk(s)'), found['text'][:80])
        self.assertEqual(found['meta'].get('import'), 'url;file')
        self.assertEqual(found['meta'].get('source'), 'a;b')

    async def test_message_answer_with_other_meta_is_left_as_is(self):
        self.register(self.kernel, 'odd_meta', self._message_answer(**{'import': 'url', 'mystery': 1}),
                      (_argument('query'),), meta=(('compress.result_prompt', 'Keep {{query}}'),))
        found = await self._last('odd_meta', query='x')
        self.assertEqual(found['text'], BIG)
        self.assertEqual(found['meta'].get('mystery'), 1)

    async def test_restored_body_is_wrapped_too(self):
        self.tool('restored_big', 'Keep what answers: {{query}}')

        @dataclasses.dataclass
        class Restoring:
            tool_name: str
            body: object
            arguments: tuple

        async def body():
            return BIG
        result = code('handlers.results').on_tool_restoring(Restoring('restored_big', body, (('query', 'q'),)))
        wrapped = result.substitutions['body']
        answer = await wrapped()
        self.assertEqual(answer[0].text, 'summary of 1 chunk(s)')
        self.assertIn('Keep what answers: q', samples.PARAMETERS[0]['system_prompt'])

    async def test_creation_event_of_a_restored_activity_is_skipped(self):
        """Вливание снимка (перемотка) выпускает «перед созданием тула» нагрузкой `ActivityPayload` с `restored=True`,
        без тела: обработчик её пропускает, а не падает (03.11: падение критического сжатия роняло систему)."""
        from kernel.activities import ActivityPayload
        from kernel.entities.activity import ToolLaunchParams
        self.tool('restored_big', 'Keep what answers: {{query}}')
        payload = ActivityPayload(kind='tool', params=ToolLaunchParams('restored_big'), restored=True)
        self.assertIsNone(code('handlers.results').on_tool_creating(payload))
