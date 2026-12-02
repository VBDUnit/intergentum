# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Шрифты ОС для команд (решение владельца 03.11): правило прогона «папка шрифтов ОС — только чтение» и фильтр двери
шрифтов в доступе к файлам (`access.FsAccess`). Путь целиком — настоящим тулом оболочки (`cat`, `ls`, `echo`, `cp`).

Папка шрифтов в тестах — своя временная: дверь модуля (`state.FONTS` и её же у доступа к файлам) подменяется дверью с
тем же кодом и своим корнем (и политикой системы — так проверяются Windows и macOS на этой машине). По правилу двери
— тест: чужое расширение, чужая папка, подкаталог на Windows/macOS, ссылка наружу на Linux, запись.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import importlib
import os

from tests.stand.safe_shell._support import MODULE, ShellStandCase


class FontFolderTest(ShellStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.gate_lib = importlib.import_module(f'modules.{MODULE}.lib.fontgate')
        self.fonts = importlib.import_module(f'modules.{MODULE}.fonts')
        self.shell = importlib.import_module(f'modules.{MODULE}.shell')
        self.font_root = os.path.join(self.work, 'osfonts')
        os.makedirs(os.path.join(self.font_root, 'truetype'))
        for path, data in (('Top.ttf', b'top-font\n'), ('notes.txt', b'not a font\n'),
                           (os.path.join('truetype', 'Deep.otf'), b'deep-font\n')):
            with open(os.path.join(self.font_root, path), 'wb') as stream:
                stream.write(data)
        self.put('outside.ttf', b'secret\n')
        os.symlink(os.path.join(self.work, 'outside.ttf'), os.path.join(self.font_root, 'Escape.ttf'))
        os.symlink('Top.ttf', os.path.join(self.font_root, 'Alias.ttf'))
        access = self.module_state.ACCESS
        self.real_gate = self.module_state.FONTS
        self.addCleanup(setattr, self.module_state, 'FONTS', self.real_gate)
        self.addCleanup(setattr, access, '_fonts', access._fonts)

    def use(self, system, world=None):
        world = world or self.fonts.ActsWorld(self.module_state.CTX)
        gate = self.gate_lib.Gate(system, self.font_root, world)
        self.module_state.FONTS = gate
        self.module_state.ACCESS._fonts = gate

    def os_world(self):
        return importlib.import_module(f'modules.{MODULE}.lib.fontgate.os_world').OsWorld()

    def path(self, *parts):
        return '/'.join((self.font_root,) + parts)

    async def test_module_rule_is_the_os_font_folder_read_only(self):
        self.assertIsNotNone(self.real_gate)
        rules, _place = self.shell.rules_for(None)
        self.assertIn((self.real_gate.root, 'ro'), [tuple(rule) for rule in rules])
        rules, _place = self.shell.rules_for(f'{self.real_gate.root} r')
        self.assertEqual(sum(1 for path, _mode in rules if path == self.real_gate.root), 1)

    async def test_font_switch_preserves_explicit_read_and_rejects_writes(self):
        self.use('linux')
        settings = self.module_state.SETTINGS.paths
        self.addCleanup(setattr, settings, 'auto_system_fonts', settings.auto_system_fonts)
        for enabled in (True, False):
            settings.auto_system_fonts = enabled
            rules, _ = self.shell.rules_for(None)
            self.assertEqual(any(path == self.font_root for path, _ in rules or ()), enabled)
            rules, _ = self.shell.rules_for(self.font_root + ' r')
            self.assertIn((self.font_root, 'ro'), list(map(tuple, rules)))
            with self.assertRaisesRegex(ValueError, 'System fonts are read-only'):
                self.shell.rules_for(self.font_root + ' r; ' + self.path('truetype') + ' rw')

    async def test_font_file_is_read_and_listing_is_filtered(self):
        self.use('linux', self.os_world())
        text = self.text_of(await self.call(f'cat {self.path("Top.ttf")} {self.path("Alias.ttf")} '
                                            f'{self.path("truetype", "Deep.otf")} && ls {self.font_root}', 'cat, ls'))
        self.assertEqual(text.count('top-font'), 2)
        self.assertIn('deep-font', text)
        self.assertIn('Top.ttf', text)
        self.assertNotIn('notes.txt', text, 'листинг: только то, что дверь допускает')
        self.assertNotIn('Escape.ttf', text)
        self.assert_no_warnings(self.kernel)

    async def test_font_file_with_two_names_is_refused(self):
        """Жёсткая ссылка (решение владельца 04.11): дверь отдаёт настоящее число имён файла, и защита слоя от файлов с
        несколькими именами действует в папке шрифтов, как везде."""
        os.link(os.path.join(self.font_root, 'Top.ttf'), os.path.join(self.font_root, 'Twin.ttf'))
        for world in (None, self.os_world()):
            with self.subTest(world='acts' if world is None else 'os'):
                self.use('linux', world)
                self.assertEqual(self.module_state.FONTS.names(self.path('Twin.ttf')), 2)
                text = self.text_of(await self.call(f'cat {self.path("Twin.ttf")}', 'cat'))
                self.assertNotIn('top-font', text)
                self.assertNotIn('[exit code: 0]', text)

    async def test_other_extension_is_refused(self):
        self.use('linux')
        text = self.text_of(await self.call(f'cat {self.path("notes.txt")}', 'cat'))
        self.assertNotIn('not a font\n', text)
        self.assertNotIn('[exit code: 0]', text)

    async def test_foreign_folder_stays_closed(self):
        self.use('linux')
        text = self.text_of(await self.call(f'cat {self.work}/outside.ttf', 'cat'))
        self.assertNotIn('secret\n', text)

    async def test_subfolder_is_refused_on_windows_and_macos(self):
        for system in ('windows', 'darwin'):
            with self.subTest(system=system):
                self.use(system)
                text = self.text_of(await self.call(f'cat {self.path("truetype", "Deep.otf")}', 'cat'))
                self.assertNotIn('deep-font', text)
                text = self.text_of(await self.call(f'cat {self.path("Top.ttf")}', 'cat'))
                self.assertIn('top-font', text)

    async def test_link_out_of_the_folder_is_refused(self):
        self.use('linux', self.os_world())
        text = self.text_of(await self.call(f'cat {self.path("Escape.ttf")}', 'cat'))
        self.assertNotIn('secret\n', text)

    async def test_writing_into_the_folder_is_refused(self):
        self.use('linux')
        for line, commands in ((f'echo x > {self.path("New.ttf")}', 'echo'),
                               (f'cp {self.work}/outside.ttf {self.path("Copy.ttf")}', 'cp')):
            with self.subTest(line=line):
                text = self.text_of(await self.call(line, commands, paths=f'{self.work} r'))
                self.assertNotIn('[exit code: 0]', text)
        self.assertEqual(sorted(os.listdir(self.font_root)), ['Alias.ttf', 'Escape.ttf', 'Top.ttf', 'notes.txt',
                                                              'truetype'])

    async def test_access_refuses_writes_even_past_the_rules(self):
        """Фильтр — в доступе к файлам, а не только в правилах прогона: запись в папку шрифтов мимо обёртки правил
        получает «доступ запрещён»."""
        self.use('linux')
        access = self.module_state.ACCESS
        for call in (lambda: access.write(self.path('New.ttf'), b'x'), lambda: access.make_directory(self.path('d')),
                     lambda: access.remove(self.path('Top.ttf')),
                     lambda: access.move(self.path('Top.ttf'), f'{self.work}/stolen.ttf'),
                     lambda: access.read(self.path('notes.txt'))):
            with self.assertRaises(PermissionError):
                call()
        self.assertTrue(os.path.exists(os.path.join(self.font_root, 'Top.ttf')))
