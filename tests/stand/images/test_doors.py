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


def jpeg_turned(lib, width, height, orientation):
    """jpeg с пометкой EXIF «повернуть» (тег 0x0112) — сегмент APP1 руками сразу за SOI."""
    import struct
    frame = lib.make_frame(width, height, 'bgra8', bytes((10, 20, 200, 255)) * (width * height))
    data = lib.encode_jpeg(frame, quality=95)
    tiff = b'MM\x00*' + struct.pack('>I', 8) + struct.pack('>H', 1) + struct.pack('>HHIHH', 0x0112, 3, 1, orientation,
                                                                                   0) + b'\0\0\0\0'
    app1 = b'Exif\x00\x00' + tiff
    return data[:2] + b'\xff\xe1' + struct.pack('>H', len(app1) + 2) + app1 + data[2:]


@unittest.skipUnless(HAS_IMAGES, 'модуля изображений нет')
class FacadeSettingsTest(HeavyStandCase):
    async def size_in_script(self):
        _, answer = await self.call(script=f'Image.open("{self.work}/side.jpg").size', packages='Pillow',
                                    paths=f'{self.work} r')
        return self.text_of(answer)

    async def test_auto_orient_setting_of_images_reaches_the_facade(self):
        """TyphonHeavy 0.8.0, v26.113: исполнитель получает настройки модулей-поставщиков каталога модулем
        `provider_settings`; фасад Pillow при `[decode].auto_orient` ставит снимок прямо, выключил оператор — новые
        исполнители видят новое значение, снимок открывается как записан."""
        import importlib
        from tests._support.waiting import wait_until_async
        await self.catalog_ready()
        state = self.module_state
        await wait_until_async(lambda: 'images' in state.PROVIDER_SETTINGS, seconds=60)
        lib = importlib.import_module('modules.images.lib.microimg')
        self.put('side.jpg', jpeg_turned(lib, 40, 20, 6))
        self.assertIn('(20, 40)', await self.size_in_script())
        modules = self.kernel.modules
        await modules.kernel_update_module_settings_async('images', {('decode', 'auto_orient'): False})
        try:
            await wait_until_async(lambda: state.PROVIDER_SETTINGS['images']['decode']['auto_orient'] is False,
                                   seconds=30)
            self.assertIn('(40, 20)', await self.size_in_script())
        finally:
            await modules.kernel_update_module_settings_async('images', {('decode', 'auto_orient'): True})
            await wait_until_async(lambda: state.PROVIDER_SETTINGS['images']['decode']['auto_orient'] is True,
                                   seconds=30)
