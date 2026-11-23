# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд команд оболочки модуля изображений (`.safe_shell/images.py`): настоящие модули `safe_shell` и `images` в одном
наборе; оболочка находит файл команд в служебной подпапке модуля изображений, команда исполняется в воркере оболочки
над библиотекой модуля.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import importlib
import os
import shutil
import tempfile
import unittest

from kernel.launch_config import LaunchConfiguration
from tests._support.settings import write_settings_async
from tests._support.frames import as_module
from tests.base import ROOT
from tests._support.module_packages import load_modules
from tests._support.waiting import wait_until_async
from tests.stand.safe_shell import _support as shell_support
from tests.stand.safe_shell._support import ShellStandCase

IMAGES = 'images'
_SET = []


def both_modules():
    """Папка набора с копиями обоих модулей — одна на процесс тестов."""
    if not _SET:
        import atexit
        folder = tempfile.mkdtemp(prefix='fmaos-images-shell-')
        atexit.register(shutil.rmtree, folder, True)
        for name in (shell_support.MODULE, IMAGES):
            shutil.copytree(os.path.join(ROOT, 'modules', name), os.path.join(folder, name),
                            ignore=shutil.ignore_patterns('__pycache__', 'tests'))
        _SET.append(folder)
    return _SET[0]


class ImagesCommandsStandCase(ShellStandCase):
    async def asyncSetUp(self):
        await super(ShellStandCase, self).asyncSetUp()
        self.kernel = self.make_tools_kernel(launch=LaunchConfiguration(settings_dir=self.tmp_dir('settings-')))
        load_modules(self.kernel, both_modules(),
                     {shell_support.MODULE: {'critical': True}, IMAGES: {'critical': True}})
        self.room_id, self.root = self.room(self.kernel)
        self.module = importlib.import_module(f'modules.{shell_support.MODULE}.main')
        self.module_state = importlib.import_module(f'modules.{shell_support.MODULE}.state')
        self.work = os.path.realpath(self.tmp_dir())
        self.lib = importlib.import_module(f'modules.{IMAGES}.lib.microimg')

    def jpeg_turned(self, width, height, orientation):
        """jpeg с пометкой EXIF «повернуть» (тег 0x0112) — сегмент APP1 руками сразу за SOI."""
        import struct
        frame = self.lib.make_frame(width, height, 'bgra8', bytes((10, 20, 200, 255)) * (width * height))
        data = self.lib.encode_jpeg(frame, quality=95)
        tiff = b'MM\x00*' + struct.pack('>I', 8) + struct.pack('>H', 1) + struct.pack('>HHIHH', 0x0112, 3, 1,
                                                                                       orientation, 0) + b'\0\0\0\0'
        app1 = b'Exif\x00\x00' + tiff
        return data[:2] + b'\xff\xe1' + struct.pack('>H', len(app1) + 2) + app1 + data[2:]

    def png(self, width, height):
        frame = self.lib.make_frame(width, height, 'bgra8', bytes((10, 20, 200, 255)) * (width * height))
        return self.lib.encode_png(frame)


