# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.9 §3 п.9: встроенные утверждения — по тесту на каждое имя каталога 042_builtin (записка §8).

Таблица `CASES`: имя → случаи `(параметры, аргумент, ожидание)`. Ожидание — `True` (пройдено), `False`
(провал с причиной, не исключение) или класс исключения (третий исход). Аргумент-объект ядра (сообщение, чанк)
задаётся фабрикой `Make`, которая строит его в ядре теста. Отдельный тест сверяет: множество зарегистрированных
встроенных = множество имён каталога = ключи таблицы (ни одно имя не осталось без теста).
"""
import datetime
import math
import os
import re
from decimal import Decimal

from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message, ServiceAuthor
from kernel.rules import (AssertionCheckError, AssertionRaisedError, AssertionStubError,
                          AsyncAssertionInSyncCheckError, CheckContext, NOT_PROVIDED)
from tests._support import world
from tests.contract.kernel.rules_engine._support import RulesContractCase, as_module

CATALOG = os.path.join(os.path.dirname(__file__), '..', '..', '..', '..', 'docs_ru', 'canon', 'architecture',
                       'kernel', 'architecture_042_builtin_assertions.md')
#: «Сейчас» проверок, которым нужно время (dt.now_asserts, возраст сообщений).
NOW = datetime.datetime(2026, 9, 26, 15, 30, 0, tzinfo=datetime.timezone.utc)


class Make:
    """Фабрика аргумента-объекта ядра: `Make(lambda case, kernel: …)`."""

    def __init__(self, build, label):
        self.build = build
        self.label = label

    def __repr__(self):
        return f'<{self.label}>'


def inner(name, **params):
    return dict(params, **{'assert': name})


def value_in(*values, **extra):
    return inner('str.value_in', values=list(values), **extra)


def any_in(*values):
    return inner('any.value_in', values=list(values))


def _binary(case, kernel, data, hint=None):
    return kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(data, type_hint=hint)


def message(*chunks, meta=None, author_module='tester'):
    """Сообщение в ленте: элементы — строка (текстовый чанк), `bytes` или `(bytes, подсказка)` (бинарный),
    `('text', строка, подсказка)` (текстовый с подсказкой)."""
    def build(case, kernel):
        built = []
        for item in chunks:
            if isinstance(item, str):
                built.append(TextChunk(item))
            elif isinstance(item, bytes):
                built.append(_binary(case, kernel, item))
            elif item[0] == 'text':
                built.append(TextChunk(item[1], type_hint=item[2]))
            else:
                built.append(_binary(case, kernel, item[0], item[1]))
        live = Message(tuple(built), author=ServiceAuthor.STDIN)
        for key, value in (meta or {}).items():
            live.meta.set('global', key, value)
        _, root = case.room(kernel, module=author_module)
        with as_module(author_module):
            mid = kernel.activities.kernel_add_message_atomic(root, live)
            return kernel.activities.kernel_get_message_atomic(root, mid)
    return Make(build, f'сообщение {chunks!r}')


def text_chunk(text, hint=None, meta=None):
    def build(case, kernel):
        chunk = TextChunk(text, type_hint=hint)
        for key, value in (meta or {}).items():
            chunk.meta.set('global', key, value)
        return chunk
    return Make(build, f'текстовый чанк {text!r}')


def binary_chunk(data, hint=None):
    return Make(lambda case, kernel: _binary(case, kernel, data, hint), f'бинарный чанк {data[:8]!r}')


PNG = b'\x89PNG\r\n\x1a\n' + b'\x00' * 32
GIF = b'GIF89a' + b'\x00' * 32

CASES = {
    # --- const ---
    'const.true': [({}, 'x', True), ({}, NOT_PROVIDED, True)],
    'const.false': [({}, 'x', False)],
    # --- any ---
    'any.value_in': [({'values': [1, 'a']}, 1, True), ({'values': [1, 'a']}, True, False),
                     ({'values': [1.0]}, 1, True), ({'values': ['A']}, 'a', False),
                     ({'values': ['A'], 'case_sensitive': False}, 'a', True), ({'values': []}, 'a', False)],
    'any.is_provided': [({}, None, True), ({}, NOT_PROVIDED, False)],
    # --- str ---
    'str.length_in_range': [({'min': 2, 'max': 3}, 'ab', True), ({'min': 2, 'max': 3}, 'abcd', False),
                            ({'min': 2, 'max': 3}, 5, False), ({'min': -1, 'max': 0}, '', True),
                            ({'min': -1, 'max': 0}, 'a', False)],
    # синхронное: оценка строки — арифметика по символам (вердикт архитектора 1.11г; каталог объявлял асинхронный вид)
    'str.token_count_in_range': [({'min': 0, 'max': 10}, 'короткий текст', True),
                                 ({'min': 0, 'max': 1}, 'много много много слов тут', False)],
    'str.matches_wildcard': [({'pattern': '*.t?t'}, 'a.txt', True), ({'pattern': '*.t?t'}, 'a.tt', False),
                             ({'pattern': '*.t?t'}, '.txt', True), ({'pattern': 'a\\*b'}, 'a*b', True),
                             ({'pattern': 'a\\*b'}, 'axb', False), ({'pattern': '*a*a*a*a*b'}, 'a' * 3000, False)],
    'str.value_in': [({'values': ['Ёлка']}, 'Ёлка', True), ({'values': ['Ёлка']}, 'ёлка', False),
                     ({'values': ['Ёлка'], 'case_sensitive': False}, 'ёлка', True),
                     ({'values': ['елка'], 'yo_equals_ye': True}, 'ёлка', True),
                     ({'values': ['елка']}, 'ёлка', False), ({'values': ['1']}, 1, False)],
    'str.with_replacements': [({'pairs': [['-', '_']], 'inner': value_in('a_b')}, 'a-b', True),
                              ({'pairs': [['-', '_']], 'inner': value_in('a_b')}, 'a+b', False),
                              ({'pairs': [['X', 'y']], 'case_sensitive': False, 'inner': value_in('aya')}, 'axa', True)],
    'str.each_word': [({'inner': inner('str.length_in_range', min=1, max=3)}, 'ab, cd efg!', True),
                      ({'inner': inner('str.length_in_range', min=1, max=3)}, 'ab abcd', False),
                      ({'inner': inner('str.length_in_range', min=1, max=3)}, '', True)],
    'str.at_least_n_words': [({'n': 2, 'inner': inner('str.starts_with', prefix='a')}, 'ab ac x', True),
                             ({'n': 2, 'inner': inner('str.starts_with', prefix='a')}, 'ab x', False)],
    'str.at_most_n_words': [({'n': 1, 'inner': inner('str.starts_with', prefix='a')}, 'ab x', True),
                            ({'n': 1, 'inner': inner('str.starts_with', prefix='a')}, 'ab ac', False)],
    'str.starts_with': [({'prefix': '/home'}, '/home/x', True), ({'prefix': '/home'}, '/HOME/x', False),
                        ({'prefix': '/home', 'case_sensitive': False}, '/HOME/x', True), ({'prefix': '/'}, 5, False)],
    'str.ends_with': [({'suffix': '.md'}, 'a.md', True), ({'suffix': '.md'}, 'a.MD', False),
                      ({'suffix': '.md', 'case_sensitive': False}, 'a.MD', True)],
    'str.contains': [({'fragment': '..'}, 'a/../b', True), ({'fragment': '..'}, 'a/b', False)],
    'str.chars_only_from': [({'chars': 'abc'}, 'abca', True), ({'chars': 'abc'}, 'abd', False),
                            ({'chars': 'abc'}, '', True), ({'chars': 'abc', 'case_sensitive': False}, 'ABC', True)],
    'str.contains_none_of_chars': [({'chars': '<>'}, 'abc', True), ({'chars': '<>'}, 'a<b', False)],
    'str.contains_any_of_chars': [({'chars': '<>'}, 'a<b', True), ({'chars': '<>'}, 'abc', False)],
    'str.fragments_only_from': [({'fragments': ['ab', 'c']}, 'abcab', True), ({'fragments': ['ab', 'c']}, 'abx', False),
                                ({'fragments': ['ab', 'c']}, 'ac', False), ({'fragments': ['ab', 'c']}, '', True)],
    'str.contains_none_of': [({'fragments': ['rm -rf', 'sudo']}, 'ls', True),
                             ({'fragments': ['rm -rf', 'sudo']}, 'sudo ls', False)],
    'str.contains_any_of': [({'fragments': ['http://', 'https://']}, 'see https://x', True),
                            ({'fragments': ['http://', 'https://']}, 'ftp://x', False)],
    'str.is_prefix_of': [({'string': '/home/user/work/a.txt'}, '/home/user', True),
                         ({'string': '/home/user/work/a.txt'}, '/srv', False)],
    'str.is_suffix_of': [({'string': 'report.final.pdf'}, 'final.pdf', True), ({'string': 'report.final.pdf'}, 'doc', False)],
    'str.is_substring_of': [({'string': 'hello world'}, 'lo w', True), ({'string': 'hello world'}, 'xyz', False)],
    'str.is_relative_path': [({}, 'a/b.txt', True), ({}, '/a', False), ({}, 'C:\\a', False), ({}, '', False)],
    'str.is_absolute_path': [({}, '/a/b', True), ({}, 'C:\\Windows', True), ({}, '\\\\srv\\share', True),
                             ({}, 'a/b', False)],
    'str.is_valid_path': [({}, 'a/b.txt', True), ({}, '/usr/local/bin', True), ({}, 'a\x00b', False),
                          ({}, 'con.txt', False), ({}, 'a<b', False), ({}, '', False), ({}, 'dir/file.', False)],
    'str.has_repeating_pattern': [
        ({'min_repeats': 3, 'max_repeats': 5, 'min_pattern_len': 2, 'max_pattern_len': 2}, 'ab' * 4, True),
        ({'min_repeats': 3, 'max_repeats': 5, 'min_pattern_len': 2, 'max_pattern_len': 2}, 'ab' * 6, False),
        ({'min_repeats': 3, 'max_repeats': 5, 'min_pattern_len': 2, 'max_pattern_len': 4}, 'xxabcabcabcyy', True),
        ({'min_repeats': 3, 'max_repeats': 5, 'min_pattern_len': 2, 'max_pattern_len': 4}, 'abcabd', False)],
    'str.prefix_until_in': [({'marker': ':', 'values': ['http', 'https']}, 'https://x', True),
                            ({'marker': ':', 'values': ['http', 'https']}, 'ftp://x', False),
                            ({'marker': ':', 'values': ['http', 'https']}, 'nocolon', False)],
    'str.suffix_from_last_in': [({'marker': '.', 'values': ['txt', 'md']}, 'a.b.md', True),
                                ({'marker': '.', 'values': ['txt', 'md']}, 'a.exe', False),
                                ({'marker': '.', 'values': ['txt', 'md']}, 'noext', False),
                                ({'marker': '.', 'values': ['txt', 'md'], 'case_sensitive': False}, 'A.MD', True)],
    'str.split_each': [({'separators': [',', ';'], 'inner': inner('str.length_in_range', min=1, max=2)}, 'a,bb;c', True),
                       ({'separators': [',', ';'], 'inner': inner('str.length_in_range', min=1, max=2)}, 'a,,b', False),
                       ({'separators': [',', ';'], 'inner': inner('str.length_in_range', min=1, max=2)}, 'abc', False)],
    'str.split_at_least_n': [({'separators': [','], 'n': 2, 'inner': value_in('x')}, 'x,y,x', True),
                             ({'separators': [','], 'n': 2, 'inner': value_in('x')}, 'x,y', False)],
    'str.split_none': [({'separators': [' '], 'inner': value_in('sudo')}, 'ls -la', True),
                       ({'separators': [' '], 'inner': value_in('sudo')}, 'sudo ls', False)],
    'str.split_nth_asserts': [({'separators': ['/'], 'n': 2, 'inner': value_in('user')}, 'home/user/x', True),
                              ({'separators': ['/'], 'n': 1, 'from_end': True, 'inner': value_in('x')}, 'home/user/x', True),
                              ({'separators': ['/'], 'n': 5, 'inner': value_in('x')}, 'home/user/x', False)],
    'str.numbers_as_list': [
        ({'inner': inner('list.sum_asserts', inner=inner('num.in_range', min=5.9, max=6.1))}, 'a1 b2.5 c2.5', True),
        ({'kind': 'int', 'inner': inner('list.size_in_range', min=2, max=2)}, 'x1 y2 z3.5', True),
        ({'kind': 'float', 'inner': inner('list.size_in_range', min=1, max=1)}, 'x1 y2 z3.5', True),
        ({'kind': 'int', 'inner': inner('list.each', inner=inner('num.less_than', value=0))}, 'a -3 b -4', True),
        ({'kind': 'int', 'inner': inner('list.size_in_range', min=1, max=5)}, 'нет чисел', False)],
    'str.alternation_as_list': [({'inner': inner('list.size_in_range', min=4, max=4)}, 'abc12de3', True),
                                ({'inner': inner('list.nth_asserts', n=2, inner=any_in(12))}, 'abc12de3', True),
                                ({'inner': inner('list.size_in_range', min=1, max=1)}, 'abc12', False)],
    'str.slice_between': [({'start_marker': '[', 'end_marker': ']', 'inner': value_in('ok')}, 'x[ok]y', True),
                          ({'start_marker': '[', 'end_marker': ']', 'inner': value_in('ok')}, 'x[no]y', False),
                          ({'start_marker': '[', 'end_marker': ']', 'inner': value_in('ok')}, 'x[ok', False)],
    'str.slice_after': [({'anchors': ['key:'], 'start_marker': '"', 'end_marker': '"', 'inner': value_in('v')},
                         'a:"z" key: "v"', True),
                        ({'anchors': ['key:'], 'start_marker': '"', 'end_marker': '"', 'inner': value_in('v')},
                         'a:"v"', False),
                        ({'anchors': [], 'start_marker': '(', 'end_marker': ')', 'inner': value_in('in')},
                         'out(in)out', True)],
    'str.as_number': [({'inner': inner('num.greater_than', value=10)}, '42', True),
                      ({'inner': inner('num.greater_than', value=10)}, '5', False),
                      ({'inner': inner('num.greater_than', value=10)}, 'abc', False),
                      ({'inner': inner('num.greater_than', value=10)}, '3.5e2', True)],
    # str.as_yaml: тот же разбор, что у тела тула (схема core) — проверяется разобранное значение, а не текст;
    # словарь в одну строку и ключ в кавычках обхода не дают.
    'str.as_yaml': [({'inner': inner('dict.each_key', inner=value_in('message', 'sender'))}, 'message: hi\nsender: a', True),
                    ({'inner': inner('dict.each_key', inner=value_in('message', 'sender'))}, '{secret: 1}', False),
                    ({'inner': inner('dict.each_key', inner=value_in('message', 'sender'))}, '"secret": 1', False),
                    ({'inner': inner('dict.each_key', inner=value_in('message', 'sender'))}, 'x: [1, 2', False),
                    ({'inner': inner('dict.each_key', inner=value_in('message', 'sender'))}, '- message', False),
                    ({'inner': inner('dict.each_key', inner=value_in('message', 'sender'))},
                     'message: |\n  строка 1\n  «строка» 2', True),
                    # параметр `schema` (решение владельца 03.11): схема разбора тела; `0644` — целое в core и строка в
                    # строгом YAML ядра
                    ({'schema': 'core', 'inner': inner('dict.each_value', inner=inner('num.is_integer'))}, 'x: 0644', True),
                    ({'schema': 'strict', 'inner': inner('dict.each_value', inner=value_in('0644'))}, 'x: 0644', True),
                    ({'schema': 'strict', 'inner': inner('dict.each_value', inner=value_in('0644'))}, '{"x": 1}', False),
                    ({'schema': 'json', 'inner': inner('dict.each_value', inner=inner('num.is_integer'))}, '{"x": 42}',
                     True)],
    # --- str.norm ---
    'str.norm.cased': [({'mode': 'lower', 'inner': value_in('abc')}, 'AbC', True),
                       ({'mode': 'upper', 'inner': value_in('ABC')}, 'abc', True),
                       ({'mode': 'upper', 'inner': value_in('abc')}, 'abc', False),
                       ({'mode': 'casefold', 'inner': value_in('strasse')}, 'Straße', True)],
    'str.norm.mapped': [({'inner': value_in('елка')}, 'ёлка', True), ({'pairs': [['a', 'b']], 'inner': value_in('bbc')}, 'abc', True),
                        ({'inner': value_in('елка')}, 'ель', False)],
    'str.norm.trimmed': [({'inner': value_in('x')}, '  x\t', True), ({'mode': 'leading', 'inner': value_in('x')}, '  x ', False),
                         ({'chars': '*', 'inner': value_in('x')}, '**x*', True)],
    'str.norm.deduped': [({'inner': value_in('a b')}, 'a    b', True), ({'inner': value_in('a b')}, 'a\t\tb', False)],
    'str.norm.layout_switched': [({'target': 'ru', 'inner': value_in('привет')}, 'ghbdtn', True),
                                 ({'target': 'en', 'inner': value_in('hello')}, 'руддщ', True),
                                 ({'target': 'opposite', 'inner': value_in('привет')}, 'ghbdtn', True),
                                 ({'target': 'ru', 'inner': value_in('привет')}, 'hello', False)],
    'str.norm.brackets_unified': [({'target': 'round', 'inner': value_in('(a)(b)')}, '[a]{b}', True),
                                  ({'target': 'square', 'inner': value_in('[a][b]')}, '(a){b}', True),
                                  ({'target': 'curly', 'inner': value_in('(a)')}, '(a)', False)],
    'str.norm.homoglyphs_unified': [({'target': 'latin', 'inner': value_in('cope')}, 'соре', True),
                                    ({'target': 'cyrillic', 'inner': value_in('соре')}, 'cope', True),
                                    ({'target': 'latin', 'inner': value_in('"a" - b')}, '«a» — b', True),
                                    ({'target': 'latin', 'unify_punctuation': False, 'inner': value_in('"a" - b')},
                                     '«a» — b', False)],
    'str.norm.remapped_by_pairs': [({'pairs': [['а', 'б'], ['б', 'в']], 'inner': value_in('бв')}, 'аб', True),
                                   ({'pairs': [['а', 'б'], ['б', 'в']], 'inner': value_in('вв')}, 'аб', False)],
    # --- msg ---
    'msg.has_chunks': [({}, message('a'), True), ({}, message(), False), ({}, 'не сообщение', False)],
    'msg.has_text_chunks': [({}, message('a', b'x'), True), ({}, message(b'x'), False)],
    'msg.has_binary_chunks': [({}, message('a', b'x'), True), ({}, message('a'), False)],
    'msg.chunk_count_in_range': [({'text_min': 0, 'text_max': 100, 'bin_min': -1, 'bin_max': 0}, message('a', 'b'), True),
                                 ({'text_min': 0, 'text_max': 100, 'bin_min': -1, 'bin_max': 0}, message('a', b'x'), False)],
    'msg.author_is': [({'name': 'stdin'}, message('a'), True), ({'name': 'other'}, message('a'), False),
                      ({'name': 'STDIN', 'case_sensitive': False}, message('a'), True)],
    'msg.text_equals': [({'text': 'ab'}, message('a', b'x', 'b'), True), ({'text': 'AB'}, message('a', 'b'), False),
                        ({'text': 'AB', 'case_sensitive': False}, message('a', 'b'), True)],
    'msg.timestamp_after': [({'value': datetime.datetime(2000, 1, 1, tzinfo=datetime.timezone.utc)}, message('a'), True),
                            ({'value': datetime.datetime(2999, 1, 1, tzinfo=datetime.timezone.utc)}, message('a'), False)],
    'msg.timestamp_before': [({'value': datetime.datetime(2999, 1, 1, tzinfo=datetime.timezone.utc)}, message('a'), True),
                             ({'value': datetime.datetime(2000, 1, 1, tzinfo=datetime.timezone.utc)}, message('a'), False)],
    'msg.timestamp_equals': [({'value': datetime.datetime(2000, 1, 1, tzinfo=datetime.timezone.utc)}, message('a'), False)],
    'msg.younger_than': 'special',
    'msg.older_than': 'special',
    'msg.has_meta_key': [({'key': 'lang'}, message('a', meta={'lang': 'ru'}), True), ({'key': 'lang'}, message('a'), False)],
    'msg.meta_value_matches': [
        ({'key': 'lang', 'mode': 'equals', 'value': 'ru'}, message('a', meta={'lang': 'ru'}), True),
        ({'key': 'lang', 'mode': 'equals', 'value': 'RU', 'case_sensitive': False}, message('a', meta={'lang': 'ru'}), True),
        ({'key': 'path', 'mode': 'starts_with', 'value': '/home'}, message('a', meta={'path': '/home/x'}), True),
        ({'key': 'path', 'mode': 'ends_with', 'value': '.md'}, message('a', meta={'path': '/home/x'}), False),
        ({'key': 'path', 'mode': 'contains', 'value': 'om'}, message('a', meta={'path': '/home/x'}), True),
        ({'key': 'nothing', 'mode': 'equals', 'value': 'x'}, message('a'), False)],
    'msg.meta_equals': [({'value': {'lang': 'ru'}}, message('a', meta={'lang': 'ru'}), True),
                        ({'value': {'lang': 'en'}}, message('a', meta={'lang': 'ru'}), False)],
    'msg.each_chunk': [({'kind': 'text', 'inner': inner('chunk.is_text_with_length_in_range', min=1, max=5)},
                        message('ab', b'x' * 100, 'c'), True),
                       ({'kind': 'any', 'inner': inner('chunk.size_in_range', min=0, max=10)}, message('ab', b'x' * 100), False)],
    'msg.at_least_n_chunks': [({'n': 2, 'kind': 'any', 'inner': inner('chunk.is_empty')}, message('', b'', 'a'), True),
                              ({'n': 2, 'kind': 'text', 'inner': inner('chunk.is_empty')}, message('', b'', 'a'), False)],
    'msg.at_most_n_chunks': [({'n': 0, 'kind': 'binary', 'inner': inner('chunk.is_empty')}, message('', b'x'), True),
                             ({'n': 0, 'kind': 'any', 'inner': inner('chunk.is_empty')}, message('', b'x'), False)],
    'msg.meta_asserts': [({'inner': inner('dict.has_key', key='lang')}, message('a', meta={'lang': 'ru'}), True),
                         ({'inner': inner('dict.has_key', key='lang')}, message('a'), False)],
    'msg.has_content': [({}, message('', b'x'), True), ({}, message('', b''), False)],
    'msg.has_text_content': [({}, message('a', b''), True), ({}, message('', b'x'), False)],
    'msg.has_binary_content': [({}, message('', b'x'), True), ({}, message('abc', b''), False)],
    'msg.has_text_chunk_containing': [({'text': 'кот'}, message('мой котик'), True),
                                      ({'text': 'кот', 'whole_word': True}, message('мой котик'), False),
                                      ({'text': 'КОТ', 'case_sensitive': False, 'whole_word': True}, message('мой кот.'), True)],
    'msg.flattened_text_contains': [({'text': 'ab'}, message('a', 'b'), True),
                                    ({'text': 'ab'}, message('a', b'x', 'b'), False),
                                    ({'text': 'b', 'whole_word': True}, message('a', b'x', 'b'), True)],
    'msg.has_chunk_with_hint': [({'mode': 'starts_with', 'value': 'image/'}, message((PNG, 'image/png')), True),
                                ({'mode': 'equals', 'value': 'IMAGE/PNG', 'case_sensitive': False}, message((PNG, 'image/png')), True),
                                ({'mode': 'contains', 'value': 'gif'}, message((PNG, 'image/png')), False)],
    'msg.has_binary_chunk_with_magic': [({'min_len': 8, 'magic': '89 50 4E 47'}, message('a', PNG), True),
                                        ({'min_len': 8, 'magic': '47 49 46'}, message('a', PNG), False)],
    'msg.each_binary_chunk_with_magic': [({'min_len': 8, 'magic': '89 50 4E 47', 'inner': inner('chunk.size_in_range', min=0, max=100)},
                                          message(PNG, GIF), True),
                                         ({'min_len': 8, 'magic': '89 50 4E 47', 'inner': inner('chunk.size_in_range', min=0, max=10)},
                                          message(PNG, GIF), False)],
    'msg.at_least_n_binary_chunks_with_magic': [
        ({'n': 1, 'min_len': 4, 'magic': '47 49 46', 'inner': inner('const.true')}, message(PNG, GIF), True),
        ({'n': 2, 'min_len': 4, 'magic': '47 49 46', 'inner': inner('const.true')}, message(PNG, GIF), False)],
    'msg.at_most_n_binary_chunks_with_magic': [
        ({'n': 1, 'min_len': 4, 'magic': '47 49 46', 'inner': inner('const.true')}, message(PNG, GIF), True),
        ({'n': 0, 'min_len': 4, 'magic': '47 49 46', 'inner': inner('const.true')}, message(PNG, GIF), False)],
    'msg.total_text_length_in_range': [({'min': 0, 'max': 5}, message('ab', 'cd'), True),
                                       ({'min': 0, 'max': 3}, message('ab', 'cd'), False),
                                       ({'min': 0, 'max': 3, 'excluded_chars': ' '}, message('a b', 'c d'), False),
                                       ({'min': 0, 'max': 4, 'excluded_chars': ' '}, message('a b', 'c d'), True)],
    'msg.total_token_count_in_range': [({'min': 0, 'max': 10, 'kind': 'text'}, message('ab'), AsyncAssertionInSyncCheckError)],
    'msg.total_binary_bytes_in_range': [({'min': 0, 'max': 10}, message('abc', b'x' * 10), True),
                                        ({'min': 0, 'max': 9}, message('abc', b'x' * 10), False)],
    'msg.total_bytes_in_range': [({'min': 0, 'max': 22}, message('abc', b'x' * 10), True),
                                 ({'min': 0, 'max': 21}, message('abc', b'x' * 10), False)],
    'msg.chunk_hints_only_from': [({'values': ['image/png']}, message((PNG, 'IMAGE/PNG')), True),
                                  ({'values': ['image/png']}, message((PNG, 'image/png'), 'text'), False),
                                  ({'values': ['image/png'], 'also_allow': 'text'}, message((PNG, 'image/png'), 'text'), True),
                                  ({'values': ['image/png'], 'also_allow': 'binary'}, message((PNG, 'image/png'), GIF), True)],
    # --- chunk ---
    'chunk.is_empty': [({}, text_chunk(''), True), ({}, binary_chunk(b''), True), ({}, text_chunk('a'), False),
                       ({}, 'не чанк', False)],
    'chunk.is_text_with_length_in_range': [({'min': 1, 'max': 3}, text_chunk('ab'), True),
                                           ({'min': 1, 'max': 3}, binary_chunk(b'ab'), False)],
    'chunk.is_binary_with_size_in_range': [({'min': 1, 'max': 3}, binary_chunk(b'ab'), True),
                                           ({'min': 1, 'max': 3}, text_chunk('ab'), False)],
    'chunk.has_magic': [({'min_len': 8, 'magic_variants': ['89 50 4E 47', '47 49 46']}, binary_chunk(GIF), True),
                        ({'min_len': 8, 'magic_variants': ['89 50 4E 47']}, binary_chunk(GIF), False),
                        ({'kind': 'text', 'min_len': 3, 'magic_variants': ['3c 3f 78']}, text_chunk('<?xml ...'), True),
                        ({'kind': 'binary', 'min_len': 3, 'magic_variants': ['3c 3f 78']}, text_chunk('<?xml ...'), False)],
    'chunk.equals_text': [({'text': 'ok'}, text_chunk('ok'), True), ({'text': 'OK', 'case_sensitive': False}, text_chunk('ok'), True),
                          ({'text': 'ok'}, binary_chunk(b'ok'), False)],
    'chunk.equals_bytes': [({'bytes': '6f 6b'}, binary_chunk(b'ok'), True), ({'bytes': '6f 6b'}, binary_chunk(b'no'), False),
                           ({'bytes': '6f 6b'}, text_chunk('ok'), False)],
    'chunk.size_in_range': [({'min': 0, 'max': 8}, text_chunk('ab'), True), ({'min': 0, 'max': 7}, text_chunk('ab'), False),
                            ({'min': 0, 'max': 2, 'char_weight': 1}, text_chunk('ab'), True),
                            ({'min': 0, 'max': 2}, binary_chunk(b'ab'), True)],
    'chunk.token_count_in_range': [({'min': 0, 'max': 10}, text_chunk('ab'), AsyncAssertionInSyncCheckError)],
    'chunk.text_asserts': [({'inner': value_in('ok')}, text_chunk('ok'), True), ({'inner': value_in('ok')}, binary_chunk(b'ok'), False)],
    'chunk.binary_asserts': [({'inner': inner('bytes.starts_with', sequence='6f')}, binary_chunk(b'ok'), True),
                             ({'inner': inner('bytes.starts_with', sequence='6f')}, text_chunk('ok'), False)],
    'chunk.content_asserts': [({'inner_binary': inner('bytes.length_in_range', min=2, max=2), 'inner_text': value_in('t')},
                               binary_chunk(b'ok'), True),
                              ({'inner_binary': inner('bytes.length_in_range', min=2, max=2), 'inner_text': value_in('t')},
                               text_chunk('t'), True),
                              ({'inner_binary': inner('const.false'), 'inner_text': value_in('t')}, binary_chunk(b'ok'), False)],
    'chunk.hint_asserts': [({'inner': inner('str.starts_with', prefix='image/')}, binary_chunk(PNG, 'image/png'), True),
                           ({'inner': inner('str.starts_with', prefix='image/')}, binary_chunk(PNG), False)],
    'chunk.meta_asserts': [({'inner': inner('dict.has_key', key='src')}, text_chunk('a', meta={'src': 'web'}), True),
                           ({'inner': inner('dict.has_key', key='src')}, text_chunk('a'), False)],
    'chunk.each_asserts': [({'min': 1, 'max': 2, 'inner': inner('chunk.is_empty')}, text_chunk(''), True),
                           ({'min': 2, 'max': 2, 'inner': inner('chunk.is_empty')}, text_chunk(''), False),
                           ({'min': 1, 'max': 2, 'inner': inner('chunk.is_empty')}, text_chunk('a'), False),
                           ({'min': 0, 'max': 2, 'inner': inner('chunk.is_empty')}, 'не вложение', False)],
    'chunk.has_magic_or_hint': [({'min_len': 4, 'magic_variants': ['89 50 4E 47'], 'hint_values': ['image/gif']},
                                 binary_chunk(GIF, 'IMAGE/GIF'), True),
                                ({'min_len': 4, 'magic_variants': ['89 50 4E 47'], 'hint_values': ['image/gif']},
                                 binary_chunk(PNG), True),
                                ({'min_len': 4, 'magic_variants': ['89 50 4E 47'], 'hint_values': ['image/gif']},
                                 binary_chunk(GIF, 'image/webp'), False)],
    # --- num ---
    'num.is_number': [({}, 3, True), ({}, 2.5, True), ({}, Decimal('1.5'), True), ({}, True, False), ({}, '3', False)],
    'num.is_integer': [({}, 3, True), ({}, 3.0, True), ({}, 3.5, False), ({}, float('inf'), False), ({}, 'x', False)],
    'num.is_multiple_of': [({'divisor': 3}, 9, True), ({'divisor': 3}, 10, False), ({'divisor': 0}, 5, False),
                           ({'divisor': 0.5}, 1.5, True)],
    'num.in_range': [({'min': 1, 'max': 3}, 2, True), ({'min': 1, 'max': 3}, 4, False), ({'min': -1, 'max': 0}, 0, True),
                     ({'min': 1, 'max': 3}, float('nan'), False), ({'min': 1, 'max': 3}, 'x', False)],
    'num.greater_than': [({'value': 3}, 4, True), ({'value': 3}, 3, False)],
    'num.less_than': [({'value': 3}, 2, True), ({'value': 3}, 3, False)],
    'num.greater_or_equal': [({'value': 3}, 3, True), ({'value': 3}, 2, False)],
    'num.less_or_equal': [({'value': 3}, 3, True), ({'value': 3}, 4, False)],
    'num.abs_equals': [({'value': 3}, -3, True), ({'value': 3}, 2, False)],
    'num.abs_greater_than': [({'value': 3}, -4, True), ({'value': 3}, -3, False)],
    'num.abs_less_than': [({'value': 3}, -2, True), ({'value': 3}, -3, False)],
    'num.abs_greater_or_equal': [({'value': 3}, -3, True), ({'value': 3}, 2, False)],
    'num.abs_less_or_equal': [({'value': 3}, -3, True), ({'value': 3}, 4, False)],
    'num.abs_asserts': [({'inner': inner('num.in_range', min=2, max=4)}, -3, True),
                        ({'inner': inner('num.in_range', min=2, max=4)}, -5, False)],
    'num.bit_length_in_range': [({'min': 0, 'max': 8}, 255, True), ({'min': 0, 'max': 8}, 256, False),
                                ({'min': 64, 'max': 64}, 1.5, True), ({'min': 0, 'max': 8}, -128, True)],
    'num.digits_as_list': [({'inner': inner('list.sum_asserts', inner=inner('num.in_range', min=6, max=6))}, -123, True),
                           ({'inner': inner('list.size_in_range', min=3, max=3)}, 12, False)],
    'num.is_infinity': [({}, float('inf'), True), ({'sign': 'minus'}, float('inf'), False),
                        ({'sign': 'minus'}, float('-inf'), True), ({}, 5, False)],
    'num.is_nan': [({}, float('nan'), True), ({}, 1.0, False), ({}, Decimal('NaN'), True)],
    'num.is_finite': [({}, 1.0, True), ({}, 7, True), ({}, float('inf'), False), ({}, float('nan'), False)],
    'num.is_nan_or_infinity': [({}, float('nan'), True), ({}, float('-inf'), True), ({}, 3, False)],
    'num.is_finite_in_range': [({'min': 0, 'max': 10}, 5.5, True), ({'min': 0, 'max': 10}, float('inf'), False),
                               ({'min': 0, 'max': 10}, 11, False)],
    # --- dt ---
    'dt.in_range': [({'from': datetime.datetime(2026, 1, 1), 'to': datetime.datetime(2026, 12, 31)},
                     datetime.datetime(2026, 9, 26), True),
                    ({'from': datetime.datetime(2026, 1, 1), 'to': datetime.datetime(2026, 12, 31)},
                     datetime.datetime(2027, 1, 1), False),
                    ({'from': datetime.datetime(2026, 1, 1), 'to': datetime.datetime(2026, 12, 31)}, 'не дата', False)],
    'dt.weekday_in': [({'days': ['sat', 'sun']}, datetime.datetime(2026, 9, 26), True),         # суббота
                      ({'days': [1, 2, 3, 4, 5]}, datetime.datetime(2026, 9, 26), False),
                      ({'days': [6]}, datetime.datetime(2026, 9, 26), True)],
    'dt.day_asserts': [({'inner': any_in(26)}, datetime.datetime(2026, 9, 26), True), ({'inner': any_in(1)}, datetime.datetime(2026, 9, 26), False)],
    'dt.month_asserts': [({'inner': any_in(9)}, datetime.datetime(2026, 9, 26), True), ({'inner': any_in(1)}, datetime.datetime(2026, 9, 26), False)],
    'dt.year_asserts': [({'inner': any_in(2026)}, datetime.datetime(2026, 9, 26), True), ({'inner': any_in(1)}, datetime.datetime(2026, 9, 26), False)],
    'dt.hour_asserts': [({'inner': any_in(15)}, NOW, True), ({'inner': any_in(1)}, NOW, False)],
    'dt.minute_asserts': [({'inner': any_in(30)}, NOW, True), ({'inner': any_in(1)}, NOW, False)],
    'dt.second_asserts': [({'inner': any_in(0)}, NOW, True), ({'inner': any_in(1)}, NOW, False)],
    'dt.week_of_year_asserts': [({'inner': any_in(39)}, datetime.datetime(2026, 9, 26), True),
                                ({'inner': any_in(1)}, datetime.datetime(2026, 9, 26), False)],
    'dt.is_leap_year': [({}, datetime.datetime(2024, 3, 1), True), ({}, datetime.datetime(2026, 3, 1), False),
                        ({}, datetime.datetime(2000, 3, 1), True), ({}, datetime.datetime(1900, 3, 1), False)],
    'dt.now_asserts': 'special',
    # --- activity (нужны вызывающий и родословная — test_builtin_activity.py) ---
    'activity.is_ancestor_of_caller': 'special',
    'activity.is_descendant_of_caller': 'special',
    # --- bytes ---
    'bytes.all_equal': [({'value': 0}, b'\x00\x00', True), ({'value': 0}, b'\x00\x01', False), ({'value': 0}, 'x', False)],
    'bytes.at_least_n_equal': [({'n': 2, 'value': 1}, b'\x01\x00\x01', True), ({'n': 3, 'value': 1}, b'\x01\x00\x01', False)],
    'bytes.length_in_range': [({'min': 1, 'max': 2}, b'ab', True), ({'min': 1, 'max': 2}, b'abc', False)],
    'bytes.starts_with': [({'sequence': '61 62'}, b'abc', True), ({'sequence': '62', 'offset': 1}, b'abc', True),
                          ({'sequence': '62'}, b'abc', False)],
    'bytes.ends_with': [({'sequence': '63'}, b'abc', True), ({'sequence': '62', 'offset_from_end': 1}, b'abc', True),
                        ({'sequence': '61'}, b'abc', False)],
    'bytes.filled_with_from': [({'value': 0, 'offset': 2}, b'ab\x00\x00', True), ({'value': 0, 'offset': 1}, b'ab\x00\x00', False)],
    'bytes.filled_with_until': [({'value': 0, 'offset_from_end': 2}, b'\x00\x00ab', True),
                                ({'value': 0, 'offset_from_end': 1}, b'\x00\x00ab', False)],
    'bytes.sequence_count_in_range': [({'sequence': '61', 'min': 2, 'max': 3}, b'abab', True),
                                      ({'sequence': '61', 'min': 3, 'max': 3}, b'abab', False),
                                      ({'sequence': '61', 'min': -1, 'max': 0}, b'bbb', True)],
    'bytes.has_magic': [({'min_len': 8, 'magic_variants': ['89 50 4E 47']}, PNG, True), ({'min_len': 100, 'magic_variants': ['89 50 4E 47']}, PNG, False)],
    # --- dict ---
    'dict.size_in_range': [({'min': 1, 'max': 2}, {'a': 1}, True), ({'min': 1, 'max': 2}, {}, False), ({'min': 0, 'max': 2}, [1], False)],
    'dict.each_key': [({'inner': inner('str.length_in_range', min=1, max=1)}, {'a': 1, 'b': 2}, True),
                      ({'inner': inner('str.length_in_range', min=1, max=1)}, {'a': 1, 'bb': 2}, False)],
    'dict.at_least_n_keys': [({'n': 1, 'inner': value_in('b')}, {'a': 1, 'b': 2}, True), ({'n': 1, 'inner': value_in('c')}, {'a': 1}, False)],
    'dict.no_key': [({'inner': value_in('password')}, {'a': 1}, True), ({'inner': value_in('password')}, {'password': 1}, False)],
    'dict.each_value': [({'inner': inner('num.greater_than', value=0)}, {'a': 1, 'b': 2}, True),
                        ({'inner': inner('num.greater_than', value=0)}, {'a': 1, 'b': -2}, False)],
    'dict.at_least_n_values': [({'n': 2, 'inner': inner('num.greater_than', value=0)}, {'a': 1, 'b': 2}, True),
                               ({'n': 2, 'inner': inner('num.greater_than', value=0)}, {'a': 1, 'b': -2}, False)],
    'dict.no_value': [({'inner': any_in(None)}, {'a': 1}, True), ({'inner': any_in(None)}, {'a': None}, False)],
    'dict.has_key': [({'key': 'a'}, {'a': 1}, True), ({'key': 'b'}, {'a': 1}, False)],
    'dict.value_asserts': [({'key': 'a', 'inner': any_in(1)}, {'a': 1}, True), ({'key': 'a', 'inner': any_in(2)}, {'a': 1}, False),
                           ({'key': 'z', 'inner': inner('const.true')}, {'a': 1}, False)],
    # --- list ---
    'list.size_in_range': [({'min': 1, 'max': 2}, [1], True), ({'min': 1, 'max': 2}, [], False), ({'min': 0, 'max': 1}, (1,), True)],
    'list.each': [({'inner': inner('num.greater_than', value=0)}, [1, 2], True), ({'inner': inner('num.greater_than', value=0)}, [1, -2], False)],
    'list.at_least_n': [({'n': 2, 'inner': inner('num.greater_than', value=0)}, [1, 2, -3], True),
                        ({'n': 3, 'inner': inner('num.greater_than', value=0)}, [1, 2, -3], False)],
    'list.none': [({'inner': any_in(0)}, [1, 2], True), ({'inner': any_in(0)}, [1, 0], False)],
    'list.nth_asserts': [({'n': 1, 'inner': any_in('a')}, ['a', 'b'], True), ({'n': 1, 'from_end': True, 'inner': any_in('b')}, ['a', 'b'], True),
                         ({'n': 3, 'inner': any_in('a')}, ['a', 'b'], False)],
    'list.sum_asserts': [({'inner': any_in(6)}, [1, 2, 3], True), ({'inner': any_in(6)}, [1, 2], False), ({'inner': any_in(6)}, [1, 'x'], False)],
    'list.mean_asserts': [({'inner': any_in(2)}, [1, 2, 3], True), ({'inner': any_in(2)}, [], False)],
    'list.geometric_mean_asserts': [({'inner': inner('num.in_range', min=3.99, max=4.01)}, [2, 8], True),
                                    ({'inner': inner('num.in_range', min=3.99, max=4.01)}, [2, -8], False)],
    'list.median_asserts': [({'inner': any_in(2)}, [3, 1, 2], True), ({'inner': any_in(2.5)}, [1, 2, 3, 4], True),
                            ({'inner': any_in(2)}, [1, 5], False)],
    'list.variance_asserts': [({'inner': any_in(1)}, [1, 3], True), ({'inner': any_in(0)}, [1, 3], False)],
    'list.sorted_asserts': [({'order': 'asc', 'inner': inner('list.nth_asserts', n=1, inner=any_in(1))}, [3, 1, 2], True),
                            ({'order': 'desc', 'inner': inner('list.nth_asserts', n=1, inner=any_in(3))}, [3, 1, 2], True),
                            ({'order': 'desc', 'inner': inner('list.nth_asserts', n=1, inner=any_in(1))}, [3, 1, 2], False)],
    'list.filtered_asserts': [({'filter_inner': inner('num.greater_than', value=1), 'inner': inner('list.size_in_range', min=2, max=2)},
                               [1, 2, 3], True),
                              ({'filter_inner': inner('num.greater_than', value=5), 'inner': inner('list.size_in_range', min=1, max=5)},
                               [1, 2, 3], False)],
    'list.concatenated_asserts': [({'inner': value_in('abc')}, ['a', 'bc'], True), ({'inner': value_in('abc')}, ['a', 1], False)],
    'list.flattened_asserts': [({'inner': inner('list.size_in_range', min=3, max=3)}, [[1], [2, 3]], True),
                               ({'inner': inner('list.size_in_range', min=3, max=3)}, [[1], 2], False)],
    # --- bool ---
    'bool.not': [({'inner': inner('const.false')}, 'x', True), ({'inner': inner('const.true')}, 'x', False)],
    'bool.all': [({'inners': [inner('const.true'), inner('const.true')]}, 'x', True),
                 ({'inners': [inner('const.true'), inner('const.false')]}, 'x', False), ({'inners': []}, 'x', True)],
    'bool.none': [({'inners': [inner('const.false'), inner('const.false')]}, 'x', True),
                  ({'inners': [inner('const.false'), inner('const.true')]}, 'x', False)],
    'bool.at_least_n': [({'n': 1, 'inners': [inner('const.false'), inner('const.true')]}, 'x', True),
                        ({'n': 2, 'inners': [inner('const.false'), inner('const.true')]}, 'x', False)],
    'bool.at_most_n': [({'n': 1, 'inners': [inner('const.false'), inner('const.true')]}, 'x', True),
                       ({'n': 0, 'inners': [inner('const.false'), inner('const.true')]}, 'x', False)],
    # --- assertion ---
    'assertion.has_nested': [({'inner_ref': inner('bool.all', inners=[inner('const.true')])}, NOT_PROVIDED, True),
                             ({'inner_ref': inner('str.contains', fragment='a')}, NOT_PROVIDED, False)],
    'assertion.registered_by': [({'inner_ref': inner('str.contains', fragment='a'), 'owner': 'kernel'}, NOT_PROVIDED, True),
                                ({'inner_ref': inner('str.contains', fragment='a'), 'owner': 'images'}, NOT_PROVIDED, False)],
    # --- error ---
    'error.missing_assertion': [({'details': 'модуль images не загружен'}, 'x', AssertionStubError)],
    'error.always_raise': [({'text': 'так задумано'}, 'x', AssertionRaisedError)],
}


def catalog_names():
    """Имена каталога 042_builtin: первые колонки таблиц, в том числе строки вида `a` / `b` / `c`."""
    names = set()
    with world.open_file(CATALOG, encoding='utf-8') as handle:
        for line in handle:
            if not line.startswith('| `') and not line.startswith('| **['):
                continue
            first = line.split('|')[1]
            names.update(re.findall(r'`([a-z_]+(?:\.[a-z_]+)+)`', first))
    return names


class BuiltinCatalogTest(RulesContractCase):
    def setUp(self):
        super().setUp()
        self.kernel = self.make_rules_kernel()

    def _run(self, name, params, argument, expected):
        if isinstance(argument, Make):
            argument = argument.build(self, self.kernel)
        spec = dict(params, **{'assert': name})
        tree = self.parse(self.kernel, spec)
        self.assertEqual(tree.issues, (), f'{name}: дерево {spec!r} загрузилось с заглушками')
        if isinstance(expected, type) and issubclass(expected, BaseException):
            with self.assertRaises(expected):
                tree.check(argument)
            return
        result = tree.check(argument, CheckContext(now=NOW))
        if expected is True:
            self.assertIs(result, True, f'{name}{params!r} на {argument!r}: причина {result!r}')
        else:
            self.assertIsNot(result, True, f'{name}{params!r} на {argument!r}: ожидался провал')
            self.assertTrue(result is False or result, f'{name}: провал без причины {result!r}')

    def _namespace(self, prefix):
        names = [name for name in CASES if name.startswith(prefix) and CASES[name] != 'special']
        self.assertTrue(names)
        for name in names:
            for params, argument, expected in CASES[name]:
                with self.subTest(name=name, params=params, argument=argument):
                    self._run(name, params, argument, expected)

    def test_const_and_any(self):
        self._namespace('const.')
        self._namespace('any.')

    def test_str(self):
        self._namespace('str.')

    def test_msg(self):
        self._namespace('msg.')

    def test_chunk(self):
        self._namespace('chunk.')

    def test_num(self):
        self._namespace('num.')

    def test_dt(self):
        self._namespace('dt.')

    def test_bytes(self):
        self._namespace('bytes.')

    def test_dict_and_list(self):
        self._namespace('dict.')
        self._namespace('list.')

    def test_bool_assertion_error(self):
        self._namespace('bool.')
        self._namespace('assertion.')
        self._namespace('error.')

    def test_message_age(self):
        live = message('a').build(self, self.kernel)
        younger = self.parse(self.kernel, {'assert': 'msg.younger_than', 'n': 1, 'unit': 'min'})
        older = self.parse(self.kernel, {'assert': 'msg.older_than', 'n': 1, 'unit': 'min'})
        soon = CheckContext(now=live.time + datetime.timedelta(seconds=10))
        later = CheckContext(now=live.time + datetime.timedelta(hours=2))
        self.assertIs(younger.check(live, soon), True)
        self.assertIsNot(younger.check(live, later), True)
        self.assertIs(older.check(live, later), True)
        self.assertIsNot(older.check(live, soon), True)
        with self.assertRaises(AssertionCheckError):
            younger.check(live)                                  # времени в контексте нет — ошибка, не ложь
        exact = self.parse(self.kernel, {'assert': 'msg.timestamp_equals', 'value': live.time})
        self.assertIs(exact.check(live), True)

    def test_now_asserts_uses_context_time(self):
        tree = self.parse(self.kernel, {'assert': 'dt.now_asserts', 'inner': inner('dt.hour_asserts', inner=inner(
            'num.in_range', min=9, max=18))})
        self.assertIs(tree.check('любой аргумент', CheckContext(now=NOW)), True)
        night = NOW.replace(hour=3)
        self.assertIsNot(tree.check('любой аргумент', CheckContext(now=night)), True)
        with self.assertRaises(AssertionCheckError):
            tree.check('любой аргумент')

    def test_as_yaml_schema_decides_the_parsed_value(self):
        """Решение владельца 03.11: `str.as_yaml` разбирает схемой тела — одна строка, разные схемы, разный ответ;
        варианты — ровно схемы разборщика ядра; умолчание `core`; незнакомая схема — ошибка загрузки дерева."""
        from kernel.lib.yaml.schema import SCHEMAS
        from kernel.rules import AssertionTreeLoadError
        assertion = next(item for item in self.kernel.rules.kernel_get_assertions_atomic() if item.name == 'str.as_yaml')
        schema = next(parameter for parameter in assertion.schema if parameter.name == 'schema')
        self.assertEqual((schema.kind, schema.default, set(schema.choices)), ('choice', 'core', set(SCHEMAS)))
        is_string = inner('dict.each_value', inner=inner('str.value_in', values=['yes', 'null', '0644']))
        for text in ('x: yes', 'x: null', 'x: 0644'):
            with self.subTest(text=text):
                verdicts = {name: self.parse(self.kernel, {'assert': 'str.as_yaml', 'schema': name,
                                                           'inner': is_string}).check(text) is True
                            for name in ('strict', 'core', 'yaml11')}
                self.assertTrue(verdicts['strict'], f'{text!r} в строгом YAML ядра — строка')
                self.assertNotEqual(verdicts, {name: True for name in verdicts}, f'{text!r}: схемы не различились')
        self.assertIsNot(self.parse(self.kernel, {'assert': 'str.as_yaml', 'inner': is_string}).check('x: 0644'), True,
                         'без параметра — core, как прежде: 0644 — целое')
        loaded = self.parse(self.kernel, {'assert': 'str.as_yaml', 'schema': 'toml', 'inner': is_string})
        self.assertNotEqual(loaded.issues, (), 'незнакомая схема — заглушка с причиной')
        with self.assertRaises(AssertionStubError):
            loaded.check('x: yes')
        with self.assertRaises(AssertionTreeLoadError):
            self.parse(self.kernel, {'assert': 'str.as_yaml', 'schema': 'toml', 'inner': is_string}, strict=True)
        prose = self.parse(self.kernel, {'assert': 'str.as_yaml', 'schema': 'strict', 'inner': is_string})
        self.assertIn('strict', prose.prose('ru'))
        self.assertIn('strict', prose.prose('en'))

    def test_catalog_is_fully_registered_and_tested(self):
        catalog = catalog_names()
        registered = {assertion.name for assertion in self.kernel.rules.kernel_get_assertions_atomic()
                      if assertion.owner == 'kernel'}
        self.assertEqual(sorted(catalog - registered), [], 'имена каталога без регистрации')
        self.assertEqual(sorted(registered - catalog), [], 'встроенные вне каталога')
        self.assertEqual(sorted(catalog - set(CASES)), [], 'имена каталога без теста')
        self.assertGreaterEqual(len(catalog), 150)

    def test_builtins_are_not_nan_fragile(self):
        tree = self.parse(self.kernel, {'assert': 'num.in_range', 'min': 0, 'max': 1})
        self.assertIsNot(tree.check(math.nan), True)
