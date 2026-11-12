# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""materials.texture — текстуры (АРХ_РЕНДЕР_МАТЕРИАЛЫ.md §22.4–§22.5).

```
Texture (база: компоненты, размерность координат dims, проекция по умолчанию, входы-параметры)
├── ImageTexture       — растр (`image.Image`): wrap по осям, фильтр nearest|bilinear|trilinear,
│                        мипы в линейном свете (строятся при создании), явное цветовое пространство
└── ProceduralTexture  — функция координат + её ОТФИЛЬТРОВАННАЯ версия по следу сэмпла
      ├── Checker      — шахматка 2D/3D, цвета — входы (константы, узлы, другие текстуры)
      ├── Noise        — value-шум 2D/3D, октавы; затухание к среднему, когда клетка мельче следа
      └── Gradient     — линейный/радиальный по координатам, цвета — входы
```

Контракт базы: `inputs()` — именованные параметры (графу: под-карты вычисляются тем же графом);
`coords_node(mapping, uv)` — узел координат (своя проекция текстуры или переданная); `evaluate(coords,
params)` → кортеж компонент; `as_node()` — узел графа `Tex`. Наследник ОБЯЗАН честно использовать
след, если он есть (`coords.dx/dy`): выборка без следа там, где он есть, — муар (АРХ §22.9 п.4).

