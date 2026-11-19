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

    async def test_unknown_audio_filter_refuses_before_opening_input(self):
        text = self.text_of(await self.call(f'ffmpeg -i {self.work}/missing.mp3 -af astats -f null -',
                                            'ffmpeg', paths=f'{self.work} r'))
        self.assertIn("No such filter: 'astats'", text)
        self.assertNotIn('No such file', text)
        known = self.text_of(await self.call('ffmpeg -filters', 'ffmpeg'))
        self.assertIn('showspectrumtext', known)
        self.assertNotIn('astats', known)


class FacadeDoorTest(HeavyStandCase):
    async def asyncSetUp(self):
        await super(HeavyStandCase, self).asyncSetUp()
        self.kernel = self.make_tools_kernel()
        load_modules(self.kernel, module_set(heavy_support.MODULE),
                     {heavy_support.MODULE: {'critical': True}, VIDEO_AUDIO: {'critical': False}})
        self.room_id, self.root = self.room(self.kernel)
        self.module_state = importlib.import_module(f'modules.{heavy_support.MODULE}.state')
        self.work = os.path.realpath(self.tmp_dir())

    async def test_av_points_standalone_audio_to_pydub(self):
        await self.catalog_ready()
        golden(self.work, 'lecture.mp3')
        _, answer = await self.call(script=f'import av\nav.open("{self.work}/lecture.mp3")',
                                    packages='PyAV', paths=f'{self.work} r')
        text = self.text_of(answer)
        self.assertIn('pydub.AudioSegment.from_file', text)
        self.assertNotIn('video data is damaged', text)

    async def test_facades_read_video_and_audio(self):
        """Скрипты так, как их пишет модель (фасады под TyphonHeavy 0.11): `import`, `with`, цикл по кадрам,
        срезы и склейка звука; раскадровка — кадры в файлы и лист кадров."""
        await self.catalog_ready()
        golden(self.work, 'video.mkv')
        golden(self.work, 'voice.flac')
        script = ('import av\n'
                  f'with av.open("{self.work}/video.mkv") as container:\n'
                  '    n = 0\n'
                  '    saved = []\n'
                  '    for frame in container.decode(video=0):\n'
                  '        if n % 10 == 0:\n'
                  f'            name = "{self.work}/av_" + str(n) + ".png"\n'
                  '            frame.to_png(name)\n'
                  '            saved.append([name, frame.width, frame.height])\n'
                  '        n += 1\n'
                  '        if len(saved) == 3:\n'
                  '            break\n'
                  'saved[0][1:] + [len(saved)]')
        _, answer = await self.call(script=script, packages='PyAV', paths=f'{self.work} rw')
        self.assertIn('320, 240, 3', self.text_of(answer))
        for name in ('av_0.png', 'av_10.png', 'av_20.png'):
            self.assert_png(name)
        script = ('import cv2\n'
                  f'cap = cv2.VideoCapture("{self.work}/video.mkv")\n'
                  'total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))\n'
                  'shots = []\n'
                  'for i in range(4):\n'
                  '    cap.set(cv2.CAP_PROP_POS_FRAMES, i * total // 4)\n'
                  '    ok, frame = cap.read()\n'
                  '    if ok:\n'
                  '        shots.append(cv2.resize(frame, (160, 120)))\n'
                  'cap.release()\n'
                  f'cv2.imwrite("{self.work}/sheet.png", cv2.hconcat(shots))\n'
                  '[total > 0, len(shots)]')
        _, answer = await self.call(script=script, packages='OpenCV', paths=f'{self.work} rw')
        self.assertIn('True, 4', self.text_of(answer))
        self.assert_png('sheet.png')
        script = ('from pydub import AudioSegment\n'
                  f'seg = AudioSegment.from_file("{self.work}/voice.flac")\n'
                  'part = (seg[:500] + seg[1000:1500]).fade_in(50)\n'
                  f'part.export("{self.work}/cut.wav", format="wav")\n'
                  '[seg.frame_rate, len(part)]')
        _, answer = await self.call(script=script, packages='Pydub', paths=f'{self.work} rw')
        self.assertIn('44100, 1000', self.text_of(answer))
        with open(os.path.join(self.work, 'cut.wav'), 'rb') as stream:
            self.assertEqual(stream.read(4), b'RIFF')

    def assert_png(self, name):
        with open(os.path.join(self.work, name), 'rb') as stream:
            self.assertEqual(stream.read(8), b'\x89PNG\r\n\x1a\n', name)
