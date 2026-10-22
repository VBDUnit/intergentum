# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Fuzz детектора и оценки вызова (ТЗ 2.3 §7 «Fuzz»; `general-coding` §13.4): случайные и битые тексты — мутации
корпуса всех семейств маркеров и чистый шум — дают отчёт (вызовы и потуги), а не чужое исключение; на одном тексте
исход один; потуга называет причину из перечня; оценка разобранного вызова не падает. Свойства нормализаций: пары и
строки формата доходят до аргументов без потерь. Худшие входы ресерча (§2.6б) — функционально, без порогов времени
(пороги — медленный слой `tests/soak/recognizer/`).

Генератор детерминирован (seed): падение воспроизводится тем же прогоном."""
import importlib
import unittest

from tests._support import world
from tests.stand.recognizer._support import MODULE, package, settings

KNOWN = frozenset(('read_file', 'write_file', 'fetch', 'login'))
SEED = 19920905
ROUNDS = 1992

#: Корпус — по строке на семейство маркеров и починку (как в стенде детектора).
CORPUS = (
    '<tool_call>\n{"name": "read_file", "arguments": {"path": "a.txt"}}\n</tool_call>',
    '<tool_call>\n<function=read_file>\n<parameter=path>\na.txt\n</parameter>\n</function>\n</tool_call>',
    '<tool_call>read_file\n<arg_key>path</arg_key>\n<arg_value>a.txt</arg_value>\n</tool_call>',
    '<minimax:tool_call>\n<invoke name="read_file">\n<parameter name="path">a.txt</parameter>\n</invoke>\n'
    '</minimax:tool_call>',
    '[TOOL_CALLS]read_file[ARGS]{"path": "a.txt"}',
    '[TOOL_CALLS][{"name": "read_file", "arguments": {"path": "a.txt"}}]',
    '<|python_tag|>{"name": "read_file", "parameters": {"path": "a.txt"}}<|eom_id|>',
    '<|tool_calls_section_begin|><|tool_call_begin|>functions.read_file:0<|tool_call_argument_begin|>'
    '{"path": "a.txt"}<|tool_call_end|><|tool_calls_section_end|>',
    '<｜tool▁calls▁begin｜><｜tool▁call▁begin｜>function<｜tool▁sep｜>read_file\n```json\n{"path": "a.txt"}\n```'
    '<｜tool▁call▁end｜><｜tool▁calls▁end｜>',
    '<|start|>assistant<|channel|>commentary to=functions.read_file <|constrain|>json<|message|>{"path": "a.txt"}'
    '<|call|>',
    '<|tool_call>call:read_file{path:<|"|>a.txt<|"|>}<tool_call|>',
    '<|tool_call>call:read_file(path="a.txt")<tool_call|>',
    '<|tools_prefix|>[{"name": "read_file", "arguments": {"path": "a.txt"}}]<|tools_suffix|>',
    '```tool_call\n{"name": "read_file", "arguments": {"path": "a.txt"}}\n```',
    "<tool_call>{'name': 'read_file', 'arguments': {'path': 'a', 'x': True,}}</tool_call>",
    '<think>думаю</think>\nread_file("a.txt")\ntool: write_file\ncontent: |\n  x\n  y\npath: b.md\n',
    'Action: read_file\nAction Input: {"path": "a.txt"}',
    '<read_file><path>a.txt</path></read_file>',
    '{"name": "fetch", "arguments": "{\\"url\\": \\"http://x\\"}"}',
)
#: Чем мутировать: структурные символы всех колей и куски маркеров.
NOISE = ('{', '}', '[', ']', '(', ')', '"', "'", '\\', ':', ',', '\n', '\t', '<', '>', '/', '|', '`', '#', '-',
         '<tool_call>', '</tool_call>', '<|"|>', '<arg_key>', '</arg_value>', '[ARGS]', '<think>', '</think>',
         'read_file', 'tool: ', '---\n', '```', 'Action:', '<function=', '</parameter>', 'None', '\x00', 'ё')


def _code(name):
    package()
    return importlib.import_module(f'modules.{MODULE}.{name}')


def _mutate(rng, text):
    for _ in range(rng.randint(1, 4)):
        roll = rng.random()
        at = rng.randint(0, len(text))
        if roll < 0.25:
            text = text[:at]                                         # обрыв
        elif roll < 0.5:
            text = text[:at] + text[at + rng.randint(1, 5):]         # выпало
        elif roll < 0.8:
            text = text[:at] + rng.choice(NOISE) + text[at:]         # вставка
        else:
            other = rng.randint(0, len(text))
            text = text[:at] + text[min(at, other):max(at, other)] + text[at:]   # повтор куска
    return text


class FuzzCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.model = _code('detector.model')
        core = _code('detector.core')
        cls.algorithm = _code('scoring.algorithm')
        config = settings()
        detector = config.detector
        cls.detector = core.Detector(detector.localizers, config.zones.thinking, detector.normalizations,
                                     max_steps_per_region=detector.max_steps_per_region,
                                     max_steps_per_message=detector.max_steps_per_message,
                                     max_nesting=detector.max_nesting)
        cls.scorer = cls.algorithm.FastCallScorer(detector.penalties)
        cls.reasons = {getattr(cls.model, name) for name in dir(cls.model) if name.startswith('FAIL_')}
        cls.tools = (_tool('read_file', 'path', 'encoding'), _tool('write_file', 'content', 'path'),
                     _tool('fetch', 'url'), _tool('login', 'user', 'password'))

    def detect(self, text):
        return self.detector.detect((self.model.Segment(0, text, None),), lambda name: name if name in KNOWN else None)

    def check(self, text):
        report = self.detect(text)
        self.assertIsInstance(report, self.model.Report, repr(text[:200]))
        unknown = sorted({attempt.reason for attempt in report.attempts} - self.reasons)
        if unknown:                                          # сообщение — только при провале: текст бывает 200 КБ
            self.fail(f'причины потуг вне перечня {unknown}: {text[:200]!r}')
        for call in report.calls:
            self.assertIsInstance(call.name, str)
            self.scorer.score(call, self.tools)
        return report


def _tool(name, *arguments):
    tool = type('Tool', (), {})()
    tool.name, tool.aliases = name, ()
    tool.arguments = tuple(_argument(item) for item in arguments)
    return tool


def _argument(name):
    argument = type('Arg', (), {})()
    argument.name, argument.optional = name, False
    return argument


class MutationFuzzTest(FuzzCase):
    def test_mutated_calls_give_a_report_not_a_foreign_exception(self):
        rng = world.seeded_random(SEED)
        for _ in range(ROUNDS):
            self.check(_mutate(rng, rng.choice(CORPUS)))

    def test_one_text_one_report(self):
        rng = world.seeded_random(SEED + 1)
        for _ in range(ROUNDS // 8):
            text = _mutate(rng, rng.choice(CORPUS))
            self.assertEqual(self.detect(text), self.detect(text), repr(text))

    def test_noise_gives_a_report(self):
        rng = world.seeded_random(SEED + 2)
        for _ in range(ROUNDS):
            text = ''.join(rng.choice(NOISE) for _ in range(rng.randint(0, 64)))
            self.check(text)

    def test_glued_corpus_gives_a_report(self):
        rng = world.seeded_random(SEED + 3)
        for _ in range(ROUNDS // 8):
            text = '\n'.join(_mutate(rng, rng.choice(CORPUS)) for _ in range(rng.randint(2, 9)))
            self.check(text)


class NormalizationPropertiesTest(FuzzCase):
    """Пары и строки формата доходят до аргументов как есть: отступы, кавычки, переводы строк, угловые скобки."""

    ALPHABET = ('a', 'Я', ' ', '  ', '\n', '\t', '"', "'", '\\', '{', '}', ',', ':', '<', '>', '/', '#', '|', '0')

    def value(self, rng):
        return ''.join(rng.choice(self.ALPHABET) for _ in range(rng.randint(0, 24)))

    def test_glm_pairs_round_trip(self):
        rng = world.seeded_random(SEED + 4)
        for _ in range(ROUNDS // 4):
            pairs = tuple((f'k{index}', self.value(rng)) for index in range(rng.randint(1, 4)))
            body = ''.join(f'<arg_key>{key}</arg_key><arg_value>{value}</arg_value>' for key, value in pairs)
            report = self.check(f'<tool_call>write_file{body}</tool_call>')
            self.assertEqual(len(report.calls), 1, body)
            self.assertEqual(report.calls[0].arguments, pairs, body)

    def test_gemma_strings_round_trip(self):
        rng = world.seeded_random(SEED + 5)
        for _ in range(ROUNDS // 4):
            pairs = tuple((f'k{index}', self.value(rng)) for index in range(rng.randint(1, 4)))
            body = ','.join(f'{key}:<|"|>{value}<|"|>' for key, value in pairs)
            report = self.check(f'<|tool_call>call:write_file{{{body}}}<tool_call|>')
            self.assertEqual(len(report.calls), 1, body)
            self.assertEqual(report.calls[0].arguments, pairs, body)
            self.assertEqual(report.calls[0].defects, (), body)


class ReferenceYamlTest(FuzzCase):
    """Вызов, напечатанный эталонной печатью ядра, колея YAML разбирает без потерь и без дефектов (ТЗ
    `TZ_kernel_cascade_yaml` К7): общий отступ, хвостовые переводы строк, строки из пробелов, табы, `---` в значении."""

    HARD = ('    def f():\n        pass', '    def f():\n        pass\n', 'a\n\n\n', '\n', '\n\nx', '  x',
            'a\n   \nb', 'line\twith\ttabs\n\tindented by tab', '---\ntitle: x\n---\nbody', '\t', '   \n',
            '#not a comment\n  # neither', '- not a list\n- item')

    def printed(self, content):
        from kernel.tools.printing import format_tool_call
        return format_tool_call('write_file', (('path', 'a.py'), ('content', content)))

    def test_hard_values(self):
        for content in self.HARD:
            text = self.printed(content)
            call = self.check(text).calls
            self.assertEqual(len(call), 1, repr(text))
            self.assertEqual(call[0].arguments, (('path', 'a.py'), ('content', content)), repr(text))
            self.assertEqual(call[0].defects, (), repr(text))

    def test_random_values(self):
        rng = world.seeded_random(SEED + 6)
        alphabet = ('a', 'Я', ' ', '  ', '\t', '\n', '\n\n', '-', '#', ':', '|', '---', '"', "'")
        for _ in range(ROUNDS // 4):
            content = ''.join(rng.choice(alphabet) for _ in range(rng.randint(1, 24)))
            calls = self.check(self.printed(content)).calls
            self.assertEqual(len(calls), 1, repr(content))
            self.assertEqual(dict(calls[0].arguments).get('content'), content, repr(self.printed(content)))


class WorstInputsTest(FuzzCase):
    """Худшие входы ресерча (§2.6б): 199205 байт `[`, `"\\`, `a` — в маркере и без; вложенность 10⁵; тысячи
    маркеров и вызовов в одном сообщении. Заканчиваются отчётом; время — в медленном слое."""

    SIZE = 199205

    def test_long_runs_in_a_marker_and_bare(self):
        for body in ('[' * self.SIZE, '"\\' * (self.SIZE // 2), 'a' * self.SIZE):
            for text in ('<tool_call>' + body, body):
                report = self.check(text)
                self.assertEqual(report.calls, ())

    def test_deep_nesting_stops_at_the_ceiling(self):
        report = self.check('<tool_call>' + '{"a":' * 100000)
        self.assertEqual([attempt.reason for attempt in report.attempts], [self.model.FAIL_NESTING])
        self.assertEqual(self.check('read_file(' + '[' * 100000 + ')').calls, ())


if __name__ == '__main__':
    unittest.main()
