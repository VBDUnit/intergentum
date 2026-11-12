# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""materials.lightbox — студийный лайтбокс по умолчанию (АРХ_ОКРУЖЕНИЕ §2, ТЗ_ОКРУЖЕНИЕ E1).

`DefaultLightboxTexture` — узел графа текстур (наследник `ImageTexture`): latlong-растр чёрного
помещения с яркими панелями; в трёх панелях — логотип Дмитрия «VBD в рамках» (вектор из SVG, данные
`_lightbox_data.py` — пишет `tools/gen_lightbox.py`). Растр строится ЛЕНИВО, раз на процесс и
разрешение (`lightbox_image`), в процессе, который первым его спросил (главный — до раздачи; воркерам
уезжает картинкой, как у `BitmapTexture`). Средняя по сфере — `MEAN` (0.347, АРХ_ОКРУЖЕНИЕ §9), известна
без растра (`known_mean`): `Environment` его не строит.

Геометрия — на сфере, не на атласе (АРХ §2.2): для пикселя latlong — направление, для панели —
гномоническая проекция на её плоскость; искажение у полюсов и шов по азимуту получаются сами. Логотип —
маска покрытия своим растеризатором (`image.raster`, even-odd), билинейно.
"""
import array as _array
import base64 as _b64
import math
import struct as _struct
import zlib as _zlib

from ..core.errors import MalformedError
from ..core.limits import _builder_h
from ..image.model import Image
from ..image.raster import fill_coverage, flatten_path
from ._lightbox_data import LOGO_B85
from .texture import ImageTexture, Texture, build_mips

#: средняя яркость по сфере. Было 0.08 (прежний `ambient`); решение Дмитрия 12.11 (АРХ_ОКРУЖЕНИЕ §9): софтбоксы ×5 —
#: ключевой ≈ 3, в отражении белый, — фон тот же: средняя подобрана так, что помещение не сдвигается (замер на 256…2048: 0.3470–0.3472)
MEAN = 0.347
#: ширина растра логотипа (пикс.) — с запасом под самую крупную панель 2048-растра
_LOGO_W = 1024
#: сколько пикселей растра строит заряд (канон §22)
_ROW_BATCH = 64
#: число построений растра в процессе (гейт ленивости)
BUILDS = 0
#: логотипы в панелях (гейт «логотип читается» сравнивает с растром без них)
LOGOS = True
#: вид панели с логотипом: "solid" — сплошная белая панель с тёмным логотипом (по умолчанию, решение
#: 11.11), "strokes" — светящиеся штрихи на слабой подложке (внутренняя опция)
STYLE = "solid"
_CACHE = {}
_LOGO = []

#: панели: (направление центра, ширина°, высота°, поворот°, яркость, мягкость края, логотип).
#: Ось Y — вверх, камера по умолчанию смотрит в −Z: «спереди» сцены — +Z (за камерой; его и отражает
#: шар). Как студийные HDRI продакшена: крупные сплошные софтбоксы — ключевой с логотипом сверху-слева
#: за камерой, заполняющий справа, контровой сзади, большой верхний; узкие полосы — блики на рёбрах.
#: Логотип — тёмный на белой панели (`STYLE`), как надпись на софтбоксе (АРХ §2.4, решение 11.11).
PANELS = (
    ((-0.55, 0.45, 1.0), 46.0, 26.0, 0.0, 50.0, 0.04, True),
    ((0.95, 0.22, 0.55), 38.0, 22.0, 14.0, 25.0, 0.04, True),
    ((-0.35, 0.4, -1.0), 40.0, 23.0, -18.0, 35.0, 0.04, True),
    ((0.0, 1.0, 0.15), 90.0, 46.0, 0.0, 30.0, 0.15, False),
    ((-1.0, 0.1, 0.3), 10.0, 60.0, 0.0, 40.0, 0.2, False),
    ((1.0, 0.08, -0.5), 9.0, 54.0, 0.0, 30.0, 0.2, False),
)
#: помещение (до нормировки): потолок, горизонт, пол у горизонта, пол внизу — тёмно-серый градиент:
#: светлее у горизонта, чтобы металл получал полутона, а не «чёрное с бликами»
_ROOM = (0.10, 0.45, 0.35, 0.18)
#: подложка панели с логотипом (доля яркости панели): контур панели читается, штрихи логотипа — ярче
_BACKING = 0.12


def _reset_cache():
    """Сбросить кэш растров процесса (гейты: детерминизм, ленивость)."""
    _CACHE.clear()


def _logo_commands():
    raw = _zlib.decompress(_b64.b85decode("".join(LOGO_B85)))
    W, H, n = _struct.unpack_from("<III", raw, 0)
    o = 12
    cmds = []
    for _ in range(n):
        code = raw[o]
        o += 1
        k = (2, 2, 6, 0)[code]
        vals = _struct.unpack_from("<%di" % k, raw, o) if k else ()
        o += 4 * k
        cmds.append(("M", "L", "C", "Z")[code:code + 1] + tuple(vals))
    return W, H, cmds


def _logo_mask(h):
    """Маска логотипа (белым по чёрному): (ширина, высота, array 'f' 0..1), раз на процесс."""
    if _LOGO:
        h.stress()
        return _LOGO[0]
    W, H, cmds = _logo_commands()
    s = _LOGO_W / float(W)
    lh = max(1, int(round(H * s)))
    sub = flatten_path(cmds, 0.25, (s, 0.0, 0.0, s, 0.0, 0.0), h)
    mask = fill_coverage(sub, _LOGO_W, lh, rule="evenodd", samples=4, h=h)
    _LOGO.append((_LOGO_W, lh, mask))
    return _LOGO[0]


def _norm(v):
    L = math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])
    return (v[0] / L, v[1] / L, v[2] / L)


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _basis(c, roll):
    """Базис панели: правая и верхняя оси, как у смотрящего ИЗНУТРИ сферы на центр с «верхом» по Y."""
    up = (0.0, 1.0, 0.0) if abs(c[1]) < 0.95 else (0.0, 0.0, -1.0 if c[1] > 0 else 1.0)
    r = _norm(_cross(c, up))
    u = _cross(r, c)
    cr, sr = math.cos(math.radians(roll)), math.sin(math.radians(roll))
    return ((r[0] * cr + u[0] * sr, r[1] * cr + u[1] * sr, r[2] * cr + u[2] * sr),
            (u[0] * cr - r[0] * sr, u[1] * cr - r[1] * sr, u[2] * cr - r[2] * sr))


def _dir(x, y, W, H):
    """Центр пикселя latlong → направление (та же развёртка, что `DirectionMap("latlong")`)."""
    ph = ((x + 0.5) / W - 0.5) * 2.0 * math.pi
    th = (0.5 - (y + 0.5) / H) * math.pi
    ct = math.cos(th)
    return (math.sin(ph) * ct, math.sin(th), -math.cos(ph) * ct)


def _pix(d, W, H):
    u = math.atan2(d[0], -d[2]) / (2.0 * math.pi) + 0.5
    v = math.atan2(d[1], math.sqrt(d[0] * d[0] + d[2] * d[2])) / math.pi + 0.5
    return u * W - 0.5, (1.0 - v) * H - 0.5


def _span(c, r, u, a, b, W, H):
    """Пиксели, которых панель касается: (строки y0..y1, столбцы — список отрезков x0..x1 с переносом)."""
    pts = []
    n = 48
    for i in range(n + 1):
        t = -1.0 + 2.0 * i / n
        for px, py in ((t * a, -b), (t * a, b), (-a, t * b), (a, t * b)):
            pts.append(_norm((c[0] + r[0] * px + u[0] * py, c[1] + r[1] * px + u[1] * py,
                              c[2] + r[2] * px + u[2] * py)))
    xy = [_pix(p, W, H) for p in pts]
    ys = [q[1] for q in xy]
    y0 = max(0, int(math.floor(min(ys))) - 2)
    y1 = min(H - 1, int(math.ceil(max(ys))) + 2)
    pole = None
    for sgn in (1.0, -1.0):                            # полюс внутри панели — все столбцы
        dc = sgn * c[1]
        if dc > 0.0 and abs(sgn * r[1] / dc) <= a and abs(sgn * u[1] / dc) <= b:
            pole = sgn
    if pole is not None:
        return (0 if pole > 0 else y0), (H - 1 if pole < 0 else y1), [(0, W - 1)]
    xs = sorted(q[0] for q in xy)
    gaps = [(xs[i + 1] - xs[i], i) for i in range(len(xs) - 1)]
    g, i = max(gaps) if gaps else (0.0, 0)
    if g > W / 2.0:                                    # через шов: от правой группы к левой с переносом
        lo, hi = xs[i + 1], xs[i] + W
    else:
        lo, hi = xs[0], xs[-1]
    x0 = int(math.floor(lo)) - 2
    x1 = int(math.ceil(hi)) + 2
    if x1 - x0 >= W:
        return y0, y1, [(0, W - 1)]
    if x0 < 0:
        return y0, y1, [(x0 + W, W - 1), (0, x1)]
    if x1 >= W:
        return y0, y1, [(x0, W - 1), (0, x1 - W)]
    return y0, y1, [(x0, x1)]


def _build(resolution, h):
    """Растр лайтбокса (Image, линейный float RGB), средняя по сфере — `MEAN`. Цена — до работы."""
    global BUILDS
    W, H = resolution
    h.stress()
    h.bits_cost(W, 16)
    h.bits_cost(H, 16)
    h.stress_amount(W * H / 4096.0)                    # фон строками + панели (≈ треть сферы)
    data = h.alloc_array("f", W * H * 3, 0)
    rows_c = []
    for y in range(H):                                 # помещение: функция высоты — строкой
        if y % _ROW_BATCH == 0:
            h.stress()
        sy = math.sin((0.5 - (y + 0.5) / H) * math.pi)
        if sy >= 0.0:                                 # горизонт → потолок, плавно
            v = _ROOM[1] + (_ROOM[0] - _ROOM[1]) * math.sqrt(sy)
        else:                                          # пол: у горизонта светлее, к низу — темнее
            v = _ROOM[2] + (_ROOM[3] - _ROOM[2]) * math.sqrt(-sy)
        data[y * W * 3:(y + 1) * W * 3] = _array.array("f", [v]) * (W * 3)
        rows_c.append(math.cos((0.5 - (y + 0.5) / H) * math.pi))
    sph = [math.sin(((x + 0.5) / W - 0.5) * 2.0 * math.pi) for x in range(W)]
    cph = [math.cos(((x + 0.5) / W - 0.5) * 2.0 * math.pi) for x in range(W)]
    sth = [math.sin((0.5 - (y + 0.5) / H) * math.pi) for y in range(H)]
    logo = _logo_mask(h) if LOGOS else None
    for (cdir, wd, hd, roll, inten, soft, has_logo) in PANELS:
        c = _norm(cdir)
        r, u = _basis(c, roll)
        a = math.tan(math.radians(wd) / 2.0)
        b = math.tan(math.radians(hd) / 2.0)
        ea, eb = a * (1.0 + soft), b * (1.0 + soft)
        y0, y1, xr = _span(c, r, u, ea, eb, W, H)
        for y in range(y0, y1 + 1):
            if (y - y0) % _ROW_BATCH == 0:
                h.stress()
            ct = rows_c[y]
            st = sth[y]
            o = y * W * 3
            for x0, x1 in xr:
                for x in range(x0, x1 + 1):
                    dx = sph[x] * ct; dz = -cph[x] * ct
                    dc = dx * c[0] + st * c[1] + dz * c[2]
                    if dc <= 0.0:
                        continue
                    px = (dx * r[0] + st * r[1] + dz * r[2]) / dc
                    py = (dx * u[0] + st * u[1] + dz * u[2]) / dc
                    if abs(px) >= ea or abs(py) >= eb:
                        continue
                    if has_logo:
                        if abs(px) >= a or abs(py) >= b:
                            continue
                        if logo is None:                   # гейт: та же панель без логотипа
                            val = inten if STYLE == "solid" else inten * _BACKING
                            k = o + 3 * x
                            data[k] += val; data[k + 1] += val; data[k + 2] += val
                            continue
                        lm = _logo_at(logo, (px / a + 1.0) * 0.5, (1.0 - py / b) * 0.5)
                        if STYLE == "solid":
                            val = inten * (1.0 - 0.95 * lm)
                        else:
                            val = inten * (_BACKING + (1.0 - _BACKING) * lm)
                    else:
                        fx = 1.0 if abs(px) <= a else (ea - abs(px)) / (ea - a)
                        fy = 1.0 if abs(py) <= b else (eb - abs(py)) / (eb - b)
                        val = inten * fx * fy
                    if val > 0.0:
                        k = o + 3 * x
                        data[k] += val
                        data[k + 1] += val
                        data[k + 2] += val
    # нормировка: средняя по сфере (вес — cos широты) → MEAN
    tot = 0.0
    ws = 0.0
    for y in range(H):
        if y % _ROW_BATCH == 0:
            h.stress()
        tot += rows_c[y] * sum(data[y * W * 3:(y + 1) * W * 3:3])
        ws += rows_c[y] * W
    k = MEAN / (tot / ws)
    for y in range(H):
        if y % _ROW_BATCH == 0:
            h.stress()
        seg = data[y * W * 3:(y + 1) * W * 3]
        data[y * W * 3:(y + 1) * W * 3] = _array.array("f", [v * k for v in seg])
    BUILDS += 1
    return Image(W, H, 3, data, "linear")


def _logo_at(logo, s, t):
    """Маска логотипа в (s, t) ∈ [0, 1]² (t — вниз), билинейно."""
    lw, lh, m = logo
    x = s * lw - 0.5
    y = t * lh - 0.5
    x0 = int(math.floor(x)); y0 = int(math.floor(y))
    fx = x - x0; fy = y - y0

    def at(i, j):
        if 0 <= i < lw and 0 <= j < lh:
            return m[j * lw + i]
        return 0.0
    return ((at(x0, y0) * (1 - fx) + at(x0 + 1, y0) * fx) * (1 - fy)
            + (at(x0, y0 + 1) * (1 - fx) + at(x0 + 1, y0 + 1) * fx) * fy)


def _check_res(resolution):
    try:
        W, H = resolution
    except (TypeError, ValueError):
        raise MalformedError("DefaultLightboxTexture: resolution — (width, height)")
    if isinstance(W, bool) or isinstance(H, bool) or not isinstance(W, int) or not isinstance(H, int) \
            or W < 8 or H < 4:
        raise MalformedError("DefaultLightboxTexture: resolution — integers, width ≥ 8, height ≥ 4")
    return (W, H)


def lightbox_image(resolution, h=None):
    """Растр лайтбокса разрешения `resolution` — раз на процесс (кэш), дальше тот же объект."""
    h = _builder_h(h)
    key = (_check_res(resolution), LOGOS, STYLE)
    img = _CACHE.get(key)
    h.stress()                                         # §1: и попадание в кэш — запрос
    if img is None:
        img = _build(key[0], h)
        _CACHE[key] = img
    return img


class DefaultLightboxTexture(ImageTexture):
    """Студийный лайтбокс (latlong): чёрное помещение, яркие панели, в трёх — логотип «VBD».
    `resolution` — (ширина, высота) растра, по умолчанию 2048×1024 (квадратный пиксель latlong); `strength` — множитель. Средняя по
    сфере — `MEAN` × `strength` (известна без растра). Растр — лениво, раз на процесс (`lightbox_image`)."""
    persist = ("resolution", "strength", "name")       # m3d: аргументы конструктора (АРХ_IO §2)
    __slots__ = ("resolution", "strength")

    def __init__(self, resolution=(2048, 1024), strength=1.0, name="lightbox"):
        res = _check_res(resolution)
        try:
            s = float(strength)
        except (TypeError, ValueError):
            raise MalformedError("DefaultLightboxTexture: strength — a finite number")
        if s != s or s in (float("inf"), float("-inf")):
            raise MalformedError("DefaultLightboxTexture: strength — a finite number")
        Texture.__init__(self, name, 3, None)
        self.resolution = res
        self.strength = s
        self.wrap = ("repeat", "clamp")
        self.filter = "trilinear"
        self.colorspace = "linear"
        self.image = None
        self.mips = None

    def ensure(self, h=None):
        """Растр и мипы — сейчас (главный процесс до раздачи; цена — существу `h`)."""
        if self.image is None:
            h = _builder_h(h)
            img = lightbox_image(self.resolution, h)
            mips = _MIPS.get((img.width, img.height, LOGOS, STYLE))
            if mips is None or mips[0] is not img:
                mips = build_mips(img, "linear", h)
                _MIPS[(img.width, img.height, LOGOS, STYLE)] = mips
            self.image = img
            self.mips = mips
        return self

    def known_mean(self):
        """Средняя по сфере без растра (нормировка построения)."""
        return (MEAN * self.strength,) * 3

    def evaluate(self, coords, params):
        if self.image is None:
            self.ensure()
        v = ImageTexture.evaluate(self, coords, params)
        s = self.strength
        return v if s == 1.0 else tuple(c * s for c in v)

    def __getstate__(self):
        self.ensure()                                  # в воркер — готовой картинкой, не заданием строить
        return {k: getattr(self, k) for cls in type(self).__mro__ for k in getattr(cls, "__slots__", ())
                if hasattr(self, k)}

    def __setstate__(self, st):
        for k, v in st.items():
            object.__setattr__(self, k, v)

    def __repr__(self):
        return "DefaultLightboxTexture(resolution=%r, strength=%g)" % (self.resolution, self.strength)


_MIPS = {}
