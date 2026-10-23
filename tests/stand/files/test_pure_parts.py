# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Чистые части модуля работы с файлами без тулов: расстояние и выбор кандидата (`fuzzy`), маски имён (`globbing`),
заголовки и разделы markdown (`markdown`), кодировки (`textio`), ступени лестницы правки модуля (`fuzzy_edit`).

Код модуля — из копии, которую загрузил стенд (`importlib` после загрузки): прямой импорт из репозитория занял бы имя
пакета другой папкой (навык `modules` §15а).

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import codecs
import importlib

from tests.stand.files._support import FilesStandCase


def part(name):
    return importlib.import_module(f'modules.files.{name}')


class FuzzyTest(FilesStandCase):
    async def test_distance_with_cutoff(self):
        fuzzy = part('fuzzy')
        self.assertEqual(fuzzy.distance('kitten', 'sitting'), 3)
        self.assertEqual(fuzzy.distance('', 'abc'), 3)
        self.assertEqual(fuzzy.distance('same', 'same'), 0)
        self.assertGreater(fuzzy.distance('a' * 50, 'b' * 50, limit=5), 5)
        self.assertAlmostEqual(fuzzy.similarity('config.yaml', 'confg.yaml'), 10 / 11)

    async def test_pick_exact_fuzzy_ambiguous_none(self):
        fuzzy = part('fuzzy')
        self.assertEqual(fuzzy.pick('config.yaml', ['config.yaml', 'x'], 0.85, 0.05, 3).kind, 'exact')
        picked = fuzzy.pick('confg.yaml', ['config.yaml', 'readme.md'], 0.85, 0.05, 3)
        self.assertEqual((picked.kind, picked.choice), ('fuzzy', 'config.yaml'))
        self.assertEqual(fuzzy.pick('confg.yml', ['config.yml', 'confi.yml'], 0.85, 0.05, 3).kind, 'ambiguous')
        none = fuzzy.pick('zzz', ['config.yaml'], 0.85, 0.05, 3)
        self.assertEqual((none.kind, none.similar), ('none', ()))

    async def test_headings_normalized(self):
        fuzzy = part('fuzzy')
        self.assertEqual(fuzzy.normalize_heading('## 2.1. **Установка**: [v2]'), fuzzy.normalize_heading('установка'))
        self.assertTrue(fuzzy.word_inside('ли', 'вы ли'))
        self.assertFalse(fuzzy.word_inside('ли', 'линукс'))


class GlobTest(FilesStandCase):
    async def test_masks(self):
        globbing = part('globbing')
        self.assertTrue(globbing.matches('main.py', '*.py'))
        self.assertTrue(globbing.matches('a1.txt', 'a?.txt'))
        self.assertTrue(globbing.matches('b.md', '[abc].md'))
        self.assertFalse(globbing.matches('d.md', '[abc].md'))
        self.assertTrue(globbing.matches('d.md', '[!abc].md'))
        self.assertTrue(globbing.matches('x5', 'x[0-9]'))
        self.assertTrue(globbing.matches('MAIN.PY', '*.py', case_sensitive=False))
        self.assertFalse(globbing.matches('MAIN.PY', '*.py', case_sensitive=True))
        self.assertTrue(globbing.matches('[', '['))
        self.assertEqual(globbing.split_patterns(' *.py ; *.md;;'), ('*.py', '*.md'))

    async def test_no_catastrophic_backtracking(self):
        globbing = part('globbing')
        self.assertFalse(globbing.matches('a' * 5000 + 'b', '*a*a*a*a*a*a*a*a*c'))