class CommandsTest(ImagesCommandsStandCase):
    async def test_commands_join_the_shell(self):
        names = set(self.module_state.COMMANDS)
        self.assertTrue({'convert', 'composite', 'identify', 'compare', 'montage', 'rsvg-convert', 'apngasm', 'apngdis',
                         'jp2a', 'image-scopes'} <= names, names)
        self.assertNotIn('mogrify', names)
        self.assertEqual(self.notifications(self.kernel, 'safe_shell.command_load_failed'), ())
        self.assertEqual(self.notifications(self.kernel, 'safe_shell.command_conflict'), ())

    async def test_convert_resizes_and_identify_reads(self):
        self.put('in.png', self.png(40, 20))
        work = self.work
        text = self.text_of(await self.call(f'convert {work}/in.png -resize 50% {work}/out.png && identify {work}/out.png',
                                            'convert, identify', paths=f'{work} rw'))
        self.assertIn('[exit code: 0]', text)
        self.assertIn('out.png PNG 20x10', text, text)
        self.assertEqual(self.read('out.png')[:8], b'\x89PNG\r\n\x1a\n')

    async def test_mogrify_is_not_offered(self):
        """`mogrify` правит файл на месте, а файлы здесь часто вложения ленты — команды нет (канон; решение владельца
        27.10): модель получит отказ на незнакомое имя и перепишет через `convert`."""
        self.assertNotIn('mogrify', set(self.module_state.COMMANDS))
        self.put('in.png', self.png(40, 20))
        text = self.text_of(await self.call(f'mogrify -resize 50% {self.work}/in.png', 'mogrify, convert',
                                            paths=f'{self.work} rw'))
        self.assertNotIn('[exit code: 0]', text, text)

    async def size_after_convert(self):
        work = self.work
        text = self.text_of(await self.call(f'convert {work}/side.jpg {work}/out.png && identify {work}/out.png',
                                            'convert, identify', paths=f'{work} rw'))
        self.assertIn('[exit code: 0]', text, text)
        return text.split('out.png PNG ')[1].split()[0]

    async def test_auto_orient_setting_of_images_reaches_the_shell_worker(self):
        """Решение владельца 27.10 (v26.112–113): команды при декодировании ставят снимок прямо по EXIF, пока
        `[decode].auto_orient` модуля изображений включён; выключил оператор — safe_shell отдаёт новые настройки
        поставщика новому поколению воркеров (`Host.renew`), и снимок остаётся как записан."""
        self.put('side.jpg', self.jpeg_turned(40, 20, 6))
        self.assertEqual(await self.size_after_convert(), '20x40')
        state = self.module_state
        before = state.HOST.generation
        await write_settings_async(self.kernel, IMAGES, {('decode', 'auto_orient'): False})
        try:
            await wait_until_async(lambda: state.HOST.generation > before, seconds=30)
            self.assertIs(state.PROVIDER_SETTINGS[IMAGES]['decode']['auto_orient'], False)
            self.assertEqual(await self.size_after_convert(), '40x20')
        finally:
            await write_settings_async(self.kernel, IMAGES, {('decode', 'auto_orient'): None})
            await wait_until_async(lambda: state.PROVIDER_SETTINGS[IMAGES]['decode']['auto_orient'] is True,
                                   seconds=30)

    async def test_worker_gets_the_module_lib_and_versions_must_agree(self):
        """Воркер оболочки кладёт в путь импорта `lib/` модуля, давшего команды (решение владельца 27.10); модуль с
        одноимённой библиотекой другой версии свои команды в состав не вносит — подмены тихо не бывает."""
        lib_dir = os.path.join(both_modules(), IMAGES, 'lib')
        self.assertIn(lib_dir, self.module_state.COMMAND_LIBS)
        other = os.path.join(self.work, 'other')
        os.makedirs(os.path.join(other, 'lib', 'microimg'))
        os.makedirs(os.path.join(other, '.safe_shell'))
        with open(os.path.join(other, 'lib', 'microimg', 'LIB.toml'), 'w') as stream:
            stream.write('name = "microimg"\nversion = "0.0.1"\n')
        shutil.copy(os.path.join(both_modules(), IMAGES, '.safe_shell', 'images.py'),
                    os.path.join(other, '.safe_shell', 'images.py'))
        catalog = importlib.import_module(f'modules.{shell_support.MODULE}.catalog')
        external = (('images', os.path.join(both_modules(), IMAGES, '.safe_shell', 'images.py')),
                    ('other', os.path.join(other, '.safe_shell', 'images.py')))
        with as_module(shell_support.MODULE):
            paths, _, libs = catalog.compose(external)
        self.assertEqual(libs, (lib_dir,))
        self.assertTrue(any('differs' in str(n.payload) for n in
                            self.notifications(self.kernel, 'safe_shell.command_load_failed')))


if __name__ == '__main__':
    unittest.main()