Прежние имена (`ColorTexture`, `CheckerTexture`, `NoiseTexture`, `BitmapTexture`) — сахар над этой
иерархией; `sample(u, v)` — точечная выборка без следа (прежний API `MaterialInput.resolve`).
Соглашение UV (как в Максе/OBJ/OpenGL): u — вправо, v — ВВЕРХ; строка 0 картинки — верх, значит
v = 0 — нижняя строка; центры текселей — (i + 0.5)/W.
"""
import array as _array
import math

from ..core.colorspace import SRGB8_TO_LINEAR, UNORM8, linear_to_srgb, linear_to_srgb8, srgb_to_linear
from ..core.errors import MalformedError, UnsupportedError, AbstractMethodError
from ..core.limits import _builder_h
from ..image.decode import decode_image
from ..image.model import Image
from .graph import Node, Tex, as_node
from .mapping import Coords, FieldMap, Mapping, UVMap, XYZMap
from ..scene.entity import Attachable


def _const_value(v, u, w):
    """Параметр для прежнего `sample(u, v)`: константа как есть, текстура — её выборка в (u, v)."""
    if isinstance(v, Texture):
        return v.sample(u, w)
    if isinstance(v, Node):
        raise UnsupportedError("sample(u, v): a parameter node is evaluated only by the material graph")
    return v


def _color(v):
    if isinstance(v, (tuple, list)):
        return tuple(float(c) for c in v)
    return (float(v),)


class Texture(Attachable):
    """База текстуры."""
    __slots__ = ("name", "components", "mapping")
    type_name = "texture"
    #: размерности координат, которые текстура принимает
    dims = (2,)

    def __init__(self, name="texture", components=3, mapping=None):
        if mapping is not None and not isinstance(mapping, Mapping):
            raise MalformedError("%s: mapping — a projection (Mapping)" % type(self).__name__)
        self.name = name
        self.components = components
        self.mapping = mapping

    # ——— граф ———————————————————————————————————————————————————————————————
    def inputs(self):
        """Параметры-входы {имя: значение} (константа, узел, текстура)."""
        return {}

    def default_mapping(self):
        return UVMap("uv") if 2 in self.dims else XYZMap("object")

    def coords_node(self, mapping=None, uv=None):
        """Узел координат: переданная проекция → прежний `uv`-узел → своя → по умолчанию."""
        if mapping is None and uv is not None:
            mapping = FieldMap(uv, dims=2)
        mapping = mapping if mapping is not None else (self.mapping or self.default_mapping())
        if not isinstance(mapping, Mapping):
            raise MalformedError("%s: coordinates — a projection (Mapping)" % type(self).__name__)
        if mapping.dims not in self.dims:
            raise MalformedError("%s takes coordinates of dimension %s, mapping %s gives %d"
                                 % (type(self).__name__, self.dims, type(mapping).__name__, mapping.dims))
        return mapping

    def as_node(self):
        return Tex(self)

    def evaluate(self, coords, params):
        raise UnsupportedError("%s cannot evaluate()" % self.type_name)

    # ——— прежний API ———————————————————————————————————————————————————————————
    def sample(self, u, v):
        """Точечная выборка без следа в (u, v) — прежний API (`MaterialInput.resolve`)."""
        params = {k: _const_value(p, u, v) for k, p in self.inputs().items()}
        p = (u, v) if 2 in self.dims else (u, v, 0.0)
        return self.evaluate(Coords(p), params)

    def __repr__(self):
        return "%s(%r)" % (type(self).__name__, self.name)


# ─────────────────────────────────────────────────────────────────────────────
# процедурные
# ─────────────────────────────────────────────────────────────────────────────

def _widths(coords, scale, n):
    """Ширина следа по каждой оси в клетках (рамка параллелограмма производных); None — следа нет."""
    dx = coords.dx; dy = coords.dy
    if dx is None or dy is None:
        return None
    return [max(abs(dx[i]), abs(dy[i])) * scale for i in range(n)]


def _wave_int(t):
    """Интеграл прямоугольной волны s(t) = +1 на чётных клетках, −1 на нечётных, от 0 до t."""
    n = math.floor(t)
    f = t - n
    return f if n % 2 == 0 else 1.0 - f


def _wave(t, w):
    """Среднее прямоугольной волны по отрезку ширины w с центром t (w = 0 — значение в точке)."""
    if w <= 1e-12:
        return 1.0 if math.floor(t) % 2 == 0 else -1.0
    h = 0.5 * w
    r = (_wave_int(t + h) - _wave_int(t - h)) / w
    return 1.0 if r > 1.0 else (-1.0 if r < -1.0 else r)      # среднее ±1 — в [−1, 1]; ошибка округления


def _mix(a, b, t):
    n = max(len(a), len(b))
    a = a + (a[-1],) * (n - len(a)); b = b + (b[-1],) * (n - len(b))
    return tuple(x + (y - x) * t for x, y in zip(a, b))


class ProceduralTexture(Texture):
    """База процедурной текстуры: цвета A/B — входы; `pattern(coords) → t ∈ [0, 1]` (доля цвета B),
    уже отфильтрованная по следу; результат — смесь цветов."""
    __slots__ = ("color_a", "color_b", "scale")
    dims = (2, 3)

    def __init__(self, color_a=(0.0, 0.0, 0.0), color_b=(1.0, 1.0, 1.0), scale=1.0, name="procedural",
                 mapping=None):
        Texture.__init__(self, name, mapping=mapping)
        self.color_a = color_a
        self.color_b = color_b
        self.scale = float(scale)
        if isinstance(color_a, (tuple, list)):
            self.components = len(color_a)

    def inputs(self):
        return {"color_a": self.color_a, "color_b": self.color_b}

    def pattern(self, coords):
        raise AbstractMethodError()

    def evaluate(self, coords, params):
        return _mix(_color(params["color_a"]), _color(params["color_b"]), self.pattern(coords))


class Checker(ProceduralTexture):
    """Шахматка: клетка (⌊x·s⌋ + ⌊y·s⌋ [+ ⌊z·s⌋]) чётная — цвет A, нечётная — B. Фильтр по следу
    аналитический: среднее прямоугольной волны по ширине следа на каждой оси (произведение волн —
    точное среднее шахматки по прямоугольнику), без муара при любом удалении."""
    persist = ("color_a", "color_b", "scale", "name", "mapping")  # m3d: аргументы конструктора (АРХ_IO §2)
    __slots__ = ()

    def __init__(self, color_a=(0.0, 0.0, 0.0), color_b=(1.0, 1.0, 1.0), scale=8.0, name="checker",
                 mapping=None):
        ProceduralTexture.__init__(self, color_a, color_b, scale, name, mapping)

    def pattern(self, coords):
        p = coords.p
        s = self.scale
        n = len(p)
        w = _widths(coords, s, n) or [0.0] * n
        prod = 1.0
        for i in range(n):
            prod *= _wave(p[i] * s, w[i])
        return 0.5 - 0.5 * prod                      # +1 (чётная) → A, −1 → B


def _hash(seed, *cell):
    n = seed * 1274126177
    for k, c in enumerate(cell):
        n += c * (374761393, 668265263, 2246822519)[k]
    n = (n ^ (n >> 13)) * 1274126177
    return ((n ^ (n >> 16)) & 0xFFFFFF) / float(0xFFFFFF)


def _smooth(t):
    return t * t * (3.0 - 2.0 * t)


class Noise(ProceduralTexture):
    """Value-шум: случайные значения в узлах решётки (детерминированы `seed`), гладкая интерполяция
    между ними; `octaves` — сумма октав с удвоением частоты и половинным весом. Фильтр по следу:
    октава, чья клетка мельче следа (частота выше Найквиста), плавно гаснет к своему среднему 0.5."""
    persist = ("scale", "seed", "color_a", "color_b", "octaves", "name", "mapping")  # m3d: аргументы конструктора (АРХ_IO §2)
    __slots__ = ("seed", "octaves")

    def __init__(self, scale=8.0, seed=1, color_a=(0.0, 0.0, 0.0), color_b=(1.0, 1.0, 1.0), octaves=1,
                 name="noise", mapping=None):
        ProceduralTexture.__init__(self, color_a, color_b, scale, name, mapping)
        self.seed = int(seed)
        if not isinstance(octaves, int) or not 1 <= octaves <= 16:
            raise MalformedError("Noise: octaves — an integer 1–16")
        self.octaves = octaves

    def _value(self, p, freq, seed):
        f = [c * freq for c in p]
        c0 = [math.floor(v) for v in f]
        t = [_smooth(v - c) for v, c in zip(f, c0)]
        n = len(p)
        acc = 0.0
        for corner in range(1 << n):
            w = 1.0
            cell = []
            for i in range(n):
                bit = (corner >> i) & 1
                w *= t[i] if bit else 1.0 - t[i]
                cell.append(c0[i] + bit)
            if w:
                acc += w * _hash(seed, *cell)
        return acc

    def pattern(self, coords):
        p = coords.p
        total = 0.0
        norm = 0.0
        amp = 1.0
        freq = self.scale
        width = _widths(coords, 1.0, len(p))
        for k in range(self.octaves):
            v = self._value(p, freq, self.seed + 131 * k)
            if width is not None:
                cells = max(width) * freq                  # ширина следа в клетках октавы
                fade = min(1.0, max(0.0, 1.5 - cells))     # ≤ 0.5 клетки — шум, ≥ 1.5 — среднее
                v = 0.5 + (v - 0.5) * fade
            total += amp * v
            norm += amp
            amp *= 0.5
            freq *= 2.0
        return total / norm


class Gradient(ProceduralTexture):
    """Градиент: `linear` — по первой координате, `radial` — по расстоянию от начала координат;
    t = координата·scale с зажимом в [0, 1]. Функция гладкая — фильтра не требует."""
    persist = ("color_a", "color_b", "kind", "scale", "name", "mapping")  # m3d: аргументы конструктора (АРХ_IO §2)
    __slots__ = ("kind",)

    def __init__(self, color_a=(0.0, 0.0, 0.0), color_b=(1.0, 1.0, 1.0), kind="linear", scale=1.0,
                 name="gradient", mapping=None):
        if kind not in ("linear", "radial"):
            raise MalformedError("Gradient: kind linear|radial")
        ProceduralTexture.__init__(self, color_a, color_b, scale, name, mapping)
        self.kind = kind

    def pattern(self, coords):
        p = coords.p
        t = p[0] if self.kind == "linear" else math.sqrt(sum(c * c for c in p))
        t *= self.scale
        return 0.0 if t < 0.0 else (1.0 if t > 1.0 else t)


# ─────────────────────────────────────────────────────────────────────────────
# растр
# ─────────────────────────────────────────────────────────────────────────────

_WRAPS = ("repeat", "clamp", "mirror")
_FILTERS = ("nearest", "bilinear", "trilinear")


def _wrap(i, n, mode):
    if mode == "repeat":
        return i % n
    if mode == "clamp":
        return 0 if i < 0 else (n - 1 if i >= n else i)
    m = i % (2 * n)                                     # mirror
    return m if m < n else 2 * n - 1 - m


def _to_linear(v, depth, srgb):
    """Сырой отсчёт → линейное значение [0, 1]: 8 бит — одно чтение таблицы, иначе формула."""
    if depth == "B":
        return SRGB8_TO_LINEAR[v] if srgb else UNORM8[v]
    x = v / 65535.0 if depth == "H" else v
    return srgb_to_linear(x) if srgb else x


def _from_linear(x, depth, srgb):
    """Линейное значение → сырой отсчёт глубины `depth` (обратное `_to_linear`, с округлением)."""
    if srgb:
        x = linear_to_srgb(x)
    if depth == "f":
        return x
    mx = 255 if depth == "B" else 65535
    q = int(x * mx + 0.5)
    return 0 if q < 0 else (mx if q > mx else q)


def _layout(channels):
    """→ (есть альфа, число цветовых каналов)."""
    alpha = channels in (2, 4)
    return alpha, channels - 1 if alpha else channels


class ImageTexture(Texture):
    """Растровая текстура над `image.Image`. Цвета линеаризуются при выборке (sRGB → линейный по
    таблице), альфа линейна; фильтрация — в линейном свете с предумноженной альфой (прозрачные
    тексели не красят соседей). Мипы строятся ОДИН раз при создании (усреднение в линейном свете,
    хранение — в глубине исходника). Объект хранит только данные (картинки и параметры) — ни
    замыканий, ни таблиц на объекте: уезжает в общую память параллельного рендера как есть."""
    persist = ("image", "wrap", "filter", "colorspace", "name", "mapping")  # m3d: аргументы конструктора (АРХ_IO §2)
    persist_h = "h"
    __slots__ = ("image", "wrap", "filter", "colorspace", "mips")

    def __init__(self, image, wrap="repeat", filter="trilinear", colorspace=None, name="image",
                 mapping=None, limits=None, h=None):
        if not isinstance(image, Image):
            raise MalformedError("ImageTexture: expected an image.Image")
        wr = (wrap, wrap) if isinstance(wrap, str) else tuple(wrap)
        if len(wr) != 2 or any(w not in _WRAPS for w in wr):
            raise MalformedError("ImageTexture: wrap — repeat|clamp|mirror (or a pair per axis)")
        if filter not in _FILTERS:
            raise MalformedError("ImageTexture: filter — nearest|bilinear|trilinear")
        cs = colorspace if colorspace is not None else image.colorspace
        if cs not in ("srgb", "linear"):
            raise MalformedError("ImageTexture: colorspace srgb|linear")
        Texture.__init__(self, name, image.channels, mapping)
        self.image = image
        self.wrap = wr
        self.filter = filter
        self.colorspace = cs
        self.mips = (build_mips(image, cs, _builder_h(h, limits)) if filter == "trilinear" else (image,))

    @classmethod
    def from_file(cls, path, limits=None, h=None, **kw):
        """Файл PNG/JPEG → текстура. Загрузка — ОДИН процесс: декод и мипы под одним существом."""
        h = _builder_h(h, limits)
        return cls(decode_image(path, h=h), h=h, **kw)

    @classmethod
    def from_bytes(cls, data, limits=None, h=None, **kw):
        h = _builder_h(h, limits)
        return cls(decode_image(data, h=h), h=h, **kw)

    @classmethod
    def from_pixels(cls, width, height, channels, pixels, colorspace="linear", **kw):
        """Пиксели вызывающего (array 'B'/'H'/'f' или последовательность float, строки сверху
        вниз) → текстура."""
        data = pixels if isinstance(pixels, _array.array) else _array.array("f", pixels)
        return cls(Image(width, height, channels, data, colorspace), colorspace=colorspace, **kw)

    # ——— выборка ———————————————————————————————————————————————————————————————
    def _texel(self, img, x, y):
        """Тексель уровня (x, y) с переносом по краям → линейные компоненты (цвет предумножен)."""
        w = img.width
        xi = _wrap(x, w, self.wrap[0]); yi = _wrap(y, img.height, self.wrap[1])
        c = img.channels
        b = (yi * w + xi) * c
        d = img.data
        dep = img.depth
        srgb = self.colorspace == "srgb"
        alpha, nc = _layout(c)
        col = [_to_linear(d[b + k], dep, srgb) for k in range(nc)]
        if alpha:
            a = _to_linear(d[b + nc], dep, False)
            return [v * a for v in col] + [a]
        return col

    def _bilinear(self, img, u, v):
        x = u * img.width - 0.5
        y = (1.0 - v) * img.height - 0.5
        x0 = math.floor(x); y0 = math.floor(y)
        fx = x - x0; fy = y - y0
        a = self._texel(img, x0, y0); b = self._texel(img, x0 + 1, y0)
        c = self._texel(img, x0, y0 + 1); d = self._texel(img, x0 + 1, y0 + 1)
        return [(a[k] * (1 - fx) + b[k] * fx) * (1 - fy) + (c[k] * (1 - fx) + d[k] * fx) * fy
                for k in range(len(a))]

    def _finish(self, vals):
        """Из предумноженного — в обычный цвет + альфа."""
        if self.image.channels in (2, 4):
            a = vals[-1]
            col = [v / a for v in vals[:-1]] if a > 0.0 else [0.0] * (len(vals) - 1)
            return tuple(col) + (a,)
        return tuple(vals)

    def lod(self, coords):
        """Уровень мипа по следу: log2 длины большей производной в ТЕКСЕЛЯХ базового уровня
        (изотропно); нет следа — 0."""
        dx = coords.dx; dy = coords.dy
        if dx is None or dy is None:
            return 0.0
        W = self.image.width; H = self.image.height
        rho = max(math.hypot(dx[0] * W, dx[1] * H), math.hypot(dy[0] * W, dy[1] * H))
        return math.log2(rho) if rho > 1.0 else 0.0

    def evaluate(self, coords, params):
        u, v = coords.p[0], coords.p[1]
        img = self.image
        if self.filter == "nearest":
            return self._finish(self._texel(img, math.floor(u * img.width),
                                            math.floor((1.0 - v) * img.height)))
        lod = self.lod(coords) if self.filter == "trilinear" else 0.0
        top = len(self.mips) - 1
        if lod >= top:
            return self._finish(self._bilinear(self.mips[top], u, v))
        l0 = int(lod); t = lod - l0
        a = self._bilinear(self.mips[l0], u, v)
        if t == 0.0:
            return self._finish(a)
        b = self._bilinear(self.mips[l0 + 1], u, v)
        return self._finish([x + (y - x) * t for x, y in zip(a, b)])


def _box_taps(n, m):
    """n отсчётов оси → m (m ≤ n): у выхода o — [(вход, вес)] по доле покрытия отрезка
    [o·n/m, (o+1)·n/m) (бокс-фильтр; при n = 2m — ровно пары, при нечётном n — три отсчёта с
    дробными весами, без потери крайнего столбца). Веса выхода дают в сумме 1."""
    s = n / float(m)
    taps = []
    for o in range(m):
        lo = o * s; hi = lo + s
        row = []
        i = int(lo)
        while i < n and i < hi:
            w = min(hi, i + 1.0) - max(lo, float(i))
            if w > 1e-12:
                row.append((i, w / s))
            i += 1
        taps.append(row)
    return taps


def _lin_seq(raw, depth, srgb):
    """Сырые отсчёты → линейные значения (список); 8 бит — чтением таблицы."""
    if depth == "B":
        t = SRGB8_TO_LINEAR if srgb else UNORM8
        return [t[v] for v in raw]
    return [_to_linear(v, depth, srgb) for v in raw]


def _enc_seq(vals, depth, srgb):
    """Линейные значения → сырые отсчёты глубины `depth` (8 бит sRGB — то же `linear_to_srgb8`, что
    у записи кадра: одно определение)."""
    if depth == "B" and srgb:
        return [linear_to_srgb8(v) for v in vals]
    return [_from_linear(v, depth, srgb) for v in vals]


def _linear_row(img, y, srgb):
    """Строка уровня → линейные предумноженные значения (список длины ширина × каналы)."""
    c = img.channels
    w = img.width
    alpha, nc = _layout(c)
    dep = img.depth
    b = y * w * c
    raw = img.data[b:b + w * c]
    out = [0.0] * (w * c)
    if alpha:
        a = _lin_seq(raw[nc::c], dep, False)
        out[nc::c] = a
        for k in range(nc):
            out[k::c] = [v * x for v, x in zip(_lin_seq(raw[k::c], dep, srgb), a)]
    else:
        for k in range(c):
            out[k::c] = _lin_seq(raw[k::c], dep, srgb)
    return out


def _reduce(seq, taps):
    """Бокс-свёртка ряда по отводам `_box_taps`. Ровное деление пополам (все отводы — пары с весом
    ½) считается срезами — тот же фильтр, без поэлементной индексации."""
    if len(seq) == 2 * len(taps):
        return [(p + q) * 0.5 for p, q in zip(seq[0::2], seq[1::2])]
    return [sum(seq[i] * w for i, w in t) for t in taps]


def build_mips(img, colorspace, h=None):
    """Пирамида мипов (АРХ §22.5): каждый следующий уровень — вдвое меньше по каждой оси (не меньше
    1), бокс-фильтр в ЛИНЕЙНОМ свете с предумноженной альфой; хранение — в глубине исходника.
    Строится раз при создании текстуры; память — построчно (O(ширины) рабочего буфера), выход —
    под кортизолом существа создателя. → кортеж уровней (уровень 0 — сам исходник)."""
    h = _builder_h(h)
    srgb = colorspace == "srgb"
    c = img.channels
    alpha, nc = _layout(c)
    dep = img.depth
    levels = [img]
    cur = img
    while cur.width > 1 or cur.height > 1:
        w = max(1, cur.width // 2); hh = max(1, cur.height // 2)
        h.stress()
        h.stress_amount(cur.width * cur.height * c / 256.0)
        out = h.alloc_array(dep, w * hh * c, 0)
        tx = _box_taps(cur.width, w)
        ty = _box_taps(cur.height, hh)
        for y in range(hh):
            col = None                                 # строки входа, свёрнутые по вертикали
            for yy, wy in ty[y]:
                row = _linear_row(cur, yy, srgb)
                col = [v * wy for v in row] if col is None else [p + v * wy for p, v in zip(col, row)]
            chans = [col[k::c] for k in range(c)]      # свёртка по горизонтали — по каналам
            red = [_reduce(ch, tx) for ch in chans]
            o = y * w * c
            if alpha:
                av = red[nc]
                for k in range(nc):
                    out[o + k:o + w * c:c] = _array.array(dep, _enc_seq(
                        [v / x if x > 0.0 else 0.0 for v, x in zip(red[k], av)], dep, srgb))
                out[o + nc:o + w * c:c] = _array.array(dep, _enc_seq(av, dep, False))
            else:
                for k in range(c):
                    out[o + k:o + w * c:c] = _array.array(dep, _enc_seq(red[k], dep, srgb))
        cur = Image(w, hh, c, out, img.colorspace)
        levels.append(cur)
    return tuple(levels)


# ─────────────────────────────────────────────────────────────────────────────
# прежние имена — сахар
# ─────────────────────────────────────────────────────────────────────────────

class ColorTexture(Texture):
    """Сплошной цвет — вырожденная текстура: в графе это константа (`Const`), не выборка."""
    persist = ("color", "name")  # m3d: аргументы конструктора (АРХ_IO §2)
    __slots__ = ("color",)
    type_name = "color_texture"

    def __init__(self, color=(1.0, 1.0, 1.0), name="color"):
        Texture.__init__(self, name, len(tuple(color)))
        self.color = tuple(float(c) for c in color)

    def as_node(self):
        return as_node(self.color)

    def evaluate(self, coords, params):
        return self.color


class CheckerTexture(Checker):
    """Прежнее имя шахматки (UV-проекция, scale — клеток на единицу uv)."""
    persist = ("color_a", "color_b", "scale", "name")  # m3d: аргументы конструктора (АРХ_IO §2)
    __slots__ = ()
    type_name = "checker_texture"

    def __init__(self, color_a=(0.0, 0.0, 0.0), color_b=(1.0, 1.0, 1.0), scale=8.0, name="checker"):
        Checker.__init__(self, color_a, color_b, scale, name)


class NoiseTexture(Noise):
    """Прежнее имя шума (одна октава, UV-проекция)."""
    persist = ("scale", "seed", "color_a", "color_b", "name")  # m3d: аргументы конструктора (АРХ_IO §2)
    __slots__ = ()
    type_name = "noise_texture"

    def __init__(self, scale=8.0, seed=1, color_a=(0.0, 0.0, 0.0), color_b=(1.0, 1.0, 1.0), name="noise"):
        Noise.__init__(self, scale, seed, color_a, color_b, 1, name)


class BitmapTexture(ImageTexture):
    """Прежнее имя растровой текстуры из float-пикселей (линейные значения, строки сверху вниз).
    Выборка — по общему соглашению `ImageTexture` (v вверх, центры текселей, nearest)."""
    def persist_args(self):
        """m3d: пиксели — данными картинки (линейные), размер, каналы, повтор, имя."""
        im = self.image
        return {"pixels": im.data, "width": im.width, "height": im.height, "components": im.channels,
                "wrap": self.wrap[0], "name": self.name}           # BitmapTexture: повтор — один на обе оси
    __slots__ = ()
    type_name = "bitmap_texture"

    def __init__(self, pixels, width, height, components=3, wrap="repeat", name="bitmap"):
        if wrap not in ("repeat", "clamp"):
            raise MalformedError("wrap: repeat|clamp")
        data = pixels if isinstance(pixels, _array.array) else _array.array("f", pixels)
        if len(data) != width * height * components:
            raise MalformedError("bitmap: pixel length does not match width*height*components")
        ImageTexture.__init__(self, Image(int(width), int(height), int(components), data, "linear"),
                              wrap=wrap, filter="nearest", colorspace="linear", name=name)
