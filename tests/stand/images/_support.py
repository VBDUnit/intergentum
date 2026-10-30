# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Опора стенда модуля изображений: настоящее ядро с менеджерами тулов и мультимодальности (пул воркеров — настоящий:
кодеки исполняются в процессах-воркерах) и настоящий модуль `modules/images`, загруженный явной дверью из набора
одного модуля (копия папки — одна на процесс тестов). Ленту тула стенд читает синхронным подписчиком «перед удалением
активности». Картинки стенд готовит библиотекой модуля (она — данные теста, не путь кода модуля).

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

__all__ = ('ImagesStandCase', 'MODULE')

MODULE = 'images'
BEFORE_DELETE = 'before_kernel_delete_activity_atomic'
SOURCE_DIR = os.path.join(ROOT, 'modules', MODULE)
_SET = []


def module_set():
    """Папка набора с копией модуля — одна на процесс тестов."""
    if not _SET:
        import atexit
        folder = tempfile.mkdtemp(prefix='fmaos-images-')
        atexit.register(shutil.rmtree, folder, True)
        shutil.copytree(SOURCE_DIR, os.path.join(folder, MODULE), ignore=shutil.ignore_patterns('__pycache__', 'tests'))
        _SET.append(folder)
    return _SET[0]


class ImagesStandCase(ToolsAsyncContractCase):
    OVERRIDES = {}

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.kernel = self.make_tools_kernel(**self.OVERRIDES)
        self.addAsyncCleanup(self._shutdown_pool)
        load_modules(self.kernel, module_set(), {MODULE: {'critical': True}})
        self.room_id, self.root = self.room(self.kernel)
        self.lib = importlib.import_module(f'modules.{MODULE}.lib.microimg')
        self.raw = importlib.import_module(f'modules.{MODULE}.raw')
        self.raw_hints = importlib.import_module(f'modules.{MODULE}.formats').RAW_HINTS

    async def _shutdown_pool(self):
        await within(self.kernel.multimodal.shutdown_pool_async(emergency=True))

    # --- картинки ---

    def frame(self, width=8, height=6, color=(200, 20, 10, 255)):
        r, g, b, a = color
        return self.lib.make_frame(width, height, 'bgra8', bytes((b, g, r, a)) * (width * height))

    def chunk(self, data, hint=None, extension='bin'):
        return self.kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(data, type_hint=hint,
                                                                                   extension=extension)

    def png(self, width=8, height=6, color=(200, 20, 10, 255)):
        return self.chunk(self.lib.encode_png(self.frame(width, height, color)), 'image/png', 'png')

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

    async def image_of(self, chunk):
        """Закодированный чанк результата → кадры (декодом библиотекой стенда)."""
        return self.lib.decode(bytes(await chunk.read_all_async()))
