# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Дверь шрифтов ОС (`lib/fontgate`; решение владельца 03.11): ЧТЕНИЕ && ФАЙЛ ШРИФТА && ПАПКА СИСТЕМНЫХ ШРИФТОВ ОС.

По правилу двери — тест: чужое расширение, чужая папка, подкаталог на Windows и macOS (подмена платформы — политика
двери по имени системы), ссылка наружу на Linux (сверка после разыменования), запись. Каждое правило — на обоих мирах
двери: прямо в ОС (так дверь живёт в воркере пула) и актами `fs.*` (так — в процессе системы). Папка шрифтов в тестах
— своя временная (корень двери задаётся); настоящая папка ОС — только в проверке, что модуль поставил дверь.
Плюс: дверь процесса системы у модуля — дверь шрифтов над актами; дверь воркера ставит общий предок пуловых сеансов.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import importlib
import os

from tests.stand.images._support import ImagesStandCase

SYSTEMS = ('linux', 'windows', 'darwin')


class FontGateStand(ImagesStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.gate_lib = importlib.import_module('modules.images.lib.fontgate')
        self.os_world = importlib.import_module('modules.images.lib.fontgate.os_world').OsWorld()
        self.host = importlib.import_module('modules.images.host')
        self.state = importlib.import_module('modules.images.state')
        base = self.tmp_dir('fontgate')
        self.root = os.path.join(base, 'fonts')
        os.makedirs(os.path.join(self.root, 'truetype', 'dejavu'))
        self.write(os.path.join(self.root, 'Top.ttf'), b'top-font')
        self.write(os.path.join(self.root, 'truetype', 'dejavu', 'Deep.otf'), b'deep-font')
        self.write(os.path.join(self.root, 'notes.txt'), b'not a font')
        self.write(os.path.join(self.root, 'bitmap.pcf'), b'bitmap font')
        self.write(os.path.join(base, 'outside.ttf'), b'secret')
        os.symlink(os.path.join(base, 'outside.ttf'), os.path.join(self.root, 'Escape.ttf'))
        os.symlink('notes.txt', os.path.join(self.root, 'Disguised.ttf'))
        os.symlink(os.path.join('truetype', 'dejavu', 'Deep.otf'), os.path.join(self.root, 'Inside.ttf'))
        os.symlink(base, os.path.join(self.root, 'up'))
        self.base = base

    @staticmethod
    def write(path, data):
        with open(path, 'wb') as stream:
            stream.write(data)

    def worlds(self):
        return (('os', self.os_world), ('acts', self.host.ActsWorld(self.state.CTX)))

    def gate(self, system, world):
        return self.gate_lib.Gate(system, self.root, world)

    def path(self, *parts):
        return os.path.join(self.root, *parts)

    def refused(self, gate, path):
        with self.assertRaises(self.gate_lib.FontGateRefused, msg=path) as caught:
            gate.read(path)
        self.assertIsInstance(caught.exception, PermissionError, 'отказ двери — «доступ запрещён» (OSError)')
        return caught.exception.reason

    async def test_font_file_in_the_folder_is_read(self):
        for name, world in self.worlds():
            for system in SYSTEMS:
                with self.subTest(world=name, system=system):
                    self.assertEqual(self.gate(system, world).read(self.path('Top.ttf')), b'top-font')

    async def test_other_extension_is_refused(self):
        for name, world in self.worlds():
            for system in SYSTEMS:
                gate = self.gate(system, world)
                for file in ('notes.txt', 'bitmap.pcf'):
                    with self.subTest(world=name, system=system, file=file):
                        self.assertIn('not a font file', self.refused(gate, self.path(file)))

    async def test_foreign_folder_is_refused(self):
        for name, world in self.worlds():
            for system in SYSTEMS:
                gate = self.gate(system, world)
                with self.subTest(world=name, system=system):
                    self.assertIn('not inside', self.refused(gate, os.path.join(self.base, 'outside.ttf')))
                    self.assertIn('not allowed', self.refused(gate, self.path('truetype', '..', '..', 'outside.ttf')))
                    self.assertFalse(gate.covers(os.path.join(self.base, 'outside.ttf')))

    async def test_subfolders_only_on_linux(self):
        deep = self.path('truetype', 'dejavu', 'Deep.otf')
        for name, world in self.worlds():
            with self.subTest(world=name, system='linux'):
                linux = self.gate('linux', world)
                self.assertEqual(linux.read(deep), b'deep-font')
                self.assertIn(('truetype', 'dir'), [entry[:2] for entry in linux.list_dir(self.root)])
            for system in ('windows', 'darwin'):
                with self.subTest(world=name, system=system):
                    gate = self.gate(system, world)
                    self.assertIn('sub-folders', self.refused(gate, deep))
                    with self.assertRaises(self.gate_lib.FontGateRefused):
                        gate.list_dir(self.path('truetype'))
                    self.assertNotIn('truetype', [entry[0] for entry in gate.list_dir(self.root)])

    async def test_link_out_of_the_folder_is_refused_after_resolving(self):
        gate = self.gate('linux', self.os_world)
        self.assertIn('leads out', self.refused(gate, self.path('Escape.ttf')))
        self.assertIn('leads out', self.refused(gate, self.path('up', 'outside.ttf')))
        self.assertIn('not a font', self.refused(gate, self.path('Disguised.ttf')))
        self.assertEqual(gate.read(self.path('Inside.ttf')), b'deep-font', 'ссылка внутрь папки — законна')
        shown = [entry[0] for entry in gate.list_dir(self.root)]
        self.assertEqual(shown, ['Inside.ttf', 'Top.ttf', 'truetype'], 'листинг: только допущенное, ссылка на папку '
                                                                        'не показывается')
        # Актами — без модуля работы с файлами цель ссылки прочитать нечем: ссылка отвергается целиком.
        acts = self.gate('linux', self.host.ActsWorld(self.state.CTX))
        for link in ('Escape.ttf', 'Inside.ttf'):
            with self.subTest(link=link):
                self.assertIn('link', self.refused(acts, self.path(link)))

    async def test_no_writing(self):
        for name, world in self.worlds():
            gate = self.gate('linux', world)
            with self.subTest(world=name):
                with self.assertRaises(PermissionError):
                    gate.refuse_write(self.path('New.ttf'))
            door = self.gate_lib.MicroimgDoor(gate, object())
            fonts = self.gate_lib.MicrodocFontHost(gate)
            for writer in ('write', 'write_bytes', 'write_file', 'append', 'remove', 'unlink', 'mkdir', 'rename'):
                self.assertFalse(hasattr(gate, writer) or hasattr(door, writer) or hasattr(fonts, writer), writer)
        with open(self.path('Top.ttf'), 'rb') as stream:
            self.assertEqual(stream.read(), b'top-font')

    async def test_door_for_the_library(self):
        gate = self.gate('linux', self.os_world)
        door = self.gate_lib.MicroimgDoor(gate, self.state.HOST)
        self.assertEqual(door.font_dirs(), [gate.root])
        listing = {entry[0]: entry[1] for entry in door.scan_dir(self.root)}
        self.assertEqual(listing, {'Inside.ttf': 'file', 'Top.ttf': 'file', 'truetype': 'dir'})
        with door.open_file(self.path('Top.ttf')) as handle:
            self.assertEqual((handle.size, handle.read_at(0, 3)), (8, b'top'))
        with self.assertRaises(OSError):
            door.open_file(self.path('notes.txt'))
        self.assertIsNone(door.dir_mtime(self.base), 'чужая папка для либы не существует')
        self.assertTrue(callable(door.new_lock), 'прочее — дверь, которую обернули')
        fonts = self.gate_lib.MicrodocFontHost(gate)
        self.assertEqual(fonts.dirs(), (gate.root,))
        self.assertEqual(fonts.read_bytes(self.path('Inside.ttf')), b'deep-font')
        self.assertIsNone(fonts.stat(self.path('Escape.ttf')))
        self.assertEqual((fonts.env('WINDIR'), fonts.home(), fonts.font_registry()), (None, '', []))

    async def test_module_door_in_the_system_process_is_the_gate_over_acts(self):
        door = self.state.HOST
        self.assertTrue(door.font_gate)
        self.assertIsInstance(door._gate._world, self.host.ActsWorld)
        self.assertIs(self.lib.get_host(), door)
        expected = self.gate_lib.root_for(self.gate_lib.system_of(self.host.platform_name(self.state.CTX)), None)
        if expected is not None:
            self.assertEqual(door.font_dirs(), [expected])

    async def test_worker_door_wraps_the_default_door_once(self):
        common = importlib.import_module('modules.images.effectors.common')
        previous = self.lib.get_host()
        bare = importlib.import_module('modules.images.lib.microimg.host_default').DEFAULT_HOST_STATE[0]
        try:
            self.lib.set_host(bare)
            common.prepare({})
            worker = self.lib.get_host()
            self.assertIsInstance(worker, self.gate_lib.MicroimgDoor)
            self.assertIsInstance(worker._gate._world, type(self.os_world))
            common.prepare({})
            self.assertIs(self.lib.get_host(), worker, 'второй раз не оборачивается')
            self.assertTrue(self.lib.system_fonts_enabled())
        finally:
            self.lib.set_host(previous)

    async def test_library_in_the_system_process_reads_an_explicit_font_only_through_the_door(self):
        """Процесс системы (microimg 1.5.0): индекс шрифтов ОС включён — либа строит его вне своих замков, дверью
        шрифтов над актами, без нарушения иерархии замков; в индексе только файлы папки шрифтов ОС; явный файл вне
        папки не открывается."""
        self.assertTrue(self.lib.system_fonts_enabled())
        root = self.state.HOST._gate.root if self.state.HOST.font_dirs() else None
        for font in self.lib.system_fonts():
            path = font if isinstance(font, str) else getattr(font, 'path', None)
            if path is not None and root is not None:
                self.assertTrue(os.path.realpath(path).startswith(os.path.realpath(root)), path)
        with self.assertRaises(self.lib.ImageError):
            self.lib.Font.from_file(os.path.join(self.base, 'outside.ttf'))
        door = self.state.HOST
        found = self.first_font(door._gate, door._gate.root) if door.font_dirs() else None
        if found is None:
            self.skipTest('в папке шрифтов ОС этой машины нет файлов шрифтов')
        self.assertIsInstance(self.lib.Font.from_file(found), self.lib.Font)

    @staticmethod
    def first_font(gate, folder, depth=4):
        """Первый файл шрифта, который дверь показывает (обход её же листингом, не глубже `depth`)."""
        try:
            entries = gate.list_dir(folder)
        except OSError:
            return None
        for name, kind, _real in entries:
            if kind == 'file' and name.lower().endswith(('.ttf', '.otf')):
                return folder + '/' + name
        for name, kind, _real in entries:
            if kind == 'dir' and depth:
                found = FontGateStand.first_font(gate, folder + '/' + name, depth - 1)
                if found is not None:
                    return found
        return None
