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

from tests._support.frames import as_module
from tests.base import ROOT
from tests._support.fixtures import forget_foreign_packages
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
        self.kernel = self.make_tools_kernel()
        forget_foreign_packages(both_modules())
        self.kernel.modules.kernel_load_modules_non_atomic(
            both_modules(), {shell_support.MODULE: {'critical': True}, IMAGES: {'critical': True}})
        self.room_id, self.root = self.room(self.kernel)
        self.module = importlib.import_module(f'modules.{shell_support.MODULE}.main')
        self.module_state = importlib.import_module(f'modules.{shell_support.MODULE}.state')
        self.work = os.path.realpath(self.tmp_dir())
        self.lib = importlib.import_module(f'modules.{IMAGES}.lib.microimg')

    def png(self, width, height):
        frame = self.lib.make_frame(width, height, 'bgra8', bytes((10, 20, 200, 255)) * (width * height))
        return self.lib.encode_png(frame)


class CommandsTest(ImagesCommandsStandCase):
    async def test_commands_join_the_shell(self):
        names = set(self.module_state.COMMANDS)
        self.assertTrue({'convert', 'composite', 'identify', 'compare', 'montage', 'rsvg-convert'} <= names, names)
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
