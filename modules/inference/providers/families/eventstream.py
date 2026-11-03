# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Двоичные кадры `application/vnd.amazon.eventstream` (семейство `BEDROCK`, ТЗ семейств Э6; ресерч 01 §2.1 — Smithy
«Amazon Event Stream Specification»). Свой фреймер, не SSE: поток режется на кадры по длинам, каждый сверяется по
CRC32 (`zlib.crc32` — тот же «GZIP CRC32»).

Кадр: 4 Б полной длины (big-endian, вместе с собой и хвостовым CRC) + 4 Б длины заголовков + 4 Б CRC32 прелюдии (по
первым 8 байтам) + заголовки + тело + 4 Б CRC32 кадра (по всему, кроме себя); накладные — 16 Б. Заголовок: 1 Б длины
имени, имя UTF-8, 1 Б типа, значение по типу (0/1 — истина/ложь без значения, 2 — байт, 3 — 2 Б, 4 — 4 Б, 5 — 8 Б,
6 — байты с 2 Б длины, 7 — строка с 2 Б длины, 8 — 8 Б времени, 9 — 16 Б UUID). Неверная длина или CRC —
`ConnectionResetError`: поток испорчен, это обрыв, а не данные."""
import struct
import zlib

PRELUDE = 12
TRAILER = 4
#: Предел кадра по спецификации (16 МиБ) и заголовков (128 КиБ): больше — испорченная длина, а не кадр.
MAX_FRAME = 16 * 1024 * 1024
MAX_HEADERS = 128 * 1024
_FIXED = {2: 1, 3: 2, 4: 4, 5: 8, 8: 8, 9: 16}


def _headers(data):
    out = {}
    i = 0
    while i < len(data):
        size = data[i]
        name = data[i + 1:i + 1 + size].decode('utf-8')
        i += 1 + size
        kind = data[i]
        i += 1
        if kind in (0, 1):
            value = kind == 0
        elif kind in (6, 7):
            length = struct.unpack('>H', data[i:i + 2])[0]
            raw = data[i + 2:i + 2 + length]
            value = raw.decode('utf-8') if kind == 7 else bytes(raw)
            i += 2 + length
        elif kind in _FIXED:
            value = bytes(data[i:i + _FIXED[kind]])
            i += _FIXED[kind]
        else:
            raise ConnectionResetError(f'eventstream: неизвестный тип заголовка {kind}')
        out[name] = value
    return out


class Reader:
    """Куски байтов в любом нарезе → кадры `(заголовки, тело)`."""

    def __init__(self):
        self._buffer = bytearray()

    def feed(self, piece):
        self._buffer += piece
        out = []
        while len(self._buffer) >= PRELUDE:
            total, headers_length, prelude_crc = struct.unpack('>III', self._buffer[:PRELUDE])
            if zlib.crc32(self._buffer[:8]) != prelude_crc:
                raise ConnectionResetError('eventstream: CRC прелюдии не сошёлся')
            if total < PRELUDE + TRAILER + headers_length or total > MAX_FRAME or headers_length > MAX_HEADERS:
                raise ConnectionResetError(f'eventstream: длина кадра {total} не годится')
            if len(self._buffer) < total:
                break
            frame = bytes(self._buffer[:total])
            del self._buffer[:total]
            if zlib.crc32(frame[:-TRAILER]) != struct.unpack('>I', frame[-TRAILER:])[0]:
                raise ConnectionResetError('eventstream: CRC кадра не сошёлся')
            out.append((_headers(frame[PRELUDE:PRELUDE + headers_length]),
                        frame[PRELUDE + headers_length:-TRAILER]))
        return out

    @property
    def pending(self):
        """Байты недочитанного кадра."""
        return len(self._buffer)
