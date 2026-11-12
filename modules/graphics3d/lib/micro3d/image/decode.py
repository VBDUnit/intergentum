# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""image.decode — картинка из байтов или файла: формат по сигнатуре (АРХ_РЕНДЕР_МАТЕРИАЛЫ.md §22.5).

Декод — самостоятельная задача со своим существом (`limits=`), как у декодеров сцен `io`; внутри
процесса рендера/сцены можно передать готовое существо `h=`.
"""

from ..core import host as _host
from ..core.errors import MalformedError, UnsupportedError
from ..core.limits import _builder_h
from .exr import decode_exr, sniff_exr
from .hdr import decode_hdr, sniff_hdr
from .jpeg import decode_jpeg, sniff_jpeg
from .png import decode_png, sniff_png

#: формат → (распознавание, декодер); порядок — порядок проверки сигнатур
_CODECS = (("png", sniff_png, decode_png), ("jpeg", sniff_jpeg, decode_jpeg), ("hdr", sniff_hdr, decode_hdr),
           ("exr", sniff_exr, decode_exr))


def sniff_image(data):
    """Имя формата по сигнатуре ('png' | 'jpeg' | 'hdr' | 'exr') или None."""
    for name, sniff, _dec in _CODECS:
        if sniff(data):
            return name
    return None


def decode_image(data, limits=None, h=None):
    """Байты (bytes/bytearray) или путь к файлу → `Image`. Неизвестный формат — UnsupportedError."""
    h = _builder_h(h, limits)
    h.stress()
    if isinstance(data, str):
        data = _host.read_file(data, h)                # через дверь хоста (письмо канона К12)
    elif not isinstance(data, (bytes, bytearray, memoryview)):
        raise MalformedError("decode_image: expected bytes or a path")
    data = bytes(data)
    for _name, sniff, dec in _CODECS:
        if sniff(data):
            return dec(data, h)
    raise UnsupportedError("image: format not recognized (there are: %s)"
                           % ", ".join(n for n, _s, _d in _CODECS))
