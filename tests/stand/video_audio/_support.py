# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Опора стенда модуля видео и звука: настоящее ядро с менеджерами тулов и мультимодальности (пул воркеров —
настоящий) и настоящий модуль `modules/video_audio`, загруженный явной дверью из набора одного модуля (копия папки —
одна на процесс тестов). Звук стенд готовит библиотекой модуля (она — данные теста, не путь кода модуля); видео —
готовые ролики-таблицы `golden/` (снято ffmpeg, кодировщика видео у нас нет).

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import importlib
import os
import shutil
import tempfile

from tests.base import ROOT
from tests._support.module_packages import load_modules
from tests._support.waiting import within
from tests.contract.kernel.tools_manager._support import ToolsAsyncContractCase

__all__ = ('VideoAudioStandCase', 'MODULE', 'GOLDEN')

MODULE = 'video_audio'
BEFORE_DELETE = 'before_kernel_delete_activity_atomic'
MODULES_DIR = os.path.join(ROOT, 'modules')
GOLDEN = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'golden')
_SETS = {}


def module_set(names=(MODULE,)):
    """Папка с копиями набора модулей — одна на набор в процессе тестов."""
    if names not in _SETS:
        import atexit
        folder = tempfile.mkdtemp(prefix='fmaos-video-audio-')
        atexit.register(shutil.rmtree, folder, True)
        for name in names:
            shutil.copytree(os.path.join(MODULES_DIR, name), os.path.join(folder, name),
                            ignore=shutil.ignore_patterns('__pycache__', 'tests'))
        _SETS[names] = folder
    return _SETS[names]


class VideoAudioStandCase(ToolsAsyncContractCase):
    OVERRIDES = {}
    MODULES = (MODULE,)

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.kernel = self.make_tools_kernel(**self.OVERRIDES)
        self.addAsyncCleanup(self._shutdown_pool)
        load_modules(self.kernel, module_set(self.MODULES), {name: {'critical': True} for name in self.MODULES})
        self.room_id, self.root = self.room(self.kernel)
        self.audio = importlib.import_module(f'modules.{MODULE}.lib.microaudio')
        self.pcm = importlib.import_module(f'modules.{MODULE}.pcm')
        self.state = importlib.import_module(f'modules.{MODULE}.state')

    async def _shutdown_pool(self):
        await within(self.kernel.multimodal.shutdown_pool_async(emergency=True))

    # --- данные ---

    def chunk(self, data, hint=None, extension='bin'):
        return self.kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(data, type_hint=hint,
                                                                                   extension=extension)

    def golden(self, name, hint=None):
        with open(os.path.join(GOLDEN, name), 'rb') as f:
            data = f.read()
        return self.chunk(data, hint, name.rsplit('.', 1)[-1])

    async def mkv_with_unknown_measurements(self):
        source = self.golden('video.mkv', 'video/x-matroska')
        data = bytearray(await source.read_all_async())
        # VP8-дорожка без декодера: SPS исходного H.264 иначе восполнит размер и FPS из заголовка кодека.
        codec = b'V_MPEG4/ISO/AVC'
        data = data.replace(codec, b'V_VP8'.ljust(len(codec), b'\x00'), 1)
        # Duration, DefaultDuration, PixelWidth: нули. Высота и индекс кадров остаются.
        for tag, size in ((b'\x44\x89\x88', 8), (b'\x23\xe3\x83\x84', 4), (b'\xb0\x82', 2)):
            start = data.index(tag) + len(tag)
            data[start:start + size] = bytes(size)
        return self.chunk(bytes(data), 'video/x-matroska', 'mkv')

    def sound(self, seconds=1.0, rate=8000, channels=1, freq=440.0, amplitude=0.5, sample_format='s16'):
        count = int(seconds * rate)
        tracks = [self.audio.synth('sine', freq * (index + 1), count, rate, sample_format, amplitude)
                  for index in range(channels)]
        if channels == 2:
            tracks[0].channel_role, tracks[1].channel_role = 'left', 'right'
        return self.audio.Sound(tracks)

    def wav(self, hint='audio/wav', **kwargs):
        return self.chunk(self.audio.encode(self.sound(**kwargs), 'wav'), hint, 'wav')

    def mp3(self, hint='audio/mpeg', **kwargs):
        kwargs.setdefault('rate', 44100)
        return self.chunk(self.audio.encode(self.sound(**kwargs), 'mp3'), hint, 'mp3')

    def effector(self, name):
        return self.kernel.multimodal.kernel_get_effector_atomic(name)

    # --- тулы ---

    async def call(self, name, **arguments):
        """Вызвать тул модуля → лента его активности целиком перед удалением."""
        feeds, launched = {}, []

        def grab(payload):
            if launched and payload.activity_id == launched[0]:
                feeds['feed'] = self.kernel.activities.kernel_get_feed_snapshot_non_atomic(payload.activity_id).messages

        self.subscribe(self.kernel, BEFORE_DELETE, grab, module=f'grab-{name}')
        launched.append(self.launch(self.kernel, self.root, name, tuple(arguments.items())))
        await self.wait_gone(self.kernel, launched[0])
        return feeds['feed']

    async def answer(self, name, **arguments):
        """Чанки финального сообщения тула."""
        return (await self.call(name, **arguments))[-1].chunks
