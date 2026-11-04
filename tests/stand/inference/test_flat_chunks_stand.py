# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Подпись говорящего «плоско» (ТЗ «Порядок 04.11» §6): публичная функция инференса `inference_flat_chunks(message,
self_agent_id)` — куски сообщения, перед ними текстовый кусок-метка «кто говорит». Правило — одно с подписью
отправителя в запросе: «ты» — сам агент; человек — нет автора, `inference.hide_from` на сообщении или на авторе;
результат тула — маркер распознавателя; `inference.from` — подпись; иначе — id агента-автора. Без «я» (`None`) метки
«ты» не бывает. Метка — первым куском, впереди и бинарных; лента не меняется."""
from kernel.entities.chunks import BinaryChunk, TextChunk
from kernel.entities.meta import AREA_GLOBAL
from kernel.modules import FUNCTION_NON_ATOMIC
from tests.stand.inference._support import TESTER, as_module
from tests.stand.inference.test_request_stand import _FeedBuilder

FUNCTION = 'inference_flat_chunks'


class FlatChunksTest(_FeedBuilder):
    def flat(self, agent, message_id, me):
        message = self.acts.kernel_get_message_atomic(agent, message_id)
        with as_module(TESTER):
            return self.kernel.modules.kernel_call_module_function_non_atomic('inference', FUNCTION, message, me)

    def label(self, agent, message_id, me=None):
        return self.flat(agent, message_id, me)[0].text

    async def test_the_function_is_public_and_non_atomic(self):
        found = [info for info in self.kernel.modules.kernel_get_module_public_functions_atomic('inference')
                 if info.name == FUNCTION]
        self.assertEqual([info.function_class for info in found], [FUNCTION_NON_ATOMIC])

    async def test_every_speaker_gets_its_label(self):
        agent = self.quiet_agent()
        other = self.agent()
        window = self.agent()
        with as_module(TESTER):
            self.acts.kernel_get_activity_atomic(window).meta.set(AREA_GLOBAL, 'inference.hide_from', True)
        own = self.add(agent, 'my reply', author=agent)
        letter = self.add(agent, 'a letter', author=other)
        typed = self.add(agent, 'typed', author=window)
        flagged = self.add(agent, 'flagged', author=other, meta=((AREA_GLOBAL, 'inference.hide_from', True),))
        nobody = self.add(agent, 'no author')
        tool = self.add(agent, 'file text', author=agent, meta=((AREA_GLOBAL, 'inference.author_override', 'tool'),
                                                                (AREA_GLOBAL, 'recognizer.tool', 'read_file')))
        remark = self.add(agent, 'remark', meta=((AREA_GLOBAL, 'inference.from', 'tool-call parser'),))
        self.assertEqual([self.label(agent, mid, agent) for mid in (own, letter, typed, flagged, nobody, tool, remark)],
                         ['[you]', f'[{other.value}]', '[user]', '[user]', '[user]', '[result of tool read_file]',
                          '[tool-call parser]'])
        self.assertEqual([chunk.text for chunk in self.flat(agent, letter, agent)], [f'[{other.value}]', 'a letter'])

    async def test_without_me_there_is_no_you(self):
        agent = self.quiet_agent()
        own = self.add(agent, 'my reply', author=agent)
        self.assertEqual(self.label(agent, own, None), f'[{agent.value}]')

    async def test_the_label_goes_before_a_binary_chunk(self):
        agent = self.quiet_agent()
        with as_module(TESTER):
            picture = self.acts.kernel_create_binary_chunk_from_bytes_atomic(b'\x89PNG\r\n\x1a\n' + bytes(32),
                                                                             type_hint='image/png', extension='png')
        message_id = self.add(agent, chunks=[picture, TextChunk('caption')], author=self.agent())
        flat = self.flat(agent, message_id, agent)
        self.assertIsInstance(flat[0], TextChunk)
        self.assertIsInstance(flat[1], BinaryChunk)
        self.assertEqual(flat[2].text, 'caption')
        kept = self.acts.kernel_get_message_atomic(agent, message_id)
        self.assertEqual(len(kept.chunks_non_atomic()), 2, 'лента не меняется')

    async def test_the_same_message_gives_the_same_label(self):
        """Детерминизм (арх инференса §7.2: кеш префикса): метка не зависит от вызова."""
        agent = self.quiet_agent()
        message_id = self.add(agent, 'a letter', author=self.agent())
        self.assertEqual(self.label(agent, message_id, agent), self.label(agent, message_id, agent))


class FlatChunksRussianTest(_FeedBuilder):
    KERNEL_LANGUAGE = 'ru'

    async def test_labels_are_in_the_system_language(self):
        agent = self.quiet_agent()
        own = self.add(agent, 'мой ответ', author=agent)
        nobody = self.add(agent, 'без автора')
        tool = self.add(agent, 'текст', author=agent, meta=((AREA_GLOBAL, 'inference.author_override', 'tool'),
                                                           (AREA_GLOBAL, 'recognizer.tool', 'read_file')))
        message = lambda mid: self.acts.kernel_get_message_atomic(agent, mid)
        with as_module(TESTER):
            call = self.kernel.modules.kernel_call_module_function_non_atomic
            labels = [call('inference', FUNCTION, message(mid), agent)[0].text for mid in (own, nobody, tool)]
        self.assertEqual(labels, ['[ты]', '[пользователь]', '[результат тула read_file]'])
