# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Опора стенда модуля gui: настоящее ядро с менеджером тулов и снимками, настоящий модуль `modules/gui` и подставной
модуль `net` (`tests/_dummies/gui_stand/net`) в одном наборе — копия папок одна на процесс тестов (пакет
`modules.gui` живёт в процессе один раз, правило менеджера модулей).

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import os
import shutil
import tempfile

from tests.base import ROOT
from tests.contract.kernel.snapshots._support import SnapshotsAsyncContractCase

__all__ = ('GuiStandCase', 'MODULE', 'NET')

MODULE = 'gui'
NET = 'net'
SOURCE_DIR = os.path.join(ROOT, 'modules', MODULE)
NET_DIR = os.path.join(ROOT, 'tests', '_dummies', 'gui_stand', NET)
_SET = []


def module_set():
    """Папка набора: копия модуля gui и подставной `net` — одна на процесс тестов."""
    if not _SET:
        import atexit
        folder = tempfile.mkdtemp(prefix='gui-stand-')
        atexit.register(shutil.rmtree, folder, True)
        ignore = shutil.ignore_patterns('__pycache__', 'tests')
        shutil.copytree(SOURCE_DIR, os.path.join(folder, MODULE), ignore=ignore)
        shutil.copytree(NET_DIR, os.path.join(folder, NET), ignore=ignore)
        _SET.append(folder)
    return _SET[0]


class GuiStandCase(SnapshotsAsyncContractCase):
    #: Табель: оба критические, как в поставке (арх gui §3, арх net §3).
    TABLE = {MODULE: {'critical': True}, NET: {'critical': True}}

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.kernel = self.make_snapshot_kernel()
        self.report = self.kernel.modules.kernel_load_modules_non_atomic(module_set(), self.TABLE)
