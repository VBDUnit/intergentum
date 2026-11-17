# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Имена и виды детей папки без размеров: подробности нужны только выбранным для показа.

Обёртка — общий маршрутизатор листинга: лента обслуживается там, том — существующим телом FAT32
(его метаданные уже в памяти), реальная папка — scandir без stat каждого файла.
"""
import os

from kernel.acts.results import DirEntry
from modules.files import vdisk_address
from modules.files.acts import vdisk
from sync.base import deadline_sanity
from sync.os_world import os_world
from sync.threads import run_blocking

NAME = 'fs.dir.names'
ASYNC_NAME = 'fs.dir.names_async'
STEP_DEADLINE = 120.0


def names(parents, path, *, quarantine):
    return _names(path, quarantine)


def _names(path, quarantine):
    if vdisk_address.decode(path) is not None:
        return vdisk.volume_fs(path, (path,), quarantine, None)
    with os.scandir(path) as entries:
        return [DirEntry(entry.name, entry.is_dir(), entry.is_file(), None) for entry in entries]


async def names_async(parents, path, *, quarantine):
    return await run_blocking(_names, path, quarantine,
                              sanity=deadline_sanity(STEP_DEADLINE, os_world().monotonic))
