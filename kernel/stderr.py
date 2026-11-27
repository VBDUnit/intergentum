# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ограниченный дубль оповещений. Только поток писателя обращается к приёмнику."""
import io
import os
import sys

from sync.atomic import Atomic
from sync.base import LEVEL_KERNEL_LOCK, holders_alive_sanity, running_loop_or_none
from sync.locks import Lock
from sync.mailbox import Mailbox
from sync.threads import spawn_thread

DEFAULT_STDERR = object()
MAX_PENDING = 128
# Предел в символах ограничивает также память Python-строки (до четырёх байтов на символ).
MAX_CHARS = 4096
DRAIN_SECONDS = 0.25


def _open_sink(stream):
    # У настоящего stderr — отдельный сырой поток: блокировка write не держит буфер интерпретатора.
    if stream is DEFAULT_STDERR:
        stream = sys.stderr
    if stream is None:
        return None, None
    try:
        fd = stream.fileno()
    except (AttributeError, io.UnsupportedOperation):
        return stream, None
    encoding = getattr(stream, 'encoding', None) or 'utf-8'
    copy = os.dup(fd)
    try:
        raw = open(copy, 'wb', buffering=0)
    except BaseException:
        os.close(copy)
        raise
    # WindowsConsoleIO принимает UTF-8 и вызывает WriteConsoleW независимо от кодовой страницы.
    return raw, encoding if isinstance(raw, io.FileIO) else 'utf-8'


class StderrWriter:
    """Один потребитель на ядро. Заблокированный системный вызов владеет своей копией
    дескриптора до возврата. Под `_gate` только постановка и закрытие входа очереди,
    поэтому завершение ядра и следующий экземпляр независимы от этого вызова."""
    def __init__(self, stream):
        self._gate = Lock('kernel.stderr.publish', level=LEVEL_KERNEL_LOCK + 1, floor_check=False)
        self._gate_sanity = holders_alive_sanity(self._gate)
        self._queue = Mailbox('kernel.stderr')
        self._finished = Mailbox('kernel.stderr.finished')
        self._closed = Atomic(0)
        self._lost = Atomic(0)
        self._done = Atomic(0)
        self._sink = None
        self._encoding = None
        try:
            self._sink, self._encoding = _open_sink(stream)
            if self._sink is not None:
                spawn_thread(self._pump, sanity=lambda: not self._done.get(), name='kernel.stderr.writer')
                return
        except Exception:
            if self._encoding is not None:
                self._sink.close()
        self._done.set(1)

    def submit(self, severity, source, code, text):
        parts = ('[', severity, '] ', source, ' ', code, ': ', text)
        line = ''.join(part[:MAX_CHARS] for part in parts)
        if sum(map(len, parts)) > MAX_CHARS:
            line = line[:MAX_CHARS - 2] + '…'
        with self._gate.held(self._gate_sanity):
            if self._closed.get() or self._done.get():
                self._lost.increment()
                return
            _, evicted = self._queue.post_bounded(line + '\n', MAX_PENDING, evict_oldest=True)
        if evicted is not None:
            self._lost.increment()

    def _write(self, text):
        data = text if self._encoding is None else text.encode(self._encoding, errors='backslashreplace')
        while data:
            if self._encoding is not None and isinstance(self._sink, io.FileIO):
                count = os.write(self._sink.fileno(), data)
            else:
                count = self._sink.write(data)
            if count is None and self._encoding is None:
                # У простого текстового приёмника хоста write может быть процедурой.
                break
            if not isinstance(count, int) or count <= 0 or count > len(data):
                raise OSError('приёмник stderr не подтвердил запись')
            data = data[count:]
        if self._encoding is None:
            flush = getattr(self._sink, 'flush', None)
            if flush is not None:
                flush()

    def _pump(self):
        try:
            while True:
                has, item = self._queue.try_take()
                if has:
                    try:
                        self._write(item)
                    except Exception:
                        self._lost.increment()
                    continue
                if self._closed.get() and not self._queue.size():
                    return
                self._queue.wait(lambda box: box.size() or self._closed.get(), lambda: not self._done.get(), 60)
        finally:
            try:
                if self._encoding is not None:
                    self._sink.close()
            finally:
                self._done.set(1)
                self._finished.wake()

    def close(self):
        with self._gate.held(self._gate_sanity):
            self._closed.set(1)
        self._queue.wake()

        if running_loop_or_none() is None and not self._done.get():
            self._finished.wait(self._finished_writing, self._closing, DRAIN_SECONDS)

    def _finished_writing(self, box):
        return self._done.get() != 0

    def _closing(self):
        return self._closed.get() != 0

    async def wait_closed_async(self):
        if self._closed.get() and not self._done.get():
            await self._finished.wait_async(self._finished_writing, self._closing, DRAIN_SECONDS)

    def debug_snapshot(self):
        return {'pending': self._queue.size(), 'lost': self._lost.get()}
