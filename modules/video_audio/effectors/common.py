# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Общее у эффекторов модуля (арх §9): пределы времени, цена, шапка чанка, источник окнами над чанком.

Сеансы — сторона без ядра: класс находят по пути и процесс системы, и воркер пула. Звук читается окнами (арх §9.3):
либе отдаётся источник `size` + `read(offset, n)` над чанком — запись в память воркера целиком не поднимается."""
from kernel.multimodal import SyncAttemptRefusedError
from modules.video_audio import formats

#: Пределы времени в худшем случае на типовой машине, секунды (арх 043 «Предел времени»): шапка в памяти — доли
#: секунды; кодек часовой записи на чистом Python — минуты; кадры видео — десятки минут.
HEAD_DURATION = 4.97
CODEC_DURATION = 1199.0
PROCESS_DURATION = 1199.0
VIDEO_DURATION = 3599.0
#: Цена ребра маршрута (арх 043): звук — чистый Python.
PYTHON_COST = 100


def head_of(chunk):
    """Шапка чанка синхронно (она всегда в памяти); нет — отказ синхронной попытки."""
    head = chunk.try_read(0, min(chunk.size, formats.HEAD))
    if head is None:
        raise SyncAttemptRefusedError(f'head of {chunk.diagnostic_name} is not in memory')
    return bytes(head)


async def head_of_async(chunk):
    """Шапка чанка асинхронно — когда ядро держит в памяти меньше, чем нужно распознаванию (`block_header_size`)."""
    return bytes(await chunk.read_async(0, min(chunk.size, formats.HEAD)))


class ChunkSource:
    """Источник для либ над чанком: `size`, `read(offset, n)` — синхронной попыткой чанка (в воркере пула она удаётся
    всегда: тело читается из памяти или файла по ссылке); `close()` — ничего не держит."""

    __slots__ = ('_chunk', 'size')

    def __init__(self, chunk):
        self._chunk = chunk
        self.size = chunk.size

    def read(self, offset, n):
        n = max(0, min(n, self.size - offset))
        if n == 0:
            return b''
        data = self._chunk.try_read(offset, n)
        if data is None:
            raise SyncAttemptRefusedError(f'body of {self._chunk.diagnostic_name} is not in memory')
        return bytes(data)

    def close(self):
        return None
