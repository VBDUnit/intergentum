# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Нарезка потока байт на строки с потолком строки — для построчных протоколов поверх тела ответа (SSE и подобные:
события разбирает потребитель, это его знание). Конец строки — LF, CR перед ним срезается."""
from .errors import ProtocolError


class LineTooLongError(ProtocolError):
    """Строка длиннее потолка: собеседник шлёт не то, что обещал, — сбой соединения, не усечение."""


class LineSplitter:
    """`feed(байты) → [строки]` — готовые строки без перевода; хвост без перевода ждёт следующей порции.
    `finish() → строка | None` — хвост в конце потока (последняя строка без перевода)."""

    def __init__(self, max_line):
        if max_line < 1:
            raise ValueError('потолок строки — не меньше 1 байта')
        self._max_line = max_line
        self._tail = bytearray()

    def feed(self, data):
        self._tail += data
        lines = []
        start = 0
        while True:
            newline = self._tail.find(b'\n', start)
            if newline < 0:
                break
            line = bytes(self._tail[start:newline])
            if line.endswith(b'\r'):
                line = line[:-1]
            if len(line) > self._max_line:
                raise LineTooLongError(f'строка потока больше потолка {self._max_line} байт')
            lines.append(line)
            start = newline + 1
        del self._tail[:start]
        if len(self._tail) > self._max_line:
            raise LineTooLongError(f'строка потока больше потолка {self._max_line} байт')
        return lines

    def finish(self):
        if not self._tail:
            return None
        line = bytes(self._tail)
        self._tail.clear()
        return line
