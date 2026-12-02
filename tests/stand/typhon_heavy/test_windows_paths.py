# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Пути Windows в песочнице TyphonHeavy (трасса `clove` 06.11, либа 0.8.1) и ошибка настройки хоста.

Первая часть — без ядра системы: ядро ФС модуля (`chunk_core.py`) под слоем правил библиотеки, с хозяином-заглушкой в
памяти, который отвечает по протоколу канала и не различает регистр, как диск Windows. Правила — как у модуля на
Windows: папка шрифтов ОС только на чтение и рабочая папка. Вторая часть — настоящий тул: набор правил, который
библиотека не принимает, даёт агенту свои слова «дело не в скрипте», а оператору — оповещение с причиной."""
import importlib
import importlib.util
import os
import unittest

from kernel.serialization import kernel_deserialize_value_non_atomic, kernel_serialize_value_non_atomic
from tests.stand.typhon_heavy._support import MODULE, HeavyStandCase

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
CORE_FILE = os.path.join(ROOT, 'modules', 'typhon_heavy', 'external_environment', 'chunk_core.py')


def _load_core():
    spec = importlib.util.spec_from_file_location('typhon_heavy_core_windows_test', CORE_FILE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _WindowsHost:
    """Хозяин канала в памяти: файлы по пути без учёта регистра (как NTFS), ответы — как у `channel.py`."""

    def __init__(self, files):
        self.files = {path.casefold(): data for path, data in files.items()}
        self.asked = []

    def ask(self, request):
        operation, *args = kernel_deserialize_value_non_atomic(request)
        self.asked.append((operation, args[0] if args else None))
        return kernel_serialize_value_non_atomic(self._answer(operation, args))

    def _answer(self, operation, args):
        if operation == 'config':
            return ('ok', {'window': 1 << 20, 'inline': 1 << 20})
        key = args[0].casefold() if args else ''
        if operation in ('stat', 'lstat'):
            if key in self.files:
                return ('ok', {'size': len(self.files[key]), 'kind': 'file', 'mtime': None, 'atime': None,
                               'btime': None, 'metatime': None, 'nlink': 1})
            if any(path.startswith(key.rstrip('/') + '/') for path in self.files):
                return ('ok', {'size': 0, 'kind': 'dir', 'mtime': None, 'atime': None, 'btime': None,
                               'metatime': None, 'nlink': None})
            return ('ok', None)
        if operation == 'read':
            data = self.files.get(key)
            if data is None:
                return ('error', 2, 'No such file or directory')
            start, size = args[1], args[2]
            return ('ok', data[start:] if size is None else data[start:start + size])
        if operation in ('write', 'append'):
            self.files[key] = (self.files.get(key, b'') if operation == 'append' else b'') + args[1]
            return ('ok', None)
        return ('error', 1, 'not supported here')


class WindowsRulesTest(unittest.TestCase):
    def setUp(self):
        core_module = _load_core()
        milieu = importlib.import_module('milieu_fs')
        layer = importlib.import_module('fs_layer')
        self.host = _WindowsHost({'C:/Windows/Fonts/Arial.ttf': b'font', 'C:/Users/u/Work/a.txt': b'work',
                                  'C:/Users/u/Secret/s.txt': b'secret', 'D:/Users/u/Work/a.txt': b'other'})
        core = core_module.build_core(base='C:/Users/u/Work', channel=self.host)
        ruled = layer.RuledCore(core, [('/mnt/attachments_in_feed_as_files/agent_fixture', 'ro'), ('C:/Windows/Fonts', 'ro'), ('C:/Users/u/Work', 'rw')],
                                fold=True)
        self.sfs = milieu.Milieu(core=ruled).sfs

    def attempt(self, call, *args):
        try:
            call(*args)
        except PermissionError:
            return 'denied'
        except FileNotFoundError:
            return 'missing'
        return 'ok'

    def test_font_folder_reads_in_any_case_and_separator(self):
        for path in ('C:/Windows/Fonts/Arial.ttf', 'c:\\windows\\fonts\\arial.ttf', 'C:\\Windows\\Fonts\\Arial.ttf'):
            with self.subTest(path):
                self.assertEqual(self.sfs.read_bytes(path), b'font')

    def test_change_directory_across_windows_and_virtual_roots(self):
        virtual = '/mnt/attachments_in_feed_as_files/agent_fixture'
        self.host.files[virtual + '/visible.txt'] = b'attachment'
        self.sfs.chdir(virtual)
        self.assertEqual(self.sfs.getcwd(), virtual)
        self.assertEqual(self.sfs.read_bytes('visible.txt'), b'attachment')
        self.assertEqual(self.attempt(self.sfs.write_bytes, 'no.txt', b'x'), 'denied')
        self.sfs.chdir('C:/Windows/Fonts')
        self.assertEqual(self.sfs.read_bytes('Arial.ttf'), b'font')
        self.assertEqual(self.attempt(self.sfs.chdir, 'D:/Users/u/Work'), 'missing')
        self.assertEqual(self.sfs.getcwd(), 'C:/Windows/Fonts')

    def test_font_folder_is_read_only(self):
        self.assertNotEqual(self.attempt(self.sfs.write_bytes, 'C:/Windows/Fonts/x.ttf', b'x'), 'ok')
        self.assertNotIn(('write', 'C:/Windows/Fonts/x.ttf'), self.host.asked, 'до хозяина запись не дошла')

    def test_working_folder_by_absolute_and_relative_path(self):
        self.assertEqual(self.sfs.read_bytes('C:/Users/u/Work/a.txt'), b'work')
        self.assertEqual(self.sfs.read_bytes('a.txt'), b'work', 'относительный — от рабочей папки')
        self.sfs.write_bytes('new.txt', b'n')
        self.assertEqual(self.host.files['c:/users/u/work/new.txt'], b'n')

    def test_other_folder_and_other_drive_stay_closed(self):
        for path in ('C:/Users/u/Secret/s.txt', 'D:/Users/u/Work/a.txt', 'C:/Users/u/Work_x/a.txt',
                     '../Secret/s.txt'):
            with self.subTest(path):
                self.assertNotEqual(self.attempt(self.sfs.read_bytes, path), 'ok')
        self.assertFalse(any(path and path.casefold().startswith(('c:/users/u/secret', 'd:/'))
                             for _op, path in self.host.asked), 'закрытое не спрашивалось у хозяина')


class HostSetupTest(HeavyStandCase):
    """Набор правил, который библиотека не принимает, — ошибка настройки хоста, а не скрипта."""

    async def test_rejected_rule_gives_own_words_and_operator_notice(self):
        access = importlib.import_module(f'modules.{MODULE}.access')
        original = access.font_rule
        access.font_rule = lambda declared, fold: [('relative/fonts', 'ro')]
        self.addCleanup(setattr, access, 'font_rule', original)
        _, answer = await self.call(script='print(1)\n2')
        text = self.text_of(answer)
        self.assertIn('Error before the script ran', text)
        self.assertIn('not a problem in the script', text)
        self.assertNotIn('restricted', text, 'текст библиотеки в ленту не идёт')
        self.assertNotIn('relative/fonts', text, 'причина — только оператору')
        notices = self.notifications(self.kernel, code='typhon_heavy.host_setup')
        self.assertTrue(notices)
        self.assertIn('relative/fonts', str(notices[-1]))


if __name__ == '__main__':
    unittest.main()
