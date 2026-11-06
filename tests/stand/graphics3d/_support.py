# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Опора стенда модуля трёхмерной графики: настоящее ядро с менеджерами тулов и мультимодальности (пул воркеров —
настоящий: кодеки исполняются в процессах-воркерах) и настоящий модуль `modules/graphics3d`, загруженный явной дверью
из набора одного модуля (копия папки — одна на процесс тестов). Сцены стенд готовит библиотекой модуля (она — данные
теста, не путь кода модуля).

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

__all__ = ('Graphics3dStandCase', 'MODULE')

MODULE = 'graphics3d'
SOURCE_DIR = os.path.join(ROOT, 'modules', MODULE)
_SET = []


def module_set():
    """Папка набора с копией модуля — одна на процесс тестов."""
    if not _SET:
        import atexit
        folder = tempfile.mkdtemp(prefix='fmaos-graphics3d-')
        atexit.register(shutil.rmtree, folder, True)
        shutil.copytree(SOURCE_DIR, os.path.join(folder, MODULE), ignore=shutil.ignore_patterns('__pycache__', 'tests'))
        _SET.append(folder)
    return _SET[0]


class Graphics3dStandCase(ToolsAsyncContractCase):
    OVERRIDES = {}

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.kernel = self.make_tools_kernel(**self.OVERRIDES)
        self.addAsyncCleanup(self._shutdown_pool)
        load_modules(self.kernel, module_set(), {MODULE: {'critical': True}})
        self.room_id, self.root = self.room(self.kernel)
        self.m3d = importlib.import_module(f'modules.{MODULE}.lib.micro3d')

    async def _shutdown_pool(self):
        await within(self.kernel.multimodal.shutdown_pool_async(emergency=True))

    def chunk(self, data, hint=None, extension='bin'):
        return self.kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(data, type_hint=hint,
                                                                                   extension=extension)

    def effector(self, name):
        return self.kernel.multimodal.kernel_get_effector_atomic(name)

    def scene(self):
        """Сцена стенда: коробка и цилиндр."""
        scene = self.m3d.Scene()
        scene.add_box(name='plate', width=2, height=0.2, depth=1)
        scene.add_cylinder(name='leg', radius=0.1, height=1, translation=(0.8, -0.6, 0.3))
        return scene

    def encoded(self, fmt, scene=None):
        """Байты сцены стенда в формате `fmt` (имя кодека либы) — главный файл."""
        written = self.m3d.FORMATS[fmt].encode(scene or self.scene())
        return bytes(written) if isinstance(written, (bytes, bytearray)) else bytes(written.files[written.main])

    async def decoded(self, chunk):
        """Чанк `.m3d` → сцена либы стенда."""
        return self.m3d.decode_m3d(bytes(await chunk.read_all_async())).scene
