# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Шрифты ОС у документов — только дверью шрифтов (`lib/fontgate`; решение владельца 03.11). `[render].system_fonts`
остаётся выключателем «шрифты ОС или только встроенные», но включённый открывает только дверь: у microviz и micropdf
системные папки ОС, окружение и реестр Windows выключены (`system=False`), папка — одна (папка шрифтов ОС), хост
шрифтов — дверь; у своей копии microimg файловые методы двери либы заменяет дверь шрифтов. Правила самой двери —
стенд картинок (`tests/stand/images/test_fonts.py`): код двери один, копии — механические (`tools/sync_libs.py`).

Настройка шрифтов процесса — работа воркера (`engine.setup` зовёт предок пуловых сеансов); здесь её зовут в процессе
теста и возвращают как было.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import importlib

from tests.stand.documents._support import MODULE, DocumentsStandCase


class DocumentFontsStand(DocumentsStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.gate_lib = importlib.import_module(f'modules.{MODULE}.lib.fontgate')
        self.img = importlib.import_module(f'modules.{MODULE}.lib.microimg')
        self.libs = self.engine.libs()
        previous_door, previous_fonts = self.img.get_host(), list(self.engine._FONTS)
        previous_hosts = list(self.engine._FONT_HOST)

        def restore():
            self.img.set_host(previous_door)
            self.engine._FONTS[:] = previous_fonts
            self.engine._FONT_HOST[:] = previous_hosts
        self.addCleanup(restore)

    def sources(self):
        _read, _ooxml, _docx, micropdf, microviz = self.libs
        return microviz.font_sources(), micropdf.font_sources()

    async def test_switch_on_opens_only_the_font_gate(self):
        self.engine._FONTS[:] = []
        self.engine.setup(True)
        host = self.engine._FONT_HOST[0]
        self.assertIsInstance(host, self.gate_lib.MicrodocFontHost)
        root = self.gate_lib.os_gate()
        for found in self.sources():
            self.assertFalse(found['system'], 'системные папки ОС, окружение и реестр Windows — выключены')
            self.assertIs(found['host'], host)
            self.assertEqual(tuple(found['dirs']), () if root is None else (root.root,))
        door = self.img.get_host()
        self.assertIsInstance(door, self.gate_lib.MicroimgDoor)
        self.assertTrue(self.img.system_fonts_enabled())
        self.assertEqual(door.font_dirs(), [] if root is None else [root.root])
        self.assertEqual((host.env('MICRODOC_FONTS'), host.home(), host.font_registry()), (None, '', []))

    async def test_switch_off_leaves_only_built_in_fonts(self):
        self.engine._FONTS[:] = []
        self.engine.setup(False)
        for found in self.sources():
            self.assertEqual((found['system'], tuple(found['dirs'])), (False, ()))
        self.assertFalse(self.img.system_fonts_enabled())
        self.assertIsInstance(self.img.get_host(), self.gate_lib.MicroimgDoor, 'дверь стоит и выключенной')
        self.engine.setup(True)
        door = self.img.get_host()
        self.engine.setup(False)
        self.assertIs(self.img.get_host(), door, 'дверь ставится один раз')
