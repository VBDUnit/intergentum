# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тело сообщения HTTP/1.1 (RFC 9112 §6–§7): порционный разбор по длине и `chunked`, сборка кусков `chunked`.

Декодеры — автоматы без ввода-вывода: `feed(байты) → (тело, остаток, готово)`; остаток — байты после конца тела
(следующий запрос по keep-alive). Сколько читать за раз — решает вызывающий.
"""
from .errors import ProtocolError

#: Потолок строки размера куска (размер в hex и расширения): 1 КБ — с запасом над любыми честными расширениями.
MAX_SIZE_LINE = 1024
#: Потолок размера одного куска: 2⁶³−1 — предел целого со знаком в чужих реализациях; больше — заведомо битый вход.
MAX_CHUNK = (1 << 63) - 1


class LengthDecoder:
    """Тело ровно `length` байт."""

    def __init__(self, length):
        if length < 0:
            raise ValueError('длина тела не бывает отрицательной')
        self.remaining = length

    @property
    def done(self):
        return self.remaining == 0

    def feed(self, data):
        take = data[:self.remaining]
        self.remaining -= len(take)
        return take, data[len(take):], self.remaining == 0


class ChunkedDecoder:
    """Тело `Transfer-Encoding: chunked`: куски «размер CRLF данные CRLF», конец — кусок нулевой длины и трейлеры.
    Трейлеры читаются и отбрасываются (их потолок — `max_trailers` байт); битая разметка — `ProtocolError`."""

    _SIZE, _DATA, _DATA_END, _TRAILER = range(4)

    def __init__(self, *, max_trailers):
        self._state = self._SIZE
        self._line = b''
        self._left = 0
        self._trailers = 0
        self._max_trailers = max_trailers
        self.done = False

    def feed(self, data):
        body = bytearray()
        position = 0
        while position < len(data) and not self.done:
            if self._state == self._DATA:
                take = data[position:position + self._left]
                body += take
                self._left -= len(take)
                position += len(take)
                if self._left == 0:
                    self._state = self._DATA_END
                continue
            newline = data.find(b'\n', position)
            if newline < 0:
                self._line += data[position:]
                self._check_line()
                position = len(data)
                break
            line = self._line + data[position:newline]
            self._line = b''
            position = newline + 1
            line = line[:-1] if line.endswith(b'\r') else line
            self._line_done(line)
        return bytes(body), data[position:], self.done

    def _check_line(self):
        if self._state == self._DATA_END and self._line not in (b'', b'\r'):
            raise ProtocolError('chunked: за данными куска нет конца строки')
        limit = MAX_SIZE_LINE if self._state != self._TRAILER else self._max_trailers
        if len(self._line) > limit:
            raise ProtocolError('chunked: строка разметки длиннее потолка')

    def _line_done(self, line):
        if self._state == self._SIZE:
            if len(line) > MAX_SIZE_LINE:
                raise ProtocolError('chunked: строка размера длиннее потолка')
            size_text = line.split(b';', 1)[0].strip(b' \t')
            if not size_text or not all(byte in b'0123456789abcdefABCDEF' for byte in size_text) or len(size_text) > 16:
                raise ProtocolError('chunked: битый размер куска')
            size = int(size_text, 16)
            if size > MAX_CHUNK:
                raise ProtocolError('chunked: кусок больше предела')
            if size == 0:
                self._state = self._TRAILER
            else:
                self._left = size
                self._state = self._DATA
        elif self._state == self._DATA_END:
            if line:
                raise ProtocolError('chunked: за данными куска нет конца строки')
            self._state = self._SIZE
        else:
            if not line:
                self.done = True
                return
            self._trailers += len(line) + 2
            if self._trailers > self._max_trailers:
                raise ProtocolError('chunked: трейлеры больше потолка')


def encode_chunk(data):
    """Кусок `chunked`; пустые данные — пустые байты (пустой кусок означал бы конец тела)."""
    if not data:
        return b''
    return b'%x\r\n' % len(data) + bytes(data) + b'\r\n'


def last_chunk():
    """Последний кусок `chunked` без трейлеров."""
    return b'0\r\n\r\n'
