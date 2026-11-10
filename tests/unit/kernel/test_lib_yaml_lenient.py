# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""YAML ядра, лояльный режим (решение владельца 10.11, трасса `stable`: описание графа отвергнуто за двоеточие внутри
значения). Три режима: строгий (урезанный, для текстов системы), обычный (YAML 1.2 по стандарту), лояльный (обычный
плюс поблажки к однозначным ошибкам модели).

Поблажки — только там, где у стандартного YAML другого смысла нет (стандарт отвергает), поэтому правильный YAML
лояльный режим читает ровно как обычный:
- двоеточие в значении: после `ключ: ` на той же строке `: ` — текст;
- кавычки: значение в кавычках не закрыто или за закрывающей кавычкой на той же строке ещё текст — весь остаток
  строки текстом, как написан (кавычки — часть текста)."""

from kernel.lib import yaml
from kernel.lib.yaml import YamlError
from tests.base import FmaosTestCase

#: Описание графа из трассы `stable` (двоеточие внутри значения `description`).
GRAPH = '''nodes:
  - name: host
    prompt: |
      Ты ведущий шарад.
  - name: guesser
    prompt: |
      Ты игрок.
links:
  - between: ["{{self}}", host]
    direction: forward
    description: старт игры: ведущему — начать шарады
  - between: [host, guesser]
    direction: both
    description: подсказки ведущего игроку; игрок может ответить «принял»
'''


def lenient(text):
    return yaml.load(text, lenient=True)


class ColonInValueTest(FmaosTestCase):
    def test_the_graph_of_the_trace_loads(self):
        with self.assertRaises(YamlError):
            yaml.load(GRAPH)
        graph = lenient(GRAPH)
        self.assertEqual(graph['links'][0]['description'], 'старт игры: ведущему — начать шарады')
        self.assertEqual(graph['links'][0]['between'], ['{{self}}', 'host'])
        self.assertEqual(graph['nodes'][1], {'name': 'guesser', 'prompt': 'Ты игрок.\n'})

    def test_several_colons_and_a_comment(self):
        self.assertEqual(lenient('a: x: y: z # заметка\nb: 1\n'), {'a': 'x: y: z', 'b': 1})

    def test_a_sequence_item(self):
        self.assertEqual(lenient('- name: host: big\n- name: small\n'), [{'name': 'host: big'}, {'name': 'small'}])

    def test_a_colon_on_a_continuation_line_is_still_an_error(self):
        """Поблажка — только на строке ключа: строка продолжения с `: ` двусмысленна (вложенный ключ?) — ошибка."""
        with self.assertRaises(YamlError):
            lenient('a: x\n  b: c\n')

    def test_flow_collections_are_untouched(self):
        self.assertEqual(lenient('a: {b: c, d: [1, 2]}\n'), {'a': {'b': 'c', 'd': [1, 2]}})


class QuotesTest(FmaosTestCase):
    def test_an_unclosed_quote_is_text_to_the_end_of_the_line(self):
        text = 'a: "старт игры\nb: 1\n'
        with self.assertRaises(YamlError):
            yaml.load(text)
        self.assertEqual(lenient(text), {'a': '"старт игры', 'b': 1})

    def test_text_after_the_closing_quote_is_text(self):
        text = 'a: "старт" игры\nb: 2\n'
        with self.assertRaises(YamlError):
            yaml.load(text)
        self.assertEqual(lenient(text), {'a': '"старт" игры', 'b': 2})

    def test_an_apostrophe_inside_single_quotes(self):
        self.assertEqual(lenient("a: 'it's fine'\nb: 3\n"), {'a': "'it's fine'", 'b': 3})

    def test_a_quote_closed_on_a_later_line_by_a_neighbour_falls_back(self):
        """Незакрытая кавычка «закрылась» кавычкой соседа — за ней мусор: строка — текстом, сосед — сам по себе."""
        self.assertEqual(lenient('a: "x\nb: "y"\n'), {'a': '"x', 'b': 'y'})


class StandardIsUnchangedTest(FmaosTestCase):
    DOCUMENTS = (
        'a: 1\nb: [x, y]\nc: {d: e}\n',
        'a: "x\n  y"\nb: 1\n',
        "a: 'it''s'\n",
        'a: |\n  line: one\n  two\nb: >-\n  folded: text\n',
        '- a: b\n  c: d\n- e\n',
        'key: value # comment\nurl: http://example.com:8080/x\n',
        'a: "quoted: with colon"\nb: plain\n',
        '? complex\n: value\n',
        'a: &x 1\nb: *x\n',
    )

    def test_valid_yaml_reads_the_same(self):
        for text in self.DOCUMENTS:
            with self.subTest(text=text):
                self.assertEqual(lenient(text), yaml.load(text))

    def test_strict_and_lenient_together_are_refused(self):
        with self.assertRaises(ValueError):
            yaml.load('a: 1\n', schema='strict', lenient=True)

    def test_load_all_takes_the_mode_too(self):
        self.assertEqual(yaml.load_all('a: x: y\n---\nb: 1\n', lenient=True), ({'a': 'x: y'}, {'b': 1}))
