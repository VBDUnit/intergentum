# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# external-environment
"""Дверь хоста по умолчанию: контракт HostMethods на stdlib, для работы либы самой по себе
(тесты, обычный Python, песочница скриптов). Грузится лениво, при первом обращении к двери.

Единственное место либы, где она сама касается внешнего мира: запуск процесса воркера и открытие
файла по пути."""
import asyncio
import os
import subprocess
import sys
import threading

_CLOSE_WAIT_S = 5.0          # сколько ждать выхода воркера после закрытия его stdin


def _import_root():
    """Папка, из которой импортируется верхний пакет, где лежит либа: для пакета
    'modules.audio.lib.microaudio' -- на четыре уровня выше папки либы; для одного файла --
    его папка."""
    here = os.path.dirname(os.path.abspath(__file__))
    pkg = __package__ or ''
    root = here
    if pkg:
        for _ in pkg.split('.'):
            root = os.path.dirname(root)
    return root


class _ProcessChannel:
    """Канал к stdin/stdout процесса воркера (asyncio, без потоков либы)."""

    def __init__(self, proc):
        self._proc = proc
        self._closed = False

    async def write(self, data):
        self._proc.stdin.write(data)
        await self._proc.stdin.drain()

    async def read_exactly(self, n):
        try:
            return await self._proc.stdout.readexactly(n)
        except asyncio.IncompleteReadError as e:
            raise EOFError('worker closed its output after %d of %d bytes' % (len(e.partial), n)) from None

    async def close(self):
        if self._closed:
            return
        self._closed = True
        p = self._proc
        if p.stdin is not None and not p.stdin.is_closing():
            p.stdin.close()
        try:
            await asyncio.wait_for(p.wait(), _CLOSE_WAIT_S)
        except asyncio.TimeoutError:
            if p.returncode is None:
                p.kill()
                await p.wait()


class _FileSource:
    """Файл на диске как источник: size, read(offset, n), close(). Чтение под замком (позиция
    файла общая), так что объект безопасен и при вызовах из разных потоков."""

    def __init__(self, path):
        self._f = open(path, 'rb')
        self.size = os.fstat(self._f.fileno()).st_size
        self._lock = threading.Lock()

    def read(self, offset, n):
        with self._lock:
            self._f.seek(offset)
            return self._f.read(n)

    def close(self):
        with self._lock:
            if not self._f.closed:
                self._f.close()


class DefaultHost:
    """Дверь на stdlib. Процесс воркера: тот же интерпретатор, `-E -s -m <module>`, рабочая
    папка -- корень импорта либы, stderr -- в никуда."""

    async def open_worker(self, module, args):
        proc = await asyncio.create_subprocess_exec(
            sys.executable, '-E', '-s', '-m', module, *args,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            cwd=_import_root())
        return _ProcessChannel(proc)

    def file_open(self, path):
        return _FileSource(path)
