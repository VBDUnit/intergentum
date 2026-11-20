# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Двери модуля видео и звука к своим библиотекам (навык content-modules §10): команды оболочки
(`.safe_shell/video_audio.py` — `ffmpeg`, `ffprobe`, `sox`, `soxi`) и фасады TyphonHeavy (`.facades/` — PyAV, OpenCV,
pydub) находятся в служебных подпапках модуля и работают над копиями либ модуля.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import importlib
import json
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

    async def test_ffprobe_reads_gif_timing_and_frame_count(self):
        from modules.video_audio.lib import microimg

        frames = [microimg.make_frame(3, 2, 'bgr8', bytes([index * 127]) * 18, duration_ms=delay)
                  for index, delay in enumerate((100, 200))]
        for count, duration, average, nominal in ((1, '0.100000', '10/1', '10/1'),
                                                   (2, '0.300000', '20/3', '0/0')):
            filename = f'{self.work}/{count}.gif'
            with open(filename, 'wb') as stream:
                stream.write(microimg.encode_gif(microimg.build_animation(frames[:count])))
            output = self.text_of(await self.call(
                f'ffprobe -v error -show_format -show_streams -of json -count_frames "{filename}"',
                'ffprobe', paths=f'{self.work} r'))
            self.assertIn('[exit code: 0]', output)
            result, _ = json.JSONDecoder().raw_decode(output[output.index('{'):])
            self.assertEqual(result['format']['format_name'], 'gif')
            self.assertEqual(result['format']['duration'], duration)
            (video,) = result['streams']
            self.assertEqual((video['codec_name'], video['width'], video['height']), ('gif', 3, 2))
            self.assertEqual((video['nb_frames'], video['nb_read_frames']), (str(count), str(count)))
            self.assertEqual((video['avg_frame_rate'], video['r_frame_rate']), (average, nominal))

    async def test_ffprobe_refuses_malformed_and_oversize_gifs(self):
        with open(os.path.join(self.work, 'broken.gif'), 'wb') as stream:
            stream.write(b'GIF89a')
        with open(os.path.join(self.work, 'oversize.gif'), 'wb') as stream:
            stream.write(b'GIF89a')
            stream.truncate(64 * 1024 * 1024 + 1)
        for name, explanation in (('broken.gif', 'Invalid data found'), ('oversize.gif', 'File too large')):
            result = self.text_of(await self.call(f'ffprobe -v error "{self.work}/{name}"', 'ffprobe',
                                                  paths=f'{self.work} r'))
            self.assertIn(explanation, result)
            self.assertIn('[exit code: 1]', result)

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

    async def test_cv2_mask_arithmetic_preserves_shape_and_rounds_the_sum(self):
        await self.catalog_ready()
        from modules.video_audio.lib import microimg

        frame = microimg.make_frame(4, 4, 'gray8', bytes([1, 3, 127, 255]) * 4)
        with open(os.path.join(self.work, 'mask.png'), 'wb') as stream:
            stream.write(microimg.encode_png(frame))
        script = (
            'import cv2\n'
            f'gray = cv2.imread("{self.work}/mask.png", cv2.IMREAD_GRAYSCALE)\n'
            f'colour = cv2.imread("{self.work}/mask.png", cv2.IMREAD_COLOR)\n'
            'mix = cv2.addWeighted(gray, 0.5, gray, 0.5, 0)\n'
            'chain = cv2.addWeighted(mix, 0.5, mix, 0.5, 0)\n'
            'mult = cv2.multiply(chain, chain, scale=1/255)\n'
            'combined = cv2.add(mult, mix)\n'
            'bgr = cv2.addWeighted(colour, 0.5, colour, 0.5, 0)\n'
            'bgr_mult = cv2.multiply(bgr, bgr, scale=1/255)\n'
            'shifted = cv2.addWeighted(gray, 2, gray, 0.5, -1)\n'
            'print(mix.shape, chain.shape, mult.shape, bgr_mult.shape)\n'
            'print(chain[0, 0], chain[0, 1], combined[0, 3], shifted[0, 0], shifted[0, 3])\n'
            'print(bgr[0, 1])'
        )
        _, answer = await self.call(script=script, packages='OpenCV', paths=f'{self.work} r')
        output = self.text_of(answer)
        self.assertIn('(4, 4) (4, 4) (4, 4) (4, 4, 3)', output)
        self.assertIn('1 3 255 2 255', output)
        self.assertIn('[3, 3, 3]', output)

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
