# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Две двери модуля к библиотеке на том же golden-наборе, что тулы и эффекторы (навык content-modules §10): команда
оболочки `identify` (`.safe_shell/images.py`) и фасад Pillow в скрипте TyphonHeavy (`.facades/`) узнают каждый
растровый формат и называют его размер.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import unittest

from tests.stand.images import golden
from tests.stand.images.test_commands import ImagesCommandsStandCase
from tests.stand.typhon_heavy._support import HAS_IMAGES, HeavyStandCase

RASTER = [name for name in golden.HANDMADE if name not in golden.VECTOR]


def file_name(name):
    return f'golden_{name}.{golden.HANDMADE[name][2]}'


class ShellDoorTest(ImagesCommandsStandCase):
    async def test_identify_names_every_raster_format(self):
        for name in RASTER:
            self.put(file_name(name), golden.HANDMADE[name][0]())
        line = 'identify ' + ' '.join(f'{self.work}/{file_name(name)}' for name in RASTER)
        text = self.text_of(await self.call(line, 'identify', paths=f'{self.work} r'))
        self.assertIn('[exit code: 0]', text)
        for name in RASTER:
            with self.subTest(format=name):
                self.assertIn(f'{file_name(name)} ', text)
        self.assertEqual(text.count(f' {golden.WIDTH}x{golden.HEIGHT} '), len(RASTER), text)


@unittest.skipUnless(HAS_IMAGES, 'модуля изображений нет')
class FacadeDoorTest(HeavyStandCase):
    async def test_pillow_opens_every_raster_format(self):
        await self.catalog_ready()
        for name in RASTER:
            self.put(file_name(name), golden.HANDMADE[name][0]())
        names = ', '.join(f'"{self.work}/{file_name(name)}"' for name in RASTER)
        script = f'[Image.open(path).size for path in [{names}]]'
        _, answer = await self.call(script=script, packages='Pillow', paths=f'{self.work} r')
        text = self.text_of(answer)
        self.assertEqual(text.count(f'({golden.WIDTH}, {golden.HEIGHT})'), len(RASTER), text)
