# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сквозной смоук «агент получает раскадровку видео, режет звук и собирает архивы» (решение владельца 11.11): пример
`modules/diag_smoke/examples/media_and_archives` на настоящей копии системы. Сценарная модель грузит навыки и пишет
скрипты run_python (PyAV, OpenCV, Pydub, архивы), зовёт тул video_storyboard и строки run_shell_command (ffmpeg,
ffprobe, sox, soxi, unzip, tar). Входы — ролик и звук из golden-набора модуля video_audio, в `workdir/` сценария.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import os
import shutil
import zipfile

from tests.base import ROOT
from tests.stand.diag_smoke._support import SmokeStandCase

EXAMPLE = os.path.join(ROOT, 'modules', 'diag_smoke', 'examples', 'media_and_archives')
GOLDEN = os.path.join(ROOT, 'tests', 'stand', 'video_audio', 'golden')
INPUTS = (('video.mp4', 'clip.mp4'), ('voice.flac', 'voice.flac'))
PNG = b'\x89PNG\r\n\x1a\n'
#: Куда скопировать папку прогона (трасса, разговор, рабочая папка) для разбора глазами: стенд свою стирает.
KEEP_VARIABLE = 'FMAOS_SMOKE_KEEP'


class MediaAndArchivesTest(SmokeStandCase):
    async def test_the_agent_makes_storyboards_cuts_sound_and_packs_archives(self):
        with open(os.path.join(EXAMPLE, 'scenario.toml'), encoding='utf-8') as stream:
            toml = stream.read()
        with open(os.path.join(EXAMPLE, 'script.ty'), encoding='utf-8') as stream:
            script = stream.read()
        folder = self.scenario('media_and_archives', toml, script)
        os.makedirs(os.path.join(folder, 'workdir'))
        for source, target in INPUTS:
            shutil.copyfile(os.path.join(GOLDEN, source), os.path.join(folder, 'workdir', target))
        answer = await self.run_scenario(folder)
        [run] = self.run_folders('media_and_archives')
        keep = os.environ.get(KEEP_VARIABLE)
        if keep:
            shutil.copytree(run, os.path.join(keep, os.path.basename(run)))
        where = f'{answer}\n--- conversation: {os.path.join(run, "conversation.md")}'
        # Сверку ведёт сама сценарная «модель»: метки шагов скриптов, ошибки скриптов и удачные команды (их три).
        self.assertIn('SMOKE DONE: missing= errors=0 exits=3', answer, where)
        work = os.path.join(run, 'workdir')
        for name in ('frames/f0.png', 'sheet.png', 'storyboard.png', 'frame1.png'):
            with open(os.path.join(work, name), 'rb') as stream:
                self.assertEqual(stream.read(8), PNG, name)
        for name in ('cut.wav', 'short.wav', 'unpacked/cut.wav'):
            with open(os.path.join(work, name), 'rb') as stream:
                self.assertEqual(stream.read(4), b'RIFF', name)
        with open(os.path.join(work, 'cut.mp3'), 'rb') as stream:
            head = stream.read(3)
        self.assertTrue(head == b'ID3' or head[:2] in (b'\xff\xfb', b'\xff\xf3', b'\xff\xf2'), head)
        with zipfile.ZipFile(os.path.join(work, 'media.zip')) as archive:
            self.assertIn('frames/f0.png', archive.namelist())
        with open(os.path.join(work, 'media.tar.gz'), 'rb') as stream:
            self.assertEqual(stream.read(2), b'\x1f\x8b')
        self.assertIn('passed', answer)
