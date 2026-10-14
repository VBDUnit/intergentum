# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сторона без ядра берёт листья: транспорт, задачи, структурный слой, слой примитивов."""
import os

from kernel.serialization.structural import DetachedUnpackContext
from kernel.transport.channel import DescriptorChannel
from kernel.workers.errors import RemoteObjectError
from kernel.workers.tasks import WorkerTask
from sync.threads import spawn_thread


def pid():
    return os.getpid(), DetachedUnpackContext, DescriptorChannel, RemoteObjectError, WorkerTask, spawn_thread
