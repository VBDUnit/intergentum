# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Шрифты ОС для скриптов (решение владельца 03.11): правило прогона «папка шрифтов ОС — только чтение» и фильтр двери
шрифтов в обработчике канала ядра ФС. Путь целиком — настоящим тулом `run_python` через фасад-щуп файлов.

Папка шрифтов в тестах — своя временная: дверь модуля (`state.FONTS`) подменяется дверью с тем же кодом и своим
корнем (и политикой системы — так проверяются Windows и macOS на этой машине). По правилу двери — тест: чужое
расширение, чужая папка, подкаталог на Windows/macOS, ссылка наружу на Linux, запись.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import importlib
import os

from tests.stand.typhon_heavy._support import MODULE, HeavyStandCase


class FontFolderTest(HeavyStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.gate_lib = importlib.import_module(f'modules.{MODULE}.lib.fontgate')
        self.fonts = importlib.import_module(f'modules.{MODULE}.fonts')
        self.access = importlib.import_module(f'modules.{MODULE}.access')
        self.font_root = os.path.join(self.work, 'osfonts')
        os.makedirs(os.path.join(self.font_root, 'truetype'))
        for path, data in (('Top.ttf', b'top-font'), ('notes.txt', b'not a font'),
                           (os.path.join('truetype', 'Deep.otf'), b'deep-font')):
            with open(os.path.join(self.font_root, path), 'wb') as stream:
                stream.write(data)
        self.put('outside.ttf', b'secret')
        os.symlink(os.path.join(self.work, 'outside.ttf'), os.path.join(self.font_root, 'Escape.ttf'))
        os.symlink('Top.ttf', os.path.join(self.font_root, 'Alias.ttf'))
        self.real_gate = self.module_state.FONTS
        self.addCleanup(setattr, self.module_state, 'FONTS', self.real_gate)

    def use(self, system, world=None):
        world = world or self.fonts.ActsWorld(self.module_state.CTX)
        self.module_state.FONTS = self.gate_lib.Gate(system, self.font_root, world)

    def os_world(self):
        return importlib.import_module(f'modules.{MODULE}.lib.fontgate.os_world').OsWorld()

    async def probe(self, script):
        await self.catalog_ready()
        _, answer = await self.call(script=script, packages='FileProbe')
        return self.text_of(answer)

    def path(self, *parts):
        return '/'.join((self.font_root,) + parts)

    async def test_module_rule_is_the_os_font_folder_read_only(self):
        self.assertIsNotNone(self.real_gate, 'у Linux, Windows и macOS папка шрифтов ОС известна')
        rules, _base = self.access.rules_for(None)
        self.assertIn((self.real_gate.root, 'ro'), [tuple(rule) for rule in rules])
        rules, _base = self.access.rules_for(f'{self.real_gate.root} r')
        self.assertEqual(sum(1 for path, _mode in rules if path == self.real_gate.root), 1,
                         'агент объявил ту же папку сам — правило модуля не ставится, дубля нет')

    async def test_font_switch_preserves_explicit_read_and_rejects_writes(self):
        self.use('linux')
        settings = self.module_state.SETTINGS.scripts
        self.addCleanup(setattr, settings, 'auto_system_fonts', settings.auto_system_fonts)
        for enabled in (True, False):
            settings.auto_system_fonts = enabled
            rules, _ = self.access.rules_for(None)
            self.assertEqual(any(path == self.font_root for path, _ in rules or ()), enabled)
            rules, _ = self.access.rules_for(self.font_root + ' r')
            self.assertIn((self.font_root, 'ro'), list(map(tuple, rules)))
            with self.assertRaisesRegex(ValueError, 'System fonts are read-only'):
                self.access.rules_for(self.font_root + ' r; ' + self.path('truetype') + ' rw')

    async def test_font_file_is_read_and_listing_is_filtered(self):
        self.use('linux', self.os_world())
        text = await self.probe(f'[probe.read("{self.path("Top.ttf")}"), probe.read("{self.path("Alias.ttf")}"), '
                                f'probe.read("{self.path("truetype", "Deep.otf")}"), probe.names("{self.font_root}")]')
        self.assertIn("b'top-font'", text)
        self.assertIn("b'deep-font'", text)
        self.assertIn("['Alias.ttf', 'Top.ttf', 'truetype']", text, 'листинг: только то, что дверь допускает')
        self.assert_no_warnings(self.kernel)

    async def test_other_extension_is_refused(self):
        self.use('linux')
        text = await self.probe(f'probe.read("{self.path("notes.txt")}")')
        self.assertIn('Error while running', text)
        self.assertNotIn('font gate', text, 'текст отказа двери в скрипт не уходит — «доступ запрещён», как от ОС')
        self.assertNotIn('Result:', text)

    async def test_foreign_folder_stays_closed(self):
        self.use('linux')
        text = await self.probe(f'probe.read("{self.work}/outside.ttf")')
        self.assertIn('Error while running', text)
        self.assertNotIn('secret', text)

    async def test_subfolder_is_refused_on_windows_and_macos(self):
        for system in ('windows', 'darwin'):
            with self.subTest(system=system):
                self.use(system)
                text = await self.probe(f'probe.read("{self.path("truetype", "Deep.otf")}")')
                self.assertIn('Error while running', text)
                self.assertNotIn('deep-font', text)
                # A binary return is summarized by its size. Check the actual bytes in the script.
                script = f'probe.read("{self.path("Top.ttf")}") == b"top-font"'
                _, answer = await self.call(script=script, packages='FileProbe')
                self.assertEqual(self.script_output(answer, 'value'), ['True'], self.text_of(answer))

    async def test_link_out_of_the_folder_is_refused(self):
        self.use('linux', self.os_world())
        text = await self.probe(f'probe.read("{self.path("Escape.ttf")}")')
        self.assertIn('Error while running', text)
        self.assertNotIn('secret', text)

    async def test_writing_into_the_folder_is_refused(self):
        self.use('linux')
        text = await self.probe(f'probe.write("{self.path("New.ttf")}", b"x")')
        self.assertIn('Error while running', text)
        self.assertFalse(os.path.exists(os.path.join(self.font_root, 'New.ttf')))

    async def test_channel_refuses_writes_even_past_the_rules(self):
        """Фильтр — в обработчике канала, а не только в правилах воркера: запись в папку шрифтов, пришедшая каналом
        мимо слоя правил, получает «доступ запрещён»."""
        from kernel.serialization import kernel_deserialize_value_non_atomic, kernel_serialize_value_non_atomic
        self.use('linux')
        channel = importlib.import_module(f'modules.{MODULE}.channel')
        for request in (('write', self.path('New.ttf'), b'x'), ('append', self.path('Top.ttf'), b'x'),
                        ('mkdir', self.path('dir')), ('unlink', self.path('Top.ttf')),
                        ('rename', self.path('Top.ttf'), f'{self.work}/stolen.ttf')):
            with self.subTest(operation=request[0]):
                answer = kernel_deserialize_value_non_atomic(
                    await channel.serve(kernel_serialize_value_non_atomic(request)))
                self.assertEqual(answer[:2], ('error', channel.EACCES))
        with open(os.path.join(self.font_root, 'Top.ttf'), 'rb') as stream:
            self.assertEqual(stream.read(), b'top-font')
        answer = kernel_deserialize_value_non_atomic(await channel.serve(kernel_serialize_value_non_atomic(
            ('read', self.path('notes.txt'), 0, None))))
        self.assertEqual(answer[:2], ('error', channel.EACCES))
