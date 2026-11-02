# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Двери модуля видео и звука к своим библиотекам (навык content-modules §10): команды оболочки
(`.safe_shell/video_audio.py` — `ffmpeg`, `ffprobe`, `sox`, `soxi`) и фасады TyphonHeavy (`.facades/` — PyAV, OpenCV,
pydub) находятся в служебных подпапках модуля и работают над копиями либ модуля.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import importlib
import os
import shutil
import tempfile

from tests._support.module_packages import load_modules
from tests.base import ROOT
from tests.stand.safe_shell import _support as shell_support
from tests.stand.safe_shell._support import ShellStandCase
from tests.stand.typhon_heavy import _support as heavy_support
from tests.stand.typhon_heavy._support import HeavyStandCase
from tests.stand.video_audio._support import GOLDEN

VIDEO_AUDIO = 'video_audio'
_SETS = {}


def module_set(owner):
    """Папка набора с копиями модуля-двери (`safe_shell` или `typhon_heavy`) и модуля видео и звука."""
    if owner not in _SETS:
        import atexit
        folder = tempfile.mkdtemp(prefix=f'fmaos-video-audio-{owner}-')
        atexit.register(shutil.rmtree, folder, True)
        for name in (owner, VIDEO_AUDIO):
            shutil.copytree(os.path.join(ROOT, 'modules', name), os.path.join(folder, name),
                            ignore=shutil.ignore_patterns('__pycache__', 'tests'))
        _SETS[owner] = folder
    return _SETS[owner]


def golden(work, name):
    shutil.copyfile(os.path.join(GOLDEN, name), os.path.join(work, name))


class ShellDoorTest(ShellStandCase):
    async def asyncSetUp(self):
        await super(ShellStandCase, self).asyncSetUp()
        self.kernel = self.make_tools_kernel()
        load_modules(self.kernel, module_set(shell_support.MODULE),
                     {shell_support.MODULE: {'critical': True}, VIDEO_AUDIO: {'critical': True}})
        self.room_id, self.root = self.room(self.kernel)
        self.module = importlib.import_module(f'modules.{shell_support.MODULE}.main')
        self.module_state = importlib.import_module(f'modules.{shell_support.MODULE}.state')
        self.work = os.path.realpath(self.tmp_dir())

    async def test_ffprobe_and_soxi_read(self):
        names = set(self.module_state.COMMANDS)
        self.assertTrue({'ffmpeg', 'ffprobe', 'sox', 'soxi'} <= names, names)
        self.assertEqual(self.notifications(self.kernel, 'safe_shell.command_load_failed'), ())
        golden(self.work, 'video.mkv')
        golden(self.work, 'voice.flac')
        text = self.text_of(await self.call(f'ffprobe {self.work}/video.mkv; soxi {self.work}/voice.flac',
                                            'ffprobe, soxi', paths=f'{self.work} r'))
        self.assertIn('h264', text, text)
        self.assertIn('Sample Rate', text, text)

    async def test_ffmpeg_takes_a_frame(self):
        golden(self.work, 'video.mp4')
        text = self.text_of(await self.call(f'ffmpeg -ss 1 -i {self.work}/video.mp4 -frames:v 1 {self.work}/f.png',
                                            'ffmpeg', paths=f'{self.work} rw'))
        self.assertIn('[exit code: 0]', text, text)
        with open(os.path.join(self.work, 'f.png'), 'rb') as stream:
            self.assertEqual(stream.read(8), b'\x89PNG\r\n\x1a\n')


class FacadeDoorTest(HeavyStandCase):
    async def asyncSetUp(self):
        await super(HeavyStandCase, self).asyncSetUp()
        self.kernel = self.make_tools_kernel()
        load_modules(self.kernel, module_set(heavy_support.MODULE),
                     {heavy_support.MODULE: {'critical': True}, VIDEO_AUDIO: {'critical': False}})
        self.room_id, self.root = self.room(self.kernel)
        self.module_state = importlib.import_module(f'modules.{heavy_support.MODULE}.state')
        self.work = os.path.realpath(self.tmp_dir())

    async def test_facades_read_video_and_audio(self):
        await self.catalog_ready()
        golden(self.work, 'video.mkv')
        golden(self.work, 'voice.flac')
        script = (f'cap = cv2.VideoCapture("{self.work}/video.mkv")\nok, frame = cap.read()\n'
                  f'w = cap.get(cv2.CAP_PROP_FRAME_WIDTH)\ncap.release()\n[ok, w]')
        _, answer = await self.call(script=script, packages='OpenCV', paths=f'{self.work} r')
        self.assertIn('True, 320', self.text_of(answer))
        script = f'seg = AudioSegment.from_file("{self.work}/voice.flac")\nseg.frame_rate'
        _, answer = await self.call(script=script, packages='Pydub', paths=f'{self.work} r')
        self.assertIn('44100', self.text_of(answer))
        container = (f'c = av.open("{self.work}/video.mkv")\nf = c.decode_next(video=0)\nc.close()\n'
                     f'[f.width, f.height]')
        _, answer = await self.call(script=container, packages='PyAV', paths=f'{self.work} r')
        self.assertIn('320, 240', self.text_of(answer))
