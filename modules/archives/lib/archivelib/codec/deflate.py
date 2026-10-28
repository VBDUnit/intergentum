# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
archivelib.codec.deflate — потоковые компрессоры для ЗАПИСИ (обратные инфляции).

Пишем store (без сжатия) и deflate (сырой поток zlib). Каждый — потоковый:
кормим порцией сырых байт, получаем порцию сжатых; flush() сливает хвост.

Организм заряжается на стороне писателя (объём входных байт — это работа
упаковки), поэтому сами компрессоры его не трогают: это транспорт байт. При
записи бомбу строим не мы — детектор коэффициента нужен только при чтении.
"""

import zlib

from ..exceptions import UnsupportedFeature


class Deflator:
    """Потоковый компрессор. Базовый — store (без сжатия)."""
    method = 0    # ZIP store

    def compress(self, chunk):
        return chunk

    def flush(self):
        return b""


class StoreDeflator(Deflator):
    method = 0

    def compress(self, chunk):
        return chunk

    def flush(self):
        return b""


class DeflateDeflator(Deflator):
    method = 8    # ZIP deflate

    def __init__(self, level=6):
        # raw deflate (-MAX_WBITS) — без zlib-обёртки, как требует ZIP-метод 8
        self._c = zlib.compressobj(level, zlib.DEFLATED, -zlib.MAX_WBITS)

    def compress(self, chunk):
        return self._c.compress(chunk)

    def flush(self):
        return self._c.flush()


_DEFLATOR_BY_NAME = {
    "store": StoreDeflator,
    "deflate": DeflateDeflator,
}


def make_deflator(kind="deflate", **kw):
    cls = _DEFLATOR_BY_NAME.get(kind)
    if cls is None:
        raise UnsupportedFeature("compression method {0!r} is not supported for writing".format(kind))
    return cls(**kw)
