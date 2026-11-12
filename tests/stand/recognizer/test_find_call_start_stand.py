# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Публичная функция `recognizer_find_call_start(text)` (ТЗ `TZ_loop_guard_12_11` §10; канон loop_guard П2
`FORCE_CLOSE_THINK`: «никогда не форсить внутри начавшегося текстового вызова тула — детект начала вызова
локализаторами распознавателя»): где в тексте начинается первый вызов тула — законченный или оборванный на середине;
вызова нет — `None`. Тот же детектор, что разбирает сообщения: маркеры колей, самолокализация по известным именам тулов.
Ничего не исполняет и не пишет в ленты."""
from kernel.modules import FUNCTION_NON_ATOMIC
from tests.stand.recognizer._support import TESTER, RecognizerStandCase, as_module

MODULE = 'recognizer'


class FindCallStartTest(RecognizerStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.register_tool('read_file', group='files', required=False)

    def find(self, text):
        with as_module(TESTER):
            return self.kernel.modules.kernel_call_module_function_non_atomic(MODULE, 'recognizer_find_call_start',
                                                                              text)

    async def test_plain_text_has_no_call(self):
        self.assertIsNone(self.find('So the answer is 42. Nothing to call here.'))
        self.assertIsNone(self.find(''))

    async def test_a_cut_off_call_is_found_at_its_marker(self):
        head = 'I will read it now.\n'
        self.assertEqual(self.find(head + '<tool_call>\n{"name": "read_file", "arguments": {"pa'), len(head))

    async def test_a_finished_call_is_found(self):
        head = 'Reading. '
        text = head + '<tool_call>{"name": "read_file", "arguments": {"path": "a.txt"}}</tool_call> done'
        self.assertEqual(self.find(text), len(head))

    async def test_the_first_of_several_calls(self):
        text = 'x <tool_call>{"name": "read_file", "arguments": {}}</tool_call> y <tool_call>{"name": "read_file"'
        self.assertEqual(self.find(text), 2)

    async def test_the_function_is_declared_non_atomic(self):
        with as_module(TESTER):
            declared = {info.name: info.function_class
                        for info in self.kernel.modules.kernel_get_module_public_functions_atomic(MODULE)}
        self.assertEqual(declared.get('recognizer_find_call_start'), FUNCTION_NON_ATOMIC)
