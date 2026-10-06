# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.12 §4 п.15: очистка пути без обращений к миру (арх 040 §6.3; записка §8).

Функция слепа к диску: чисто текстовая, детерминированная, с честным отказом там, где путь опасен или
невалиден, — молчаливого клампа (`../../x` → `x`) не бывает. С якорем — гарантия «результат внутри якорного
каталога».
"""
from kernel.lib.paths import PathSanitizeError
from tests.contract.kernel.text_render_and_fs._support import RenderContractCase


class SanitizePathTest(RenderContractCase):
    def setUp(self):
        super().setUp()
        self.kernel = self.make_render_kernel()

    def clean(self, path, anchor=None):
        return self.kernel.kernel_sanitize_path_atomic(path, anchor)

    def refused(self, path, anchor=None):
        with self.assertRaises(PathSanitizeError, msg=f'{path!r} (якорь {anchor!r}) должен быть отвергнут'):
            self.clean(path, anchor)

    def test_null_byte_is_refused(self):
        self.refused('/home/u/a\x00b')

    def test_unicode_is_nfc(self):
        self.assertEqual(self.clean('/home/cafe\u0301'), '/home/caf\u00e9')

    def test_empty_and_dot_components_collapse(self):
        self.assertEqual(self.clean('//home///u/./notes/'), '/home/u/notes')
        self.assertEqual(self.clean('a/./b'), 'a/b')

    def test_dot_dot_collapses_honestly(self):
        self.assertEqual(self.clean('/home/u/x/../y'), '/home/u/y')
        self.assertEqual(self.clean('a/b/../c'), 'a/c')

    def test_escape_above_start_is_refused_not_clamped(self):
        self.refused('/home/../../etc')
        self.refused('../x')
        self.refused('a/../../x')

    def test_backslash_is_a_separator(self):
        self.assertEqual(self.clean('a\\b\\c'), 'a/b/c')
        self.refused('a\\..\\..\\x')

    def test_windows_drive(self):
        self.assertEqual(self.clean('C:\\Users\\u\\file.txt'), 'C:/Users/u/file.txt')
        self.refused('C:/..')

    def test_root(self):
        self.assertEqual(self.clean('/'), '/')

    def test_empty_path_is_refused(self):
        self.refused('')
        self.refused('a/..')

    def test_length_limits(self):
        self.refused('/' + 'x' * 256)                          # компонент длиннее NAME_MAX
        self.clean('/' + 'x' * 255)
        self.refused('/' + '/'.join(['y' * 200] * 21))          # путь длиннее PATH_MAX

    def test_windows_reserved_names(self):
        for name in ('CON', 'con.txt', 'Prn', 'AUX.log', 'nul', 'COM1', 'com9.x', 'LPT1', 'lpt9.tar.gz'):
            self.refused(f'/data/{name}')
        self.assertEqual(self.clean('/data/CONSOLE'), '/data/CONSOLE')
        self.assertEqual(self.clean('/data/COM10'), '/data/COM10')

    def test_trailing_dots_and_spaces(self):
        self.refused('/data/name.')
        self.refused('/data/name /x')

    def test_forbidden_characters(self):
        for bad in ('a<b', 'a>b', 'a"b', 'a|b', 'a?b', 'a*b', 'a\x01b', 'a\x1fb', 'a:b'):
            self.refused(f'/data/{bad}')

    def test_anchor_keeps_result_inside(self):
        self.assertEqual(self.clean('sub/file.md', '/home/u'), '/home/u/sub/file.md')
        self.assertEqual(self.clean('/home/u/x', '/home/u'), '/home/u/x')
        self.assertEqual(self.clean('a/../b', '/home/u'), '/home/u/b')
        self.refused('/etc/passwd', '/home/u')
        self.refused('../x', '/home/u')
        self.refused('/home/user2/x', '/home/u')               # префикс строки, но не каталога
        self.refused('/home/u/../x', '/home/u')

    def test_deterministic_and_idempotent(self):
        for raw in ('//a/./b/../c', 'C:\\x\\.\\y', '/home/cafe\u0301/n'):
            once = self.clean(raw)
            self.assertEqual(self.clean(raw), once)
            self.assertEqual(self.clean(once), once)

    def test_type_is_checked(self):
        with self.assertRaises(TypeError):
            self.clean(b'/home')
        with self.assertRaises(TypeError):
            self.clean('/home', anchor=3)