class MarkdownTest(FilesStandCase):
    async def test_atx_setext_and_fences(self):
        markdown = part('markdown')
        lines = ['Title', '=====', '', '```', '# not a heading', '```', '## Sub ##', 'text', 'Other', '-----']
        found = markdown.headings(lines)
        self.assertEqual([(h.level, h.text, h.line) for h in found], [(1, 'Title', 0), (2, 'Sub', 6), (2, 'Other', 8)])
        self.assertEqual(markdown.section_end(found, found[1], len(lines)), 8)

    async def test_path_through_levels(self):
        markdown = part('markdown')
        lines = ['# A', '## Linux', 'x', '# B', '## Linux', 'y']
        found = markdown.headings(lines)
        picked = markdown.find_section(found, 'B > Linux', len(lines), 0.85, 0.05, 3)
        self.assertEqual(picked.choice.line, 4)
        self.assertEqual(markdown.find_section(found, 'Linux', len(lines), 0.85, 0.05, 3).kind, 'ambiguous')


class TextIoTest(FilesStandCase):
    async def test_decode_and_encode_like(self):
        textio = part('textio')
        decoded = textio.decode(codecs.BOM_UTF8 + 'строка\r\nещё\r\n'.encode('utf-8'))
        self.assertEqual((decoded.codec, decoded.newline, decoded.bom), ('utf-8', 'crlf', codecs.BOM_UTF8))
        self.assertEqual(textio.encode_like('новое\nещё', decoded), codecs.BOM_UTF8 + 'новое\r\nещё'.encode())
        self.assertTrue(textio.looks_binary(b'\x89PNG\r\n\x1a\n\x00\x00'))
        self.assertFalse(textio.looks_binary('обычный текст\n'.encode()))
        self.assertFalse(textio.looks_binary(codecs.BOM_UTF16_LE + 'x'.encode('utf-16-le')))
        self.assertEqual(textio.unencodable('ab😀', 'cp1251'), (1, '😀'))
        with self.assertRaises(textio.EncodingError):
            textio.resolve_codec('no-such')

    async def test_damaged_bytes_are_marked(self):
        textio = part('textio')
        decoded = textio.decode(b'abc\xff\xfedef', 'utf-8')
        self.assertTrue(decoded.damaged)
        self.assertIn('�', decoded.text)


class FuzzyEditTest(FilesStandCase):
    def hunk(self, old, new, kind='pair'):
        patchlib = importlib.import_module('modules.files.lib.patchlib')
        ops = [('-', line) for line in old.split('\n')] + [('+', line) for line in new.split('\n')]
        return patchlib.Hunk(index=1, ops=ops, kind=kind, old_text=old, new_text=new)

    async def test_number_labels(self):
        fuzzy_edit = part('fuzzy_edit')
        stripped = fuzzy_edit.strip_numbers(self.hunk('   1→a\n   2→b', '   1→c'))
        self.assertEqual((stripped.old_text, stripped.new_text), ('a\nb', 'c'))
        self.assertIsNone(fuzzy_edit.strip_numbers(self.hunk('a\n   2→b', 'c')))

    async def test_unescape_only_when_file_lacks_escapes(self):
        fuzzy_edit = part('fuzzy_edit')
        self.assertEqual(fuzzy_edit.unescape(self.hunk('a\\nb', 'c'), 'a\nb\n').old_text, 'a\nb')
        self.assertIsNone(fuzzy_edit.unescape(self.hunk('a\\nb', 'c'), 'print("a\\nb")'))

    async def test_levenshtein_margin_and_part_of_line(self):
        fuzzy_edit = part('fuzzy_edit')
        lines = ['alpha = 1', 'beta = 2', 'gamma = 3;']
        changed, landing = fuzzy_edit.levenshtein(self.hunk('gama = 3', 'g = 3'), lines, 0.85, 0.05)
        self.assertEqual(changed.old_text, 'gamma = 3')
        self.assertEqual((landing.first, landing.last), (3, 3))
        twins = ['value = 10', 'value = 11']
        self.assertEqual(fuzzy_edit.levenshtein(self.hunk('valeu = 1', 'x'), twins, 0.85, 0.05)[1], 'none')
        self.assertEqual(fuzzy_edit.levenshtein(self.hunk('value = 1x', 'x'), twins, 0.85, 0.05)[1], 'ambiguous')
