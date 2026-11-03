# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.12 §4 п.15: очистка пути без обращений к миру (арх 040 §6.3; записка §8).

Функция слепа к диску: чисто текстовая, детерминированная, с честным отказом там, где путь опасен или
невалиден, — молчаливого клампа (`../../x` → `x`) не бывает. С якорем — гарантия «результат внутри якорного
каталога».
"""
from kernel.lib.paths import PathSanitizeError
from tests._support import world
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


#: Пути и единый ответ «абсолютный ли» (ТЗ 1.15ж, пакет 4.14: R-03). Голое `C:` — корень диска (вердикт к отчёту 1.15ж,
#: вопрос 11: текущего каталога диска в системе нет, иначе его не прочесть); `C:папка` — не абсолютный; цифра — не буква
#: диска; UNC `\\srv` — абсолютный.
ABSOLUTE_CASES = (('/x', True), ('C:/x', True), ('c:\\x', True), ('\\\\srv\\share', True), ('//srv/share', True),
                  ('C:', True), ('C:x', False), ('1:/x', False), ('Ж:/x', False), ('a/b', False), ('', False))


class AbsolutePathTest(RenderContractCase):
    """Одно определение «абсолютный путь» на всё ядро: либа путей, утверждение `str.is_absolute_path`, включения
    файлов (база и разрешение относительного) — одинаковый ответ."""

    def test_one_answer_for_every_case(self):
        from kernel.lib.paths import is_absolute_path
        for path, expected in ABSOLUTE_CASES:
            with self.subTest(path=path):
                self.assertIs(is_absolute_path(path), expected)

    def test_consumers_use_the_library_function(self):
        import ast
        import os
        from kernel.lib import paths
        from kernel.rules.builtin import str_
        self.assertIs(str_.is_absolute_path, paths.is_absolute_path)
        root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(
            world.abspath(__file__))))))
        for relative in ('kernel/includes/driver.py', 'kernel/includes/expand.py'):
            tree = ast.parse(world.read_bytes(os.path.join(root, relative)))
            own = [node.lineno for node in ast.walk(tree)
                   if isinstance(node, ast.Attribute) and node.attr == 'isabs']
            self.assertEqual(own, [], f'{relative}: своё определение абсолютного пути')

    def test_bare_drive_is_the_drive_root_and_a_drive_with_a_name_is_refused_with_a_hint(self):
        """Вердикт к отчёту 1.15ж, вопрос 11: голое «C:» значит только диск C — его корень; «C:папка» двусмысленно —
        отказ с подсказкой, как написать."""
        kernel = self.make_render_kernel()
        self.assertEqual(kernel.kernel_sanitize_path_atomic('C:'), 'C:/')
        self.assertEqual(kernel.kernel_sanitize_path_atomic('c:'), 'C:/')
        with self.assertRaises(PathSanitizeError) as caught:
            kernel.kernel_sanitize_path_atomic('C:папка')
        self.assertIn('C:/папка', str(caught.exception))


class IsAbsolutePathDoorTest(RenderContractCase):
    """Дверь «путь абсолютный?» для модулей (решение владельца 03.11): то же определение, что у ядра
    (`kernel.lib.paths.is_absolute_path`), — шесть мест модулей писали своё «начинается с /» и на Windows считали
    `C:\\…` относительным (трасса durban, `check_skill`)."""

    def test_the_door_answers_with_the_kernel_definition(self):
        kernel = self.make_render_kernel()
        cases = {'/home/u/x': True, 'C:\\Users\\u\\x': True, 'c:/x': True, 'C:': True, '\\\\srv\\share\\x': True,
                 '3d_graphics': False, 'a/b': False, 'C:папка': False, '1:/x': False, '': False}
        for path, absolute in cases.items():
            with self.subTest(path=path):
                self.assertIs(kernel.kernel_is_absolute_path_atomic(path), absolute)

    def test_not_a_string_is_a_type_error(self):
        with self.assertRaises(TypeError):
            self.make_render_kernel().kernel_is_absolute_path_atomic(1992)
