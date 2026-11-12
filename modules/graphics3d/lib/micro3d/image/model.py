# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""image.model — модель картинки (АРХ_РЕНДЕР_МАТЕРИАЛЫ.md §22.5).

`Image` — прямоугольник пикселей: ширина × высота × каналы (1 — серый, 2 — серый + альфа, 3 — RGB,
4 — RGBA), строки сверху вниз, каналы подряд в порядке RGB(A). Хранение — КАК В ФАЙЛЕ: `'B'` (8
бит), `'H'` (16 бит) или `'f'` (float); числовой `array.array`, поэтому при параллельном рендере
картинка уезжает в общую память сама (АРХ §21.1 п.2). `colorspace` — как закодированы ЦВЕТОВЫЕ
каналы данных: `"srgb"` или `"linear"` (альфа всегда линейна).
"""
import array as _array

from ..core.errors import MalformedError

#: код хранения → наибольшее значение (нормировка в [0, 1])
MAXVAL = {"B": 255, "H": 65535, "f": 1.0}
COLORSPACES = ("srgb", "linear")


class Image:
    """Растровая картинка библиотеки: `width`×`height`, `channels` (1–4), плоские данные `data`
    (8 или 16 бит, `depth`), пространство цвета `colorspace` ("srgb" | "linear"). Из файла —
    `decode_image`; в текстуру — `ImageTexture`."""
    persist = ("width", "height", "channels", "data", "colorspace")  # m3d: аргументы конструктора (АРХ_IO §2)
    #: `depth` хранится полем, а не читается у `data.typecode`: в воркере параллельного рендера
    #: `data` — вид общей памяти (memoryview), у него кода типа нет (АРХ §21.1 п.2)
    __slots__ = ("width", "height", "channels", "data", "colorspace", "depth")

    def __init__(self, width, height, channels, data, colorspace="srgb"):
        if not isinstance(width, int) or not isinstance(height, int) or width <= 0 or height <= 0:
            raise MalformedError("Image: width and height — integers > 0")
        if channels not in (1, 2, 3, 4):
            raise MalformedError("Image: 1–4 channels")
        if type(data) is not _array.array or data.typecode not in MAXVAL:
            raise MalformedError("Image: data — array 'B' | 'H' | 'f'")
        if len(data) != width * height * channels:
            raise MalformedError("Image: data length %d ≠ %d×%d×%d"
                                 % (len(data), width, height, channels))
        if colorspace not in COLORSPACES:
            raise MalformedError("Image: colorspace srgb|linear")
        self.width = width
        self.height = height
        self.channels = channels
        self.data = data
        self.colorspace = colorspace
        self.depth = data.typecode                       # код хранения: 'B' | 'H' | 'f'

    @property
    def maxval(self):
        return MAXVAL[self.depth]

    @property
    def has_alpha(self):
        return self.channels in (2, 4)

    def texel(self, x, y):
        """Сырые значения пикселя (x, y) — кортеж по каналам."""
        c = self.channels
        b = (y * self.width + x) * c
        return tuple(self.data[b:b + c])

    def __repr__(self):
        return "Image(%d×%d, %d channels, %s, %s)" % (self.width, self.height, self.channels,
                                                    self.depth, self.colorspace)
