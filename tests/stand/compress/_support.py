# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Опора стенда модуля сжатия (ТЗ `module_compress` §5): настоящее ядро с менеджером тулов, настоящий модуль
`modules/compress` и модуль изображений — источник настоящего дополнения `.compress` и его эффекторов. Набор — копия
папок, одна на процесс тестов (пакет `modules.<имя>` живёт в процессе один раз). Код модуля тесты берут из той же копии
(`importlib` после загрузки), не из репозитория.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import importlib
import os
import shutil
import tempfile

from tests._support.frames import as_module
from tests._support.module_packages import load_modules
from tests.base import ROOT
from tests.contract.kernel.tools_manager._support import ToolsAsyncContractCase

__all__ = ('CompressStandCase', 'MODULE', 'as_module', 'module_dir', 'code')

MODULE = 'compress'
COMPANIONS = ('images',)
_SET = []


def module_set():
    """Папка набора с копиями модулей — одна на процесс тестов."""
    if not _SET:
        import atexit
        folder = tempfile.mkdtemp(prefix='fmaos-compress-')
        atexit.register(shutil.rmtree, folder, True)
        for name in (MODULE,) + COMPANIONS:
            shutil.copytree(os.path.join(ROOT, 'modules', name), os.path.join(folder, name),
                            ignore=shutil.ignore_patterns('__pycache__', 'tests'))
        _SET.append(folder)
    return _SET[0]


def module_dir(name=MODULE):
    return os.path.join(module_set(), name)


def code(name):
    """Подмодуль `modules.compress.<name>` из копии, загруженной стендом."""
    return importlib.import_module(f'modules.{MODULE}.{name}')


class CompressStandCase(ToolsAsyncContractCase):
    #: Модули набора этого класса тестов (по умолчанию — сжатие и изображения).
    MODULES = (MODULE,) + COMPANIONS

    async def asyncSetUp(self):
        await super().asyncSetUp()
        # Шапка блока — 4096 байт, как в поставке (решение архитектора 28.10: «шапка всегда 4096»): синхронные
        # утверждения модуля изображений читают из неё сигнатуру.
        self.kernel = self.make_tools_kernel(block_header_size=4096)
        load_modules(self.kernel, module_set(), {name: {'critical': True} for name in self.MODULES})
        self.addAsyncCleanup(self.kernel.kernel_shutdown_async, 0)
        self.ctx = code('state').CTX                    # контекст модуля — его двери ядра для кода модуля в тестах

    def notices(self, code_name):
        return [notice for notice in self.kernel.notifications.ring_snapshot() if notice.code == code_name]

    def write(self, relative, text, module=MODULE):
        """Файл в копии модуля (папка создаётся); снимается после теста."""
        path = os.path.join(module_dir(module), relative)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8') as stream:
            stream.write(text)
        self.addCleanup(os.remove, path)
        return path
