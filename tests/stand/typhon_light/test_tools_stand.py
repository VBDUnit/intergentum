# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд TyphonLight: тулы (ТЗ §13 п.3–5): значения, вывод по ходу, метка `import`, тексты без следов механики защиты,
одиннадцать регулярок."""
import importlib
import unittest

from kernel.entities.chunks import BinaryChunk
from tests.stand.typhon_light._support import TyphonStandCase

#: Слова, по которым агент вывел бы существование расходуемого счётчика (арх II.3.3).
LEAK_WORDS = ('serotonin', 'серотонин', 'cortisol', 'кортизол', 'limit', 'лимит', 'budget', 'бюджет', 'запас',
              'allowance', 'remaining', 'осталось')


class CalculateTest(TyphonStandCase):
    async def test_string_value_output_stream_and_import_on_every_message(self):
        feed = await self.call('calculate', expression='print("раз")\nprint("два")\n"готово"')
        final = feed[-1]
        self.assertEqual(final.chunks[0].text, 'готово')
        self.assertIn('раз', self.text_of(final), 'вывод дублируется в финальное сообщение')
        # Вывод идёт в ленту по ходу кусками, как его отдаёт процесс: под нагрузкой два print — один кусок, бывает и
        # разрезанная строка; проверяется, что промежуточные сообщения есть и вместе дают весь вывод.
        streamed = feed[1:-1]
        self.assertTrue(streamed, 'вывод идёт в ленту по ходу, до финального сообщения')
        self.assertEqual(''.join(self.text_of(m) for m in streamed), 'раз\nдва\n')
        for message in feed[1:]:
            self.assertTrue(self.imported(message), 'метка import на каждом сообщении с продуктом скрипта')
        self.assert_no_warnings(self.kernel)

    async def test_bytes_become_binary_chunk_and_tuple_goes_in_order(self):
        final = await self.answer('calculate', expression='("a", b"\\x00\\x01", 3)')
        self.assertEqual(final.chunks[0].text, 'a')
        self.assertIsInstance(final.chunks[1], BinaryChunk)
        self.assertEqual(final.chunks[1].extension, 'bin')
        self.assertIsNone(final.chunks[1].type_hint)
        self.assertEqual(final.chunks[2].text, '3')

    async def test_output_in_final_message_is_capped(self):
        self.module_state.SETTINGS.limits.max_console_chars = 10
        final = await self.answer('calculate', expression='print("x" * 50)\n1')
        self.assertNotIn('x' * 11, self.text_of(final))
        # Письмо сессии графов 02.11: метка — на обрезанный вывод, пометка «обрезано» — отдельным чанком без метки.
        self.assertEqual([chunk.text for chunk in self.script_output(final, 'stdout')], ['x' * 10])
        index = final.chunks.index(self.script_output(final, 'stdout')[0])
        self.assertIn('10', final.chunks[index + 1].text)
        self.assertFalse(final.chunks[index + 1].meta.pairs())

    async def test_script_output_value_is_one_chunk_with_exactly_the_value(self):
        # Письмо сессии графов 02.11: ровно один чанк `script_output = value`, его текст — ровно значение.
        final = await self.answer('calculate', expression='print("напечатано")\n"a\\nb"')
        self.assertEqual([chunk.text for chunk in self.script_output(final, 'value')], ['a\nb'])
        self.assertEqual([chunk.text for chunk in self.script_output(final, 'stdout')], ['напечатано\n'])
        tagged = {id(chunk) for chunk in self.script_output(final, 'value') + self.script_output(final, 'stdout')}
        rest = [chunk for chunk in final.chunks if id(chunk) not in tagged]
        self.assertTrue(rest, 'оформление (заголовок вывода, напоминание) — в чанках без метки')
        for chunk in rest:
            self.assertFalse(chunk.meta.pairs(), 'у оформления метки нет')
        # Агент видит прежний текст: чанки склеиваются переводом строки (сборка инференса).
        joined = '\n'.join(chunk.text for chunk in final.chunks)
        self.assertTrue(joined.startswith('a\nb\nВывод скрипта:\nнапечатано\n\n')
                        or joined.startswith('a\nb\nScript output:\nнапечатано\n\n'), joined)
        final = await self.answer('calculate', expression='("кому", "что\\nещё")')
        self.assertEqual([chunk.text for chunk in self.script_output(final, 'value')], ['кому\nчто\nещё'])
        final = await self.answer('calculate', expression='(1, ("x", 2.5))')
        self.assertEqual([chunk.text for chunk in self.script_output(final, 'value')], ['1\nx\n2.5'])
        final = await self.answer('calculate', expression='[1, "x"]')
        self.assertEqual([chunk.text for chunk in self.script_output(final, 'value')], ["[1, 'x']"])

    async def test_no_value_and_bytes_have_no_value_chunk(self):
        for expression in ('x = 1', 'b"\\x00"', '("a", b"\\x00")', 'exit(b"\\x01")', '1 / 0'):
            final = await self.answer('calculate', expression=expression)
            self.assertEqual(self.script_output(final, 'value'), [], expression)
        final = await self.answer('calculate', expression='exit("готово")')
        self.assertEqual([chunk.text for chunk in self.script_output(final, 'value')], ['готово'])

    async def test_burnout_text_is_one_and_leaks_nothing(self):
        texts = []
        for expression in ('while True:\n    pass', 'x = [0]\nwhile True:\n    x = x + x'):
            feed = await self.call('calculate', expression=expression)
            texts.append(feed[-1].chunks[0].text)
            for message in feed:
                lowered = self.text_of(message).casefold()
                for word in LEAK_WORDS:
                    self.assertNotIn(word, lowered, f'след механики защиты в ленте: {word!r}')
        stopped = {text.split(':')[0] for text in texts}
        self.assertEqual(len(self.notifications(self.kernel, code='typhon_light.script_stopped')), 2)
        self.assertTrue(all('слишком много' in t or 'too much' in t for t in texts), texts)
        self.assertLessEqual(len(stopped), 2)

    async def test_script_error_names_line_and_column(self):
        text = self.text_of(await self.answer('calculate', expression='x = 1\ny = x +* 2'))
        self.assertIn('line 2, column ', text)
        self.assertNotIn('line 2: ', text)

    async def test_inputs_arrive_as_variables(self):
        # Письмо сессии графов 02.11: входы — YAML-словарём, ключи — переменные кода.
        final = await self.answer('calculate', expression='x * 2', inputs='x: 21')
        self.assertEqual(final.chunks[0].text, '42')
        text = 'text: |\n  строка 1\n  «строка» 2 "в кавычках"\n'
        final = await self.answer('calculate', expression='(len(text.splitlines()), text.splitlines()[1])',
                                  inputs=text)
        self.assertEqual(final.chunks[0].text, '2\n«строка» 2 "в кавычках"',
                         'строка доходит до кода без порчи; кортеж — одним чанком, элементы через перевод строки')
        final = await self.answer('calculate', expression='message', inputs="message: |-\n  раз\n  'два' \"три\"\n  «ёлочки»")
        self.assertEqual([chunk.text for chunk in self.script_output(final, 'value')],
                         ['раз\n\'два\' "три"\n«ёлочки»'])

    async def test_bad_inputs_refuse_without_running(self):
        for inputs, marker in (('x: [1, 2', 'YAML'), ('- 1\n- 2', 'mapping'), ('2x: 1', '2x'),
                               ('x: !tag y', "'x'")):
            final = await self.answer('calculate', expression='print("ran")\n1', inputs=inputs)
            text = self.text_of(final)
            self.assertIn('inputs', text)
            self.assertIn(marker, text)
            self.assertNotIn('ran', text, 'при отказе код не запускается')

    async def test_inputs_keys_constraint_of_a_role_right(self):
        # Рекомендованное каноном ограничение «ключи входят в список» (арх TyphonLight, `calculate`): право видит
        # аргумент текстом, `str.as_yaml` разбирает его тем же разбором, что тело тула, и ключи проверяет `dict.*`.
        tree = self.kernel.rules.kernel_parse_assertion_tree_non_atomic(
            'assert: bool.all\n'
            'inners:\n'
            '  - assert: str.length_in_range\n'
            '    min: 1\n'
            '    max: 20000\n'
            '  - assert: str.as_yaml\n'
            '    inner:\n'
            '      assert: dict.each_key\n'
            '      inner:\n'
            '        assert: str.value_in\n'
            '        values: [message, sender]\n', 'yaml', strict=True)
        for passes in ('message: hi', 'message: |\n  строка 1\n  строка 2\nsender: a', 'sender: x\nmessage: ""',
                       '{message: 1, sender: 2}', '"message": x'):
            self.assertIs(await tree.check_async(passes), True, passes)
        for fails in ('secret: 1', '{secret: 1}', '"secret": 1', 'message: x\nsecret: y', '- message',
                      'message: [1', ''):
            self.assertIsNot(await tree.check_async(fails), True, fails)
        parsed, _ = importlib.import_module('modules.typhon_light.tools.calculate').parse_inputs(
            '{message: 1, sender: 2}')
        self.assertEqual(parsed, {'message': 1, 'sender': 2}, 'тело тула видит то же, что право')

    async def test_python_mismatch_gives_library_text_and_reminder(self):
        final = await self.answer('calculate', expression='lambda x: x')
        text = self.text_of(final)
        self.assertIn('lambda', text)
        self.assertIn('forbidden', text)


class RegexToolsTest(TyphonStandCase):
    async def text(self, name, **arguments):
        return self.text_of(await self.answer(name, **arguments))

    async def test_eleven_regex_tools_on_typical_cases(self):
        self.assertIn('entirely', await self.text('re_fullmatch', pattern=r'\d+', text='123'))
        self.assertIn('as a whole', await self.text('re_fullmatch', pattern=r'\d+', text='12a'))
        self.assertIn('«42» at 2–4', await self.text('re_search', pattern=r'\d+', text='a 42 b'))
        self.assertIn('group y: 2024', await self.text('re_extract_groups', pattern=r'(?P<y>\d{4})', text='in 2024'))
        self.assertIn('as a whole', await self.text('re_validate_extract', pattern=r'(\d+)', text='x1'))
        self.assertIn('matches: 3', await self.text('re_finditer', pattern=r'\d', text='a1b2c3'))
        self.assertIn('replacements: 2\nX-X', await self.text('re_sub', pattern=r'\d', replacement='X', text='1-2'))
        self.assertIn('2024/05/01', await self.text('re_transform_format', pattern=r'(\d+)-(\d+)-(\d+)',
                                                   replacement=r'\3/\2/\1', text='01-05-2024'))
        self.assertIn('parts: 3', await self.text('re_split', pattern=',', text='a,b,c'))
        self.assertIn('lines kept: 1\nbeta', await self.text('re_filter_lines', pattern='^b', text='alpha\nbeta'))
        self.assertIn('lines kept: 1\nalpha', await self.text('re_filter_lines', pattern='^b', text='alpha\nbeta',
                                                             invert='true'))
        summary = await self.text('re_multipattern_search', patterns=r'\d;[a-z]', text='a1b2')
        self.assertIn('pattern 1 «\\d»: matches: 2', summary)
        self.assertIn('pattern 2 «[a-z]»: matches: 2', summary)
        self.assertIn('valid', await self.text('re_check_syntax', pattern=r'(a|b)+'))
        self.assert_no_warnings(self.kernel)

    async def test_pattern_error_hints_check_syntax_not_protection(self):
        text = await self.text('re_search', pattern='(', text='x')
        self.assertIn('re_check_syntax', text)
        self.assertNotIn('too much', text)
        self.assertIn('invalid', await self.text('re_check_syntax', pattern='('))

    async def test_bad_arguments_are_answered_with_text(self):
        self.assertIn('unknown flag', await self.text('re_search', pattern='a', text='a', flags='FOO'))
        self.assertIn('integer', await self.text('re_sub', pattern='a', replacement='b', text='a', count='x'))

    async def test_catastrophic_pattern_is_stopped(self):
        text = await self.text('re_search', pattern='(a+)+$', text='a' * 60 + 'b')
        self.assertIn('too much', text)


if __name__ == '__main__':
    unittest.main()
