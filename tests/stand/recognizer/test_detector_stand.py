# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Детектор вызовов (ТЗ 2.3 §2.5, §2.6б, §2.6в, §7): маркеры всех семейств из ресерча, починки с дефектами, то, что
не чинится никогда, зоны, самолокализация только по известному имени, бюджет в шагах, живые образцы слабых моделей.

Детектор — чистая часть модуля: собирается из настроек по умолчанию, ядро ему не нужно."""
import importlib
import time
import unittest

from tests.stand.recognizer._support import MODULE, package, settings

KNOWN = frozenset(('read_file', 'write_file', 'fetch', 'run_javascript', 'list_tools', 'search'))


def _code(name):
    package()
    return importlib.import_module(f'modules.{MODULE}.{name}')


class DetectorCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.model = _code('detector.model')
        core = _code('detector.core')
        config = settings()
        cls.config = config
        detector = config.detector
        cls.detector = core.Detector(detector.localizers, config.zones.thinking, detector.normalizations,
                                     max_steps_per_region=detector.max_steps_per_region,
                                     max_steps_per_message=detector.max_steps_per_message,
                                     max_nesting=detector.max_nesting)

    def detect(self, *texts, fields=None):
        segments = tuple(self.model.Segment(index, text, None if fields is None else fields[index])
                         for index, text in enumerate(texts))
        return self.detector.detect(segments, lambda name: name if name in KNOWN else None)

    def one(self, text, **kwargs):
        report = self.detect(text, **kwargs)
        self.assertEqual(len(report.calls), 1, f'вызовов {len(report.calls)}, потуги {report.attempts}: {text!r}')
        return report.calls[0]

    @staticmethod
    def kinds(call):
        return {defect.kind for defect in call.defects}


class MarkerFamiliesTest(DetectorCase):
    """Маркеры ресерча 2.3а: строгая запись каждого семейства — вызов без единого дефекта."""

    def check(self, text, name='read_file', arguments=(('path', 'a.txt'),), reliability='tag'):
        call = self.one(text)
        self.assertEqual(call.name, name)
        self.assertEqual(call.arguments, arguments)
        self.assertEqual(call.defects, ())
        self.assertEqual(call.zone, self.model.ZONE_PLAIN)
        self.assertEqual(call.reliability, reliability)
        return call

    def test_hermes_json(self):
        self.check('Читаю.\n<tool_call>\n{"name": "read_file", "arguments": {"path": "a.txt"}}\n</tool_call>')

    def test_qwen_coder_xml_functions(self):
        self.check('<tool_call>\n<function=read_file>\n<parameter=path>\na.txt\n</parameter>\n</function>\n'
                   '</tool_call>')

    def test_glm_key_value_pairs(self):
        self.check('<tool_call>read_file\n<arg_key>path</arg_key>\n<arg_value>a.txt</arg_value>\n</tool_call>')

    def test_glm_closing_tag_inside_value_stays_in_value(self):
        call = self.one('<tool_call>write_file<arg_key>content</arg_key><arg_value>пример: </tool_call> внутри'
                        '</arg_value><arg_key>path</arg_key><arg_value>b.md</arg_value></tool_call>')
        self.assertEqual(call.arguments, (('content', 'пример: </tool_call> внутри'), ('path', 'b.md')))

    def test_minimax_invoke(self):
        self.check('<minimax:tool_call>\n<invoke name="read_file">\n<parameter name="path">a.txt</parameter>\n'
                   '</invoke>\n</minimax:tool_call>')

    def test_mistral_v11(self):
        self.check('[TOOL_CALLS]read_file[ARGS]{"path": "a.txt"}', reliability='token')

    def test_mistral_old_array(self):
        self.check('[TOOL_CALLS][{"name": "read_file", "arguments": {"path": "a.txt"}}]', reliability='token')

    def test_llama_python_tag(self):
        self.check('<|python_tag|>{"name": "read_file", "parameters": {"path": "a.txt"}}<|eom_id|>',
                   reliability='token')

    def test_kimi(self):
        self.check('<|tool_calls_section_begin|><|tool_call_begin|>functions.read_file:0<|tool_call_argument_begin|>'
                   '{"path": "a.txt"}<|tool_call_end|><|tool_calls_section_end|>', reliability='token')

    def test_deepseek(self):
        self.check('<｜tool▁calls▁begin｜><｜tool▁call▁begin｜>function<｜tool▁sep｜>read_file\n```json\n'
                   '{"path": "a.txt"}\n```<｜tool▁call▁end｜><｜tool▁calls▁end｜>', reliability='token')

    def test_gpt_oss_harmony(self):
        self.check('<|start|>assistant<|channel|>commentary to=functions.read_file <|constrain|>json<|message|>'
                   '{"path": "a.txt"}<|call|>', reliability='token')

    def test_gemma(self):
        self.check('<|tool_call>call:read_file{path:<|"|>a.txt<|"|>}<tool_call|>', reliability='token')

    def test_lfm_tools_prefix(self):
        self.check('<|tools_prefix|>[{"name": "read_file", "arguments": {"path": "a.txt"}}]<|tools_suffix|>',
                   reliability='token')

    def test_fenced_tool_call(self):
        self.check('```tool_call\n{"name": "read_file", "arguments": {"path": "a.txt"}}\n```')

    def test_several_calls_in_order(self):
        report = self.detect('<tool_call>{"name": "read_file", "arguments": {"path": "a"}}</tool_call>\n'
                             '<tool_call>{"name": "fetch", "arguments": {"url": "b"}}</tool_call>')
        self.assertEqual([call.name for call in report.calls], ['read_file', 'fetch'])

    def test_unknown_name_inside_marker_is_still_a_call(self):
        # Маркер — заявка на вызов: неизвестное имя решает оценка (вопрос или отказ), не детектор.
        call = self.one('<tool_call>{"name": "raed_file", "arguments": {"path": "a"}}</tool_call>')
        self.assertEqual(call.name, 'raed_file')


class RepairsTest(DetectorCase):
    """Починки из ресерча — каждая записана дефектом своего вида."""

    def defects_of(self, body):
        return self.kinds(self.one(f'<tool_call>{body}</tool_call>'))

    def test_trailing_comma(self):
        self.assertEqual(self.defects_of('{"name": "read_file", "arguments": {"path": "a",},}'),
                         {self.model.TRAILING_COMMA})

    def test_python_literals_and_quotes(self):
        call = self.one("<tool_call>{'name': 'read_file', 'arguments': {path: 'a', 'all': True}}</tool_call>")
        self.assertEqual(self.kinds(call), {self.model.PYTHON_LITERALS})
        self.assertEqual(dict(call.arguments), {'path': 'a', 'all': True})

    def test_comments(self):
        self.assertEqual(self.defects_of('{"name": "read_file", // тул\n"arguments": {"path": "a"}}'),
                         {self.model.COMMENTS})

    def test_double_serialized_arguments(self):
        call = self.one('<tool_call>{"name": "read_file", "arguments": "{\\"path\\": \\"a\\"}"}</tool_call>')
        self.assertEqual(self.kinds(call), {self.model.DOUBLE_SERIALIZED})
        self.assertEqual(call.arguments, (('path', 'a'),))

    def test_raw_newline_inside_string(self):
        call = self.one('<tool_call>{"name": "write_file", "arguments": {"content": "a\nb"}}</tool_call>')
        self.assertEqual(self.kinds(call), {self.model.CONTROL_IN_STRING})
        self.assertEqual(call.arguments, (('content', 'a\nb'),))

    def test_closed_brackets_after_complete_value(self):
        call = self.one('<tool_call>{"name": "read_file", "arguments": {"path": "a"</tool_call>')
        self.assertIn(self.model.CLOSED_BRACKETS, self.kinds(call))

    def test_missing_closing_tag(self):
        call = self.one('<tool_call>{"name": "read_file", "arguments": {"path": "a"}}')
        self.assertEqual(self.kinds(call), {self.model.MISSING_CLOSE_TAG})

    def test_function_without_tool_call_wrapper(self):
        call = self.one('<function=read_file>\n<parameter=path>a.txt</parameter>\n</function>')
        self.assertEqual(self.kinds(call), {self.model.MISSING_OPEN})
        self.assertEqual(call.arguments, (('path', 'a.txt'),))

    def test_qwen_parameters_under_a_name_tag_are_the_qwen_track(self):
        """Трасса fir 2.3: модель Qwen-семейства пишет имя тегом `<ИМЯ>` вместо `<function=ИМЯ>`, а параметры и
        закрывающий `</function>` — по своей колее. Это колея Qwen3-Coder с испорченным открывающим тегом: аргументы
        разбираются, а не теряются."""
        call = self.one('<tool_call>\n<read_file>\n<parameter=path>\na.txt\n</parameter>\n</function>\n</tool_call>')
        self.assertEqual(call.name, 'read_file')
        self.assertEqual(call.arguments, (('path', 'a.txt'),))
        self.assertEqual(call.track, 'xml_function')
        self.assertEqual(self.kinds(call), {self.model.MISSING_OPEN})

    def test_xml_envelopes_read_arguments_in_every_xml_notation(self):
        """Решение владельца 02.11: модель смешивает обёртку одного XML-формата с записью аргументов другого (Qwen
        `<parameter=К>`, MiniMax `<parameter name="К">`, Cline `<К>`). Аргументы читаются в любой из трёх записей,
        смешение — дефект `foreign_arguments`, а не потерянные аргументы."""
        notations = {'qwen': '<parameter=path>a.txt</parameter>', 'minimax': '<parameter name="path">a.txt</parameter>',
                     'cline': '<path>a.txt</path>'}
        envelopes = {
            'qwen': lambda body: f'<tool_call>\n<function=read_file>\n{body}\n</function>\n</tool_call>',
            'minimax': lambda body: f'<minimax:tool_call>\n<invoke name="read_file">\n{body}\n</invoke>\n'
                                    '</minimax:tool_call>',
            'cline': lambda body: f'<read_file>\n{body}\n</read_file>',
        }
        for envelope, wrap in envelopes.items():
            for notation, body in notations.items():
                with self.subTest(envelope=envelope, notation=notation):
                    call = self.one(wrap(body))
                    self.assertEqual((call.name, call.arguments), ('read_file', (('path', 'a.txt'),)))
                    if notation == envelope:
                        self.assertNotIn(self.model.FOREIGN_ARGUMENTS, self.kinds(call))
                    else:
                        self.assertIn(self.model.FOREIGN_ARGUMENTS, self.kinds(call))

    def test_name_tag_with_parameters_of_unknown_name_is_not_a_call(self):
        report = self.detect('<tool_call>\n<svg>\n<parameter=path>\na.txt\n</parameter>\n</function>\n</tool_call>')
        self.assertEqual(report.calls, ())

    def test_foreign_track_in_tool_call(self):
        call = self.one('<tool_call>read_file(path="a.txt")</tool_call>')
        self.assertEqual(self.kinds(call), {self.model.FOREIGN_MARKER})
        self.assertEqual(call.arguments, (('path', 'a.txt'),))

    def test_python_in_gemma_marker(self):
        call = self.one('<|tool_call>call:read_file(path="a.txt")<tool_call|>')
        self.assertEqual(self.kinds(call), {self.model.PYTHON_IN_MARKER})

    def test_trailing_text_inside_marker(self):
        call = self.one('<tool_call>{"name": "read_file", "arguments": {"path": "a"}} и ещё слова</tool_call>')
        self.assertEqual(self.kinds(call), {self.model.TRAILING_TEXT})


class NeverRepairTest(DetectorCase):
    """Не чинится никогда (ресерч): обрыв — потуга, а не «долеченный» вызов."""

    def attempt(self, text, reason):
        report = self.detect(text)
        self.assertEqual(report.calls, ())
        self.assertEqual([attempt.reason for attempt in report.attempts], [reason])

    def test_truncated_inside_string(self):
        self.attempt('<tool_call>{"name": "write_file", "arguments": {"content": "половина фай',
                     self.model.FAIL_TRUNCATED)

    def test_truncated_after_open_brace(self):
        self.attempt('<tool_call>{"name": "write_file", "arguments": {', self.model.FAIL_TRUNCATED)

    def test_truncated_after_comma(self):
        self.attempt('<tool_call>{"name": "write_file", "arguments": {"path": "a",', self.model.FAIL_TRUNCATED)

    def test_garbage_is_a_syntax_attempt(self):
        report = self.detect('<tool_call>сейчас вызову тул</tool_call>')
        self.assertEqual(report.calls, ())
        self.assertEqual(len(report.attempts), 1)

    def test_nesting_and_budget(self):
        text = '<tool_call>' + '[' * 199205
        started = time.perf_counter()
        report = self.detect(text)
        elapsed = time.perf_counter() - started
        self.assertEqual(report.calls, ())
        self.assertEqual(len(report.attempts), 1)
        self.assertIn(report.attempts[0].reason, (self.model.FAIL_NESTING, self.model.FAIL_BUDGET))
        self.assertLess(elapsed, 5.0)

    def test_python_nesting_does_not_crash(self):
        report = self.detect('read_file(' + '[' * 19920 + ')')
        self.assertEqual(report.calls, ())


class SelfLocalizationTest(DetectorCase):
    """Без маркера — только по известному имени: примеры данных вызовом не становятся."""

    def test_bare_json(self):
        call = self.one('Вот:\n{"name": "read_file", "arguments": {"path": "a.txt"}}\nготово')
        self.assertIsNone(call.reliability)
        self.assertEqual(call.arguments, (('path', 'a.txt'),))

    def test_bare_json_with_unknown_name_is_data(self):
        self.assertEqual(self.detect('{"name": "Вася", "arguments": {"age": 3}}').calls, ())

    def test_python_call(self):
        call = self.one('Сделаю read_file(path="a.txt") сейчас')
        self.assertEqual(call.arguments, (('path', 'a.txt'),))

    def test_python_positional(self):
        call = self.one('read_file("a.txt")')
        self.assertEqual(call.arguments, (('#0', 'a.txt'),))

    def test_python_literals_outside_call_values_are_text(self):
        """Трасса `shepherd` 09.11: `Image.new(...)` в прозе — `literal_eval` дал `Ellipsis`, перевод аргумента в
        текст уронил критический обработчик ленты, настоящий вызов того же сообщения не исполнился. Литерал вне набора
        вызова (`...`, байты, комплексное, множество) — запись кода: исходный текст и дефект «выражение»."""
        loose_json = _code('detector.loose_json')
        for source in ('...', "b'x'", '1j', '{1, 2}', '[1, ...]', '{"a": b"x"}', '{1: "a"}'):
            with self.subTest(source=source):
                call = self.one(f'read_file({source})')
                self.assertEqual(call.arguments, (('#0', source),))
                self.assertIn(self.model.EXPRESSION_VALUE, self.kinds(call))
                for _name, value in call.arguments:
                    loose_json.dump(value)                       # в текст переводится — обработчик не падает
        call = self.one('read_file(["a", 1, None, True], {"k": (1.5,)})')
        self.assertEqual(call.arguments, (('#0', ['a', 1, None, True]), ('#1', {'k': (1.5,)})))
        self.assertEqual(call.defects, ())

    def test_unknown_python_call_is_not_a_call(self):
        self.assertEqual(self.detect('print("x") и len(y)').calls, ())

    def test_yaml_reference_call(self):
        call = self.one('tool: write_file\npath: b.md\ncontent: |\n  строка 1\n  строка 2\n')
        self.assertEqual(call.name, 'write_file')
        self.assertEqual(dict(call.arguments), {'path': 'b.md', 'content': 'строка 1\nстрока 2\n'})   # `|` по YAML хранит последний перевод строки
        self.assertEqual(call.defects, ())

    def test_yaml_unknown_tool_is_data(self):
        self.assertEqual(self.detect('tool: молоток\nвес: 3\n').calls, ())

    def test_yaml_collection_and_literal_have_different_types(self):
        block = '  role: worker\n  value:\n    - "archive.rar"'
        structured = self.one('tool: write_file\ncontent:\n' + block)
        literal = self.one('tool: write_file\ncontent: |-\n' + block)
        self.assertEqual(dict(structured.arguments)['content'], {'role': 'worker', 'value': ['archive.rar']})
        self.assertEqual(dict(literal.arguments)['content'], 'role: worker\nvalue:\n  - "archive.rar"')
        self.assertEqual(structured.defects, ())

    def test_yaml_block_collections_respect_depth_and_step_budget(self):
        from modules.recognizer.detector import loose_yaml
        from modules.recognizer.detector.model import ParseFailure, StepBudget
        text = 'tool: write_file\ncontent:\n  outer:\n    inner:\n      - file.bin'
        for steps, depth in ((1000, 2), (1, 20)):
            with self.subTest(steps=steps, depth=depth), self.assertRaises(ParseFailure):
                loose_yaml.parse_documents(text, StepBudget(steps), depth)

    def test_cline_xml(self):
        call = self.one('<read_file>\n<path>a.txt</path>\n</read_file>')
        self.assertEqual(call.arguments, (('path', 'a.txt'),))

    def test_react(self):
        call = self.one('Thought: надо прочитать\nAction: read_file\nAction Input: {"path": "a.txt"}\nObservation:')
        self.assertEqual(call.arguments, (('path', 'a.txt'),))


class ZonesTest(DetectorCase):
    CALL = '<tool_call>{"name": "read_file", "arguments": {"path": "a"}}</tool_call>'

    def test_closed_thinking(self):
        call = self.one(f'<think>можно было бы {self.CALL}</think>Ответ.')
        self.assertEqual(call.zone, self.model.ZONE_THINKING_CLOSED)

    def test_open_thinking(self):
        call = self.one(f'<think>вызываю {self.CALL}')
        self.assertEqual(call.zone, self.model.ZONE_THINKING_OPEN)

    def test_field_thinking_last_is_open(self):
        report = self.detect(f'вызываю {self.CALL}', fields=['thinking'])
        self.assertEqual(report.calls[0].zone, self.model.ZONE_THINKING_OPEN)

    def test_field_thinking_followed_by_text_is_closed(self):
        report = self.detect(f'вызываю {self.CALL}', 'Готово.', fields=['thinking', None])
        self.assertEqual(report.calls[0].zone, self.model.ZONE_THINKING_CLOSED)

    def test_quote(self):
        call = self.one(f'Пример:\n> {self.CALL}\n')
        self.assertEqual(call.zone, self.model.ZONE_QUOTE)

    def test_fence_with_one_call_is_a_wrapper(self):
        call = self.one('```json\n{"name": "read_file", "arguments": {"path": "a"}}\n```')
        self.assertEqual(call.zone, self.model.ZONE_FENCE_WRAPPER)
        self.assertEqual(self.kinds(call), {self.model.FENCE})

    def test_fence_with_program_is_a_fragment(self):
        call = self.one('```javascript\nconst data = 1;\nfetch(data);\n```')
        self.assertEqual(call.zone, self.model.ZONE_FENCE)


class LiveSamplesTest(DetectorCase):
    """Живые образцы ТЗ §2.6в."""

    def test_sample_1_json_in_fence_instead_of_marker(self):
        text = ('Для получения данных воспользуюсь инструментом.\n```json\n{"name": "fetch", "arguments": {"items": '
                '[{"url": "https://example.com", "method": "GET"}]}}\n```')
        call = self.one(text)
        self.assertEqual(call.name, 'fetch')
        self.assertEqual(call.zone, self.model.ZONE_FENCE_WRAPPER)
        self.assertEqual(dict(call.arguments)['items'], [{'url': 'https://example.com', 'method': 'GET'}])

    def test_sample_2_clean_native(self):
        call = self.one('<tool_call>\n<function=fetch>\n<parameter=items>\n[{"url": "https://example.com"}]\n'
                        '</parameter>\n</function>\n</tool_call>')
        self.assertEqual(call.defects, ())

    def test_sample_3_js_fetch_is_a_fragment(self):
        text = ('```javascript\nconst data = {url: "https://example.com"};\nfetch(data);\n```')
        call = self.one(text)
        self.assertEqual(call.name, 'fetch')
        self.assertEqual(call.zone, self.model.ZONE_FENCE)


class TakenSpansTest(DetectorCase):
    """Занятые участки сообщения (что уже стало вызовом или потугой): проверка «позиция внутри занятого» — по
    объединению участков, участки могут вкладываться и перекрываться (самолокализация начинает участок до уже
    найденного маркера). Число участков не делает детекцию квадратичной."""

    def test_membership_is_the_union_of_spans(self):
        core = _code('detector.core')
        taken = core.TakenSpans()
        for span in ((10, 20), (30, 40), (5, 35), (50, 60), (60, 70), (100, 101)):
            taken.add(span)
        covered = {position for start, end in ((10, 20), (30, 40), (5, 35), (50, 60), (60, 70), (100, 101))
                   for position in range(start, end)}
        for position in range(0, 120):
            self.assertEqual(taken.covers(position), position in covered, position)

    def test_thousands_of_markers_finish(self):
        report = self.detect('<tool_call>{}</tool_call>' * 7900)
        self.assertEqual(report.calls, ())
        self.assertEqual(len(report.attempts), 7900)

    def test_thousands_of_bare_calls_finish(self):
        report = self.detect('read_file("x") ' * 13000)
        self.assertEqual(len(report.calls), 13000)


class DeterminismTest(DetectorCase):
    def test_same_text_same_report(self):
        text = ('<think>x</think><tool_call>{"name": "read_file", "arguments": {"path": "a",}}</tool_call>\n'
                'read_file("b")\n<tool_call>{"name": "fetch", "arguments": {"url": "оборв')
        self.assertEqual(self.detect(text), self.detect(text))



class LostArgumentsTest(DetectorCase):
    """Аргументы не теряются молча (трасса porridge 03.11, письмо модуля графов 03.11): JSON внутри `<function=ИМЯ>`
    (Qwen3.8 смешал колею Qwen3-Coder с записью JSON), открывающий тег без `>`, пустой блочный скаляр перед следующим
    аргументом (так печатает пустую строку генератор вызова ядра)."""

    def test_json_inside_xml_function_is_read_as_arguments_with_a_defect(self):
        call = self.one('<tool_call>\n<function=write_file>\n{"path": "a.txt", "text": "x"}\n</parameter>\n'
                        '</function>\n</tool_call>')
        self.assertEqual(call.name, 'write_file')
        self.assertEqual(call.arguments, (('path', 'a.txt'), ('text', 'x')))
        self.assertIn(self.model.FOREIGN_ARGUMENTS, self.kinds(call))
        self.assertIn(self.model.TRAILING_TEXT, self.kinds(call), 'хвост </parameter> после JSON — дефект')

    def test_function_tag_without_closing_bracket_keeps_the_name(self):
        call = self.one('<tool_call>\n<function=write_file\n{"path": "a.txt", "text": "x"}\n</function>\n</tool_call>')
        self.assertEqual(call.name, 'write_file')
        self.assertEqual(call.arguments, (('path', 'a.txt'), ('text', 'x')))
        self.assertIn(self.model.MISSING_CLOSE_TAG, self.kinds(call))

    def test_body_that_is_neither_parameters_nor_json_is_not_a_silent_empty_call(self):
        report = self.detect('<tool_call>\n<function=write_file>\npath is a.txt\n</function>\n</tool_call>')
        self.assertFalse([call for call in report.calls if call.arguments == ()], report)

    def test_empty_block_scalar_does_not_swallow_the_next_argument(self):
        call = self.one('tool: write_file\npath: a.txt\ntext: |-\n\nmode: append\n')
        self.assertEqual(call.arguments, (('path', 'a.txt'), ('text', ''), ('mode', 'append')))

    def test_prose_after_a_filled_block_scalar_is_still_prose(self):
        call = self.one('tool: write_file\npath: a.txt\ntext: |-\n  hello\n\nИтог: записал файл.\n')
        self.assertEqual(call.arguments, (('path', 'a.txt'), ('text', 'hello')))



class AttributeLinesTest(DetectorCase):
    """Запись аргументов строками `ключ="значение"` внутри XML-обёртки (трассы ibis и baku 03.11; решение владельца
    03.11 — понимать её): одна общая читалка тела для всех трёх обёрток — теги-параметры, затем строки `ключ="…"`,
    затем объект JSON; иное — не вызов, молча пустым не выходит."""

    def check(self, text, arguments):
        call = self.one(text)
        self.assertEqual(call.name, 'write_file')
        self.assertEqual(call.arguments, arguments)
        self.assertIn(self.model.FOREIGN_ARGUMENTS, self.kinds(call))
        return call

    def test_name_tag_inside_tool_call_marker(self):
        self.check('Пробую:\n\n<tool_call>\n<write_file>\npath="a.txt"\ntext="x"\n</write_file>',
                   (('path', 'a.txt'), ('text', 'x')))

    def test_name_tag_without_marker(self):
        self.check('<write_file>\npath="a.txt"\ntext="x"\n</write_file>', (('path', 'a.txt'), ('text', 'x')))

    def test_function_wrapper(self):
        self.check('<tool_call>\n<function=write_file>\npath="a.txt"\n</function>\n</tool_call>', (('path', 'a.txt'),))

    def test_value_spans_lines_and_keeps_inner_quotes(self):
        self.check('<write_file>\npath="a.txt"\ntext="Задача: «x» и "y"\nвторая строка"\n</write_file>',
                   (('path', 'a.txt'), ('text', 'Задача: «x» и "y"\nвторая строка')))

    def test_body_of_prose_is_not_a_silent_empty_call(self):
        report = self.detect('<write_file>\nnothing to see here\n</write_file>')
        self.assertFalse([call for call in report.calls if call.arguments == ()], report)


if __name__ == '__main__':
    unittest.main()
