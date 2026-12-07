# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Настройки, которые канон объявил настройками (арх модуля §13, §5а; письмо канонической сессии 21.10): таблица
штрафов `[detector.penalties]` и нормализации `[[detector.normalizations]]` — живут в `settings.toml`, а не в коде.
Новый формат вызова — строка настроек. Порог накопителя замечаний `[remarks].debt_threshold` и предел выдачи
цепочки прав `[rights].max_grants` — тоже настройки (решение архитектора 22.10: все числа модуля — в настройках).
Шаблон заглушки секрета `[secrets].stub_template` — люк переопределения: ключа в файле поставки нет, дефолт схемы
берёт единственный текст системы из реестра служебных текстов ядра (ТЗ `TZ_secret_placeholder_single_source`,
решение владельца 15.11)."""
import importlib
import os
import tomllib
import unittest

from kernel.language import pick_text
from kernel.tools import SECRET_PLACEHOLDER, SECRET_PLACEHOLDER_MARKER, is_secret_placeholder
from tests.stand.recognizer._support import MODULE, SOURCE_DIR, RecognizerStandCase, package, settings
from tests.stand.recognizer.test_catalog_stand import texts_pieces

KNOWN = frozenset(('read_file', 'write_file'))

#: Стартовые множители справочного блока §3.5 арх модуля — дословно.
CANON_PENALTIES = {
    'fence': 0.99, 'trailing_comma': 0.98, 'trailing_text': 0.98, 'name_normalized': 0.97, 'python_literals': 0.95,
    'double_serialized': 0.93, 'missing_open': 0.9, 'foreign_marker': 0.85, 'missing_close_tag': 0.85,
    'arg_renamed_tokens': 0.85, 'in_thinking': 0.8, 'name_typo': 0.8, 'name_tokens': 0.75, 'glued_arguments': 0.7,
    'closed_brackets': 0.6, 'arg_renamed_edit': 0.6, 'arg_unknown': 0.6, 'arg_missing': 0.5, 'expression_value': 0.5,
}
#: Заглушка секрета — дословно текст реестра служебных текстов ядра (`SECRET_PLACEHOLDER`), один на систему и без
#: вариативности; пин сверяется с константой в `test_the_kernel_text_and_the_luk_default_share_one_marker`.
CANON_STUB = {'en': '<SYSTEM-EDITED HISTORY — THIS IS A PLACEHOLDER, NOT THE VALUE YOU SENT. THE TOOL RECEIVED '
                    'THE REAL SECRET. DO NOT RE-SEND THIS TEXT, RE-SEND THE REAL VALUE FROM THE TASK>'}


def _code(name):
    package()
    return importlib.import_module(f'modules.{MODULE}.{name}')


def _raw_settings():
    with open(os.path.join(SOURCE_DIR, 'settings.toml'), 'rb') as handle:
        return tomllib.load(handle)


def _section_lines(section):
    """Строки секции `settings.toml` от заголовка до следующего заголовка — для проверки разметки `#@`."""
    with open(os.path.join(SOURCE_DIR, 'settings.toml'), encoding='utf-8') as handle:
        lines = handle.read().split('\n')
    start = lines.index(f'[{section}]') + 1
    out = []
    for line in lines[start:]:
        if line.startswith('['):
            break
        out.append(line)
    return out


class PenaltiesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.model = _code('detector.model')
        cls.algorithm = _code('scoring.algorithm')
        cls.penalties = settings().detector.penalties

    def test_table_lives_in_settings_and_covers_every_defect_kind(self):
        self.assertEqual(set(self.penalties), set(self.model.DEFECT_KINDS))
        self.assertFalse(hasattr(self.model, 'DEFAULT_PENALTIES'), 'умолчаний штрафов в коде нет')

    def test_starting_values_are_the_canon_ones(self):
        for kind, value in CANON_PENALTIES.items():
            self.assertEqual(self.penalties[kind], value, kind)

    def test_every_penalty_is_marked_up_for_the_interface(self):
        lines = _section_lines('detector.penalties')
        keys = [index for index, line in enumerate(lines) if line and not line.startswith('#') and '=' in line]
        self.assertEqual(len(keys), len(self.model.DEFECT_KINDS))
        for index in keys:
            self.assertTrue(lines[index - 1].startswith('#@'), f'нет разметки над «{lines[index]}»')

    def test_scorer_takes_the_table_from_settings(self):
        table = dict(self.penalties, name_typo=0.5)
        scorer = self.algorithm.FastCallScorer(table)
        self.assertEqual(scorer.penalty(self.model.NAME_TYPO), 0.5)

    def test_incomplete_table_is_refused_with_the_missing_kinds(self):
        table = dict(self.penalties)
        del table['fence']
        with self.assertRaises(self.algorithm.PenaltyTableError) as caught:
            self.algorithm.FastCallScorer(table)
        self.assertIn('fence', str(caught.exception))

    def test_unknown_kind_and_value_out_of_range_are_refused(self):
        with self.assertRaises(self.algorithm.PenaltyTableError):
            self.algorithm.FastCallScorer(dict(self.penalties, fenze=0.5))
        with self.assertRaises(self.algorithm.PenaltyTableError):
            self.algorithm.FastCallScorer(dict(self.penalties, fence=1.5))


class DetectorFromSettings(unittest.TestCase):
    """Детектор, собранный из настроек модуля (как его собирает `init`)."""

    @classmethod
    def setUpClass(cls):
        cls.model = _code('detector.model')
        cls.core = _code('detector.core')
        cls.normalize = _code('detector.normalize')
        cls.dialects = _code('detector.dialects')
        cls.schema = _code('schema')
        cls.config = settings()

    def detector(self, normalizations=None):
        detector = self.config.detector
        rules = detector.normalizations if normalizations is None else normalizations
        return self.core.Detector(detector.localizers, self.config.zones.thinking, rules,
                                  max_steps_per_region=detector.max_steps_per_region,
                                  max_steps_per_message=detector.max_steps_per_message,
                                  max_nesting=detector.max_nesting)

    def calls(self, text, normalizations=None):
        segments = (self.model.Segment(0, text, None),)
        return self.detector(normalizations).detect(segments, lambda name: name if name in KNOWN else None).calls

    def one(self, text, normalizations=None):
        calls = self.calls(text, normalizations)
        self.assertEqual(len(calls), 1, text)
        return calls[0]

    def rule(self, **fields):
        return self.schema.NormalizationSettings(**fields)


class NormalizationsTest(DetectorFromSettings):
    def test_gemma_and_glm_rules_are_settings_rows(self):
        formats = [rule.format for rule in self.config.detector.normalizations]
        self.assertIn('gemma', formats)
        self.assertIn('glm', formats)
        self.assertFalse(hasattr(self.dialects, 'decode_gemma'), 'декодер Gemma в коде не живёт')
        self.assertFalse(hasattr(self.dialects, 'decode_arg_kv'), 'декодер GLM в коде не живёт')

    def test_gemma_nested_value_and_quotes_inside_string(self):
        call = self.one('<|tool_call>call:write_file{path:<|"|>a, "b".txt<|"|>,options:{mode:<|"|>w<|"|>,n:2}}'
                        '<tool_call|>')
        self.assertEqual(call.name, 'write_file')
        self.assertEqual(call.arguments, (('path', 'a, "b".txt'), ('options', {'mode': 'w', 'n': 2})))
        self.assertEqual(call.defects, ())

    def test_glm_value_keeps_its_indentation(self):
        call = self.one('<tool_call>write_file\n<arg_key>content</arg_key>\n<arg_value>    def f():\n        pass\n'
                        '</arg_value>\n<arg_key>path</arg_key><arg_value>a.py</arg_value>\n</tool_call>')
        self.assertEqual(call.arguments, (('content', '    def f():\n        pass\n'), ('path', 'a.py')))
        self.assertEqual(call.defects, ())

    def test_a_new_format_is_a_settings_row(self):
        toy = self.rule(format='toy', pattern='CALL {name} WITH ', to='json', markers=['<tool_call>'])
        rules = list(self.config.detector.normalizations) + [toy]
        call = self.one('<tool_call>CALL read_file WITH {"path": "a.txt"}</tool_call>', rules)
        self.assertEqual((call.name, call.arguments, call.defects), ('read_file', (('path', 'a.txt'),), ()))

    def test_without_rules_glm_is_not_understood(self):
        text = '<tool_call>read_file<arg_key>path</arg_key><arg_value>a.txt</arg_value></tool_call>'
        self.assertEqual(len(self.calls(text)), 1)
        self.assertEqual(self.calls(text, ()), ())

    def test_format_outside_its_markers_is_a_foreign_marker(self):
        call = self.one('<|tool_call>read_file<arg_key>path</arg_key><arg_value>a.txt</arg_value><tool_call|>')
        self.assertEqual({defect.kind for defect in call.defects}, {self.model.FOREIGN_MARKER})

    def test_malformed_rules_are_refused_at_build(self):
        for bad in (self.rule(format='x', pattern='{name}', to='yaml', pair=['<k>', '</k>']),
                    self.rule(format='x', pattern='{name}', to='xml'),
                    self.rule(format='x', pattern='', to='json'),
                    self.rule(format='x', pattern='{name}', to='json', defect='no_such_kind')):
            with self.assertRaises(self.normalize.NormalizationError, msg=repr(bad)):
                self.detector([bad])


class GlueTest(DetectorFromSettings):
    """Склейка соседних аргументов формата пар — только по схеме тула (арх §5а «Починки как у серверов»): ключ
    следующего аргумента, приклеенный к хвосту значения, расклеивается при сопоставлении с тулом, у которого такой
    аргумент есть и ещё не назван."""

    GLUED = ('<tool_call>write_file<arg_key>content</arg_key><arg_value>print(1)\npath<arg_value>src/main.py'
             '</arg_value></tool_call>')

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.algorithm = _code('scoring.algorithm')
        cls.scorer = cls.algorithm.FastCallScorer(cls.config.detector.penalties)

    def tool(self, *names):
        argument = type('Arg', (), {})
        arguments = []
        for name in names:
            item = argument()
            item.name, item.optional = name, False
            arguments.append(item)
        info = type('Tool', (), {})()
        info.name, info.aliases, info.arguments = 'write_file', (), tuple(arguments)
        return info

    def test_glued_key_is_split_by_the_schema(self):
        call = self.one(self.GLUED)
        match = self.scorer.score(call, (self.tool('content', 'path'),))[0]
        self.assertEqual(dict(match.arguments), {'content': 'print(1)', 'path': 'src/main.py'})
        self.assertIn(self.model.GLUED_ARGUMENTS, {defect.kind for defect in match.defects})
        self.assertAlmostEqual(match.similarity, self.config.detector.penalties['glued_arguments'])

    def test_without_such_argument_in_schema_the_value_stays_whole(self):
        call = self.one(self.GLUED)
        match = self.scorer.score(call, (self.tool('content'),))[0]
        self.assertEqual(dict(match.arguments), {'content': 'print(1)\npath<arg_value>src/main.py'})
        self.assertNotIn(self.model.GLUED_ARGUMENTS, {defect.kind for defect in match.defects})

    def test_other_formats_are_never_unglued(self):
        call = self.one('<tool_call>{"name": "write_file", "arguments": {"content": "x path<arg_value>y"}}</tool_call>')
        match = self.scorer.score(call, (self.tool('content', 'path'),))[0]
        self.assertEqual(dict(match.arguments).get('content'), 'x path<arg_value>y')


class SecretStubTest(RecognizerStandCase):
    """Заглушка секретного аргумента: единственный источник текста — реестр служебных текстов ядра, а
    `[secrets].stub_template` — люк переопределения с дефолтом из него (концепт «Секретные аргументы тулов»;
    ТЗ `TZ_secret_placeholder_single_source`, решение владельца 15.11)."""

    def test_the_default_is_the_kernel_text_and_the_key_is_not_in_the_file(self):
        self.assertEqual(settings().secrets.stub_template, CANON_STUB)
        self.assertNotIn('secrets', _raw_settings(),
                         'ключа в файле поставки нет: копия текста ядра в настройках — это второй источник')
        for language in ('en',):
            with open(os.path.join(SOURCE_DIR, 'banks', f'{language}.toml'), 'rb') as handle:
                self.assertNotIn('secret_stub', tomllib.load(handle)['texts'], 'шаблон заглушки — не в банках')

    def test_the_kernel_text_and_the_luk_default_share_one_marker(self):
        """Скрепка: текст ядра и дефолт люка не разошлись и не обзавелись вариативностью — иначе в ленте несколько
        образцов одного и того же, и модель возвращает их как значение (трасса `larch_20261114_131021`)."""
        self.assertEqual(CANON_STUB, dict(SECRET_PLACEHOLDER))
        for template in settings().secrets.stub_template.values():
            self.assertIn(SECRET_PLACEHOLDER_MARKER, template)
            self.assertTrue(is_secret_placeholder(template), 'дефолт люка обязан узнаваться предикатом ядра')
        self.assertTrue(all('|' not in line for line in CANON_STUB.values()), 'вариативности у заглушки нет')

    def test_the_stub_is_one_line_for_every_bank_language(self):
        """Языков у заглушки меньше, чем банков модуля: английский текст годится и русскому банку (иначе модуль не
        грузился бы, стоило тексту ядра остаться на одном языке)."""
        templates = {language: pick_text(settings().secrets.stub_template, language) for language in ('ru', 'en')}
        self.assertEqual(set(templates.values()), {CANON_STUB['en']})

    def test_stub_text_comes_from_the_settings_template(self):
        texts = self.code('texts')
        stub = texts.text(texts.SECRET_STUB)
        pieces = texts_pieces(pick_text(CANON_STUB, texts.language()))
        rest = stub
        for options in pieces:
            for option in sorted(options, key=len, reverse=True):
                if rest.startswith(option):
                    rest = rest[len(option):]
                    break
            else:
                self.fail(f'заглушка {stub!r} не из шаблона настроек')
        self.assertEqual(rest, '')


class LimitsTest(RecognizerStandCase):
    """Числа, которые раньше жили в коде: порог накопителя замечаний и предел выдачи цепочки прав."""

    def test_both_numbers_live_in_settings_with_markup(self):
        self.assertEqual((settings().remarks.debt_threshold, settings().rights.max_grants), (1.0, 65536))
        raw = _raw_settings()
        self.assertEqual((raw['remarks']['debt_threshold'], raw['rights']['max_grants']), (1.0, 65536))
        for section, key in (('remarks', 'debt_threshold'), ('rights', 'max_grants')):
            lines = _section_lines(section)
            at = [i for i, line in enumerate(lines) if line.startswith(f'{key} =')][0]
            self.assertTrue(any(line.startswith('#@ title') for line in lines[max(0, at - 4):at]), key)
        self.assertFalse(hasattr(self.code('public.api'), 'MAX_GRANTS'), 'предела в коде нет')

    def test_the_accumulator_reads_its_threshold_from_settings(self):
        state, notes = self.code('state'), self.code('remarks.notes')
        agent = self.agent()
        old = state.SETTINGS.remarks.debt_threshold
        try:
            state.SETTINGS.remarks.debt_threshold = 0.1905
            self.assertTrue(notes.owe(state.CTX, agent, 0.8), 'долг 0.2 ≥ порога 0.1905 — замечание')
            state.SETTINGS.remarks.debt_threshold = 9.05
            self.assertFalse(notes.owe(state.CTX, agent, 0.0), 'долг 1.0 < порога 9.05 — молчание')
        finally:
            state.SETTINGS.remarks.debt_threshold = old

    def test_grants_chain_is_limited_by_the_setting(self):
        state, api = self.code('state'), self.code('public.api')
        self.register_tool('read_file')
        agent = self.agent()
        self.right(agent, 'read_file')
        self.right(agent, 'read_file', extended=True)
        old = state.SETTINGS.rights.max_grants
        try:
            self.assertEqual(len(api.recognizer_get_tool_grants_chain(agent, 'read_file')), 2)
            state.SETTINGS.rights.max_grants = 1
            self.assertEqual(len(api.recognizer_get_tool_grants_chain(agent, 'read_file')), 1)
        finally:
            state.SETTINGS.rights.max_grants = old


if __name__ == '__main__':
    unittest.main()


class AttachmentDefaultTest(unittest.TestCase):
    def test_path_repair_is_disabled_in_schema_and_shipped_settings(self):
        self.assertFalse(_code('schema').AttachmentSettings().allow_paths_instead_of_chunks)
        self.assertFalse(settings().attachments.allow_paths_instead_of_chunks)
        self.assertFalse(_raw_settings()['attachments']['allow_paths_instead_of_chunks'])
