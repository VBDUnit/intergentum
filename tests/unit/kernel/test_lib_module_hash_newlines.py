# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Арх 060 «Целостность», «Детерминизм» (канон v26.125): md5 текстового файла модуля — с переводом строк, приведённым к
`\\n` (`\\r\\n` → `\\n`, одиночный `\\r` не трогается); бинарь — байт в байт; текст или бинарь — по спискам расширений
либы, иначе по содержимому (строгий UTF-8 без нулей). Хеш считается по кускам: пара `\\r\\n`, разрезанная границей
куска, — тоже пара."""
import hashlib
import unittest

from kernel.lib import module_hash


def digest(name, *chunks):
    state = module_hash.FileDigest(name)
    for chunk in chunks:
        state.update(chunk)
    return state.hexdigest()


def md5(data):
    return hashlib.md5(data).hexdigest()


class KindTest(unittest.TestCase):
    def test_lists_decide_first(self):
        self.assertEqual(module_hash.kind_by_name('main.py'), module_hash.KIND_TEXT)
        self.assertEqual(module_hash.kind_by_name('a/B.SVG'), module_hash.KIND_TEXT, 'регистр расширения не важен')
        self.assertEqual(module_hash.kind_by_name('lib/x64.dll'), module_hash.KIND_BINARY)
        self.assertEqual(module_hash.kind_by_name('fonts/x.woff2'), module_hash.KIND_BINARY)
        self.assertIsNone(module_hash.kind_by_name('Makefile'), 'неизвестное — по содержимому')
        self.assertIsNone(module_hash.kind_by_name('data.weird'))


class DigestTest(unittest.TestCase):
    def test_text_ignores_crlf_and_keeps_a_lone_cr(self):
        lf = b'a\nb\n'
        self.assertEqual(digest('x.py', b'a\r\nb\r\n'), md5(lf))
        self.assertEqual(digest('x.py', lf), md5(lf))
        self.assertEqual(digest('x.py', b'a\rb'), md5(b'a\rb'), 'одиночный \\r — данные')
        self.assertEqual(digest('x.py', b'a\r\r\nb'), md5(b'a\r\nb'), 'лишний \\r перед парой остаётся')

    def test_pair_split_by_a_chunk_border_is_still_a_pair(self):
        self.assertEqual(digest('x.md', b'a\r', b'\nb'), md5(b'a\nb'))
        self.assertEqual(digest('x.md', b'a\r', b'b'), md5(b'a\rb'))
        self.assertEqual(digest('x.md', b'a\r'), md5(b'a\r'), '\\r в самом конце файла — данные')
        self.assertEqual(digest('x.md', b'a', b'\r', b'\r', b'\n'), md5(b'a\r\n'))

    def test_binary_is_byte_for_byte(self):
        self.assertEqual(digest('x.dll', b'a\r\nb'), md5(b'a\r\nb'))
        self.assertEqual(digest('x.bin', b'a\r', b'\nb'), md5(b'a\r\nb'))

    def test_unknown_extension_by_content(self):
        self.assertEqual(digest('Makefile', b'all:\r\n\techo\r\n'), md5(b'all:\n\techo\n'), 'UTF-8 без нулей — текст')
        self.assertEqual(digest('blob.weird', b'\x00\r\n\xff'), md5(b'\x00\r\n\xff'), 'нулевой байт — бинарь')
        self.assertEqual(digest('blob.weird', b'\xff\r\n'), md5(b'\xff\r\n'), 'не UTF-8 — бинарь')
        self.assertEqual(digest('t.weird', 'я'.encode()[:1], 'я'.encode()[1:] + b'\r\n'), md5('я\n'.encode()),
                         'многобайтный символ, разрезанный границей куска, — всё ещё UTF-8')
        self.assertEqual(digest('t.weird', 'я'.encode()[:1]), md5('я'.encode()[:1]),
                         'оборванный в конце символ — не UTF-8: бинарь')


if __name__ == '__main__':
    unittest.main()
