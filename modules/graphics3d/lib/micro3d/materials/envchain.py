# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""materials.envchain — предфильтрованная цепочка окружения по шероховатости (АРХ_ОКРУЖЕНИЕ §3, ТЗ E2).

ОДНА цепочка на всех потребителей (сканлайн, рейкаст, шероховатые промахи рейтрейса, вьювер, GPU):
уровни latlong по шероховатости `ROUGHNESS` (0 — сама карта; дальше — свёртка лепестком GGX своей
шероховатости, α = r², как у `materials.lobes`), разрешение падает с шероховатостью. Считается раз на
окружение (кэш процесса) под существом вызывающего, цена — до работы.

Свёртка — выборкой по важности лепестка (n = v = R, вес n·l), «фильтрованной»: уровень мипа источника —
по телесному углу выборки (Колбер–Кривански), поэтому 48 выборок дают гладкий результат без пятен.
Таблица `A, B` (F0·A + B — интеграл BRDF) отдельно НЕ нужна: это `GGX_S0 − GGX_S1` и `GGX_S1` таблиц
лепестков (`albedo_mu` лепестка GGX) — одно определение (DRY).

Источник: константа — все уровни константа; текстура latlong (`ImageTexture` / лайтбокс) — её мипы.
Прочие поля (процедурные) — сначала растр 256×128 выборкой поля, дальше так же."""
import array as _array
import math

from ..core.errors import MalformedError
from ..core.limits import _builder_h
from .graph import CompiledField, Tex
from .mapping import DirectionMap, DirectionPoint, _sphere_uv
from .texture import ImageTexture, build_mips
from ..image.model import Image

#: шероховатости уровней (0 — исходная карта)
ROUGHNESS = (0.0, 0.15, 0.3, 0.5, 0.75, 1.0)
#: размер уровня r > 0 (ширина; высота — половина): с ростом шероховатости деталь не нужна
_SIZE = {0.15: 128, 0.3: 64, 0.5: 32, 0.75: 32, 1.0: 32}
#: потолок уровня мипа источника при свёртке (см. `_prefilter`)
_LOD_CAP = 3.0
#: выборок лепестка на тексель уровня: широкому лепестку — больше (иначе соседние тексели шумят
#: по-разному и «шероховатый» уровень выходит пятнистее более гладкого — замер 11.11)
_SAMPLES = {0.15: 32, 0.3: 48, 0.5: 96, 0.75: 128, 1.0: 192}
#: растр поля без своей картинки (процедурное окружение)
_FIELD_RES = (256, 128)
#: сколько выборок — один заряд стресса (канон §22)
_BATCH = 4096
_CACHE = {}


class EnvLevel:
    """Уровень цепочки: шероховатость, latlong-растр (ширина, высота, RGB float плоско)."""
    __slots__ = ("roughness", "width", "height", "data", "_poles")

    def __init__(self, roughness, width, height, data):
        self.roughness = roughness
        self.width = width
        self.height = height
        self.data = data
        self._poles = None

    def poles(self):
        """Значения на полюсах (север, юг) — средние крайних строк. Полюс — одна точка сферы, а строки latlong
        у полюса разнятся по u: без своего значения полюса выборка у полюса зависела бы от u, то есть от
        шума направления в последнем бите (ковариантность осей ломалась, замер 12.11: ±6 % у нормали «вверх»)."""
        if self._poles is None:
            W, H, d = self.width, self.height, self.data
            out = []
            for row in (0, H - 1):
                o = row * W * 3
                out.append(tuple(sum(d[o + c:o + W * 3:3]) / W for c in range(3)))
            self._poles = (out[0], out[1])
        return self._poles

    def bilinear(self, u, v):
        """Билинейная выборка (u — по кругу; v = 1 — север, строка 0). Между центром крайней строки и полюсом —
        к значению полюса (`poles`): у полюса выборка не зависит от u (сфера непрерывна)."""
        W, H, d = self.width, self.height, self.data
        x = u * W - 0.5
        y = (1.0 - v) * H - 0.5
        x0 = math.floor(x); y0 = math.floor(y)
        fx = x - x0; fy = y - y0
        out = [0.0, 0.0, 0.0]
        for yy, wy in ((y0, 1.0 - fy), (y0 + 1, fy)):
            if wy == 0.0:
                continue
            yc = 0 if yy < 0 else (H - 1 if yy >= H else yy)
            for xx, wx in ((x0, 1.0 - fx), (x0 + 1, fx)):
                if wx == 0.0:
                    continue
                o = (yc * W + (xx % W)) * 3
                w = wx * wy
                out[0] += d[o] * w; out[1] += d[o + 1] * w; out[2] += d[o + 2] * w
        if y < 0.0:                                    # северная шапка: полюс на y = −0.5
            t = min(1.0, max(0.0, y * 2.0 + 1.0))
            pn = self.poles()[0]
            out = [pn[k] + (out[k] - pn[k]) * t for k in range(3)]
        elif y > H - 1:                                # южная: полюс на y = H − 0.5
            t = min(1.0, max(0.0, (y - (H - 1)) * 2.0))
            ps = self.poles()[1]
            out = [out[k] + (ps[k] - out[k]) * t for k in range(3)]
        return out


class EnvChain:
    """Цепочка окружения: уровни `levels` (по `ROUGHNESS`), средняя `mean`. `sample(d, r)` — яркость
    отражения по направлению `d` при шероховатости `r` (линейно между соседними уровнями)."""
    __slots__ = ("levels", "mean", "strength", "axes")

    def __init__(self, levels, mean, strength=1.0, axes=None):
        self.levels = levels
        self.mean = mean
        self.strength = strength
        self.axes = axes if axes is not None and not axes.identity else None

    def oriented(self, axes):
        """Та же цепочка (уровни общие) для сцены с осями `axes` (АРХ_ОСИ §3): цепочка строится в каноне неба
        («Y вверх»), `sample` переводит мировое направление R⁻¹. Тождество — сама цепочка."""
        if axes is None or axes.identity:
            return self
        return EnvChain(self.levels, self.mean, self.strength, axes)

    def sample(self, d, roughness):
        if self.axes is not None:
            d = self.axes.inv_vector(d)
        u, v = _uv(d)
        r = 0.0 if roughness <= 0.0 else (1.0 if roughness >= 1.0 else roughness)
        i = 0
        while i + 1 < len(self.levels) - 1 and self.levels[i + 1].roughness < r:
            i += 1
        a, b = self.levels[i], self.levels[i + 1]
        t = (r - a.roughness) / (b.roughness - a.roughness)
        x = a.bilinear(u, v)
        if t <= 0.0:
            out = x
        else:
            y = b.bilinear(u, v)
            out = [p + (q - p) * t for p, q in zip(x, y)]
        s = self.strength
        return (out[0] * s, out[1] * s, out[2] * s)


def _uv(d):
    """Направление → (u, v) latlong — `mapping._sphere_uv` (одно определение; у полюса u = 0.5, как у шейдера)."""
    return _sphere_uv(d[0], d[1], d[2])


def _dir(u, v):
    ph = (u - 0.5) * 2.0 * math.pi
    th = (v - 0.5) * math.pi
    ct = math.cos(th)
    return (math.sin(ph) * ct, math.sin(th), -math.cos(ph) * ct)


def _key(env):
    """Ключ кэша: константа и сила — значением; поле — тождеством узла (узел держит запись кэша)."""
    if env.node is None:
        return ("const", tuple(env.constant), env.strength)
    node = env.node
    tex = node.texture if isinstance(node, Tex) else None
    if tex is not None and type(tex).__name__ == "DefaultLightboxTexture":
        return ("lightbox", tex.resolution, tex.strength, env.strength)
    return ("node", id(node), env.strength)


def prefilter_chain(env, h=None):
    """Цепочка окружения `env` (`Environment`) — раз на процесс (кэш), дальше тот же объект."""
    h = _builder_h(h)
    h.stress()                                         # §1: и попадание в кэш — запрос
    k = _key(env)
    hit = _CACHE.get(k)
    if hit is not None:
        return hit[0]
    ch = _prefilter(env, h)
    _CACHE[k] = (ch, env.node)                         # узел жив, пока жива запись: id не переиспользуется
    return ch


def _reset_cache():
    _CACHE.clear()


def _plain_latlong(node):
    """Поле — растровая текстура в развёртке latlong без своих тайлинга, сдвига и поворота: её мипы и
    есть источник (уровень 0 — сама картинка)."""
    tex = node.texture if isinstance(node, Tex) else None
    if not isinstance(tex, ImageTexture):
        return None
    mp = node.inputs.get("coords")
    if not isinstance(mp, DirectionMap) or mp.kind != "latlong" or mp.rotation \
            or any(t != 1.0 for t in mp.tiling) or any(o != 0.0 for o in mp.offset):
        return None
    return tex


def _source(env, h):
    """Источник цепочки → (уровень 0, мипы источника [(w, h, data)] — для фильтрованной выборки)."""
    node = env.node
    if node is None:
        c = env.constant
        lv = EnvLevel(0.0, 2, 1, _array.array("f", list(c) * 2))
        return lv, [(2, 1, lv.data)]
    tex = _plain_latlong(node)
    if tex is not None:
        if hasattr(tex, "ensure"):
            tex.ensure(h)
        img = tex.image
        if img.depth == "f" and img.channels == 3 and getattr(tex, "strength", 1.0) == 1.0:
            mips = [(m_.width, m_.height, m_.data) for m_ in tex.mips]
            return EnvLevel(0.0, img.width, img.height, img.data), mips
    # любое другое поле (процедурное, своя проекция, сила текстуры) — растр выборкой поля по направлению
    # тем же графом, что промах (`CompiledField` + `DirectionPoint`)
    W, H = _FIELD_RES
    h.stress_amount(W * H / 64.0)
    field = CompiledField(node, h)
    field.bind(h)
    pt = DirectionPoint()
    data = h.alloc_array("f", W * H * 3, 0)
    for y in range(H):
        if y % 16 == 0:
            h.stress()
        v = 1.0 - (y + 0.5) / H
        for x in range(W):
            val = field.evaluate(pt.set(*_dir((x + 0.5) / W, v)))
            if not isinstance(val, (tuple, list)):
                val = (val, val, val)
            elif len(val) < 3:
                val = (val[0],) * 3
            o = (y * W + x) * 3
            data[o] = val[0]; data[o + 1] = val[1]; data[o + 2] = val[2]
    img = Image(W, H, 3, data, "linear")
    mips = build_mips(img, "linear", h)
    return EnvLevel(0.0, W, H, data), [(m_.width, m_.height, m_.data) for m_ in mips]


def _hammersley(i, n):
    b = i
    r = 0.0
    f = 0.5
    while b:
        if b & 1:
            r += f
        b >>= 1
        f *= 0.5
    return (i + 0.5) / n, r


def _prefilter(env, h):
    """Посчитать цепочку (без кэша). Цена — до работы: выборки всех уровней."""
    h = _builder_h(h)
    h.stress()
    total = sum(_SIZE[r] * (_SIZE[r] // 2) * _SAMPLES[r] for r in ROUGHNESS[1:])
    h.stress_amount(total / 1024.0)
    h.charge(sum(_SIZE[r] * (_SIZE[r] // 2) * 3 * 4 for r in ROUGHNESS[1:]))
    lv0, mips = _source(env, h)
    if env.node is None:                               # константа: все уровни — она же (точно)
        c = env.constant
        levels = [lv0] + [EnvLevel(r, 2, 1, _array.array("f", list(c) * 2)) for r in ROUGHNESS[1:]]
        return EnvChain(levels, tuple(env.mean), env.strength)
    W0, H0 = mips[0][0], mips[0][1]
    omega_p = 4.0 * math.pi / (W0 * H0)
    mips = [EnvLevel(0.0, *mp) for mp in mips]         # уровни мипа — раз (полюса считаются раз на уровень)
    levels = [lv0]
    for r in ROUGHNESS[1:]:
        a = r * r
        a2 = a * a
        W = _SIZE[r]; H = W // 2
        data = h.alloc_array("f", W * H * 3, 0)
        ns = _SAMPLES[r]
        seq = [_hammersley(i, ns) for i in range(ns)]
        # выборка лепестка в базисе нормали: (cosθh, sinθh, φ) и её pdf — не зависят от текселя
        taps = []
        for e1, e2 in seq:
            ct = math.sqrt((1.0 - e1) / (1.0 + (a2 - 1.0) * e1))
            st = math.sqrt(max(0.0, 1.0 - ct * ct))
            ph = 2.0 * math.pi * e2
            hx, hy, hz = st * math.cos(ph), st * math.sin(ph), ct
            lz = 2.0 * hz * hz - 1.0                    # l = 2(n·h)h − n, n = (0, 0, 1)
            if lz <= 0.0:
                continue
            lx, ly = 2.0 * hz * hx, 2.0 * hz * hy
            den = ct * ct * (a2 - 1.0) + 1.0
            D = a2 / (math.pi * den * den)
            pdf = D / 4.0                              # n = v ⇒ pdf(l) = D·(n·h) / (4·(v·h)) = D / 4
            omega_s = 1.0 / (ns * pdf + 1e-300)
            # уровень мипа — по телесному углу выборки, с потолком: мипы latlong усредняют в пикселях, у
            # полюсов грубый мип размазывает верхний софтбокс по широте и поднимает среднюю (замер 11.11)
            lod = min(_LOD_CAP, max(0.0, 0.5 * math.log2(omega_s / omega_p)))
            taps.append((lx, ly, lz, lod))
        done = 0
        for y in range(H):
            v = 1.0 - (y + 0.5) / H
            for x in range(W):
                done += len(taps)
                if done >= _BATCH:
                    h.stress()
                    done = 0
                n = _dir((x + 0.5) / W, v)
                tx, ty = _tangents(n)
                acc0 = acc1 = acc2 = 0.0
                wsum = 0.0
                for lx, ly, lz, lod in taps:
                    d = (tx[0] * lx + ty[0] * ly + n[0] * lz, tx[1] * lx + ty[1] * ly + n[1] * lz,
                         tx[2] * lx + ty[2] * ly + n[2] * lz)
                    c = _mip_sample(mips, d, lod)
                    acc0 += c[0] * lz; acc1 += c[1] * lz; acc2 += c[2] * lz
                    wsum += lz
                o = (y * W + x) * 3
                data[o] = acc0 / wsum; data[o + 1] = acc1 / wsum; data[o + 2] = acc2 / wsum
        levels.append(EnvLevel(r, W, H, data))
    return EnvChain(levels, tuple(env.mean), env.strength)


def _tangents(n):
    up = (0.0, 1.0, 0.0) if abs(n[1]) < 0.999 else (1.0, 0.0, 0.0)
    tx = (up[1] * n[2] - up[2] * n[1], up[2] * n[0] - up[0] * n[2], up[0] * n[1] - up[1] * n[0])
    L = math.sqrt(tx[0] * tx[0] + tx[1] * tx[1] + tx[2] * tx[2])
    tx = (tx[0] / L, tx[1] / L, tx[2] / L)
    ty = (n[1] * tx[2] - n[2] * tx[1], n[2] * tx[0] - n[0] * tx[2], n[0] * tx[1] - n[1] * tx[0])
    return tx, ty


def _mip_sample(mips, d, lod):
    """Источник по направлению на дробном уровне мипа (трилинейно); `mips` — уровни `EnvLevel`."""
    u, v = _uv(d)
    top = len(mips) - 1
    if lod >= top:
        return mips[top].bilinear(u, v)
    l0 = int(lod)
    t = lod - l0
    a = mips[l0].bilinear(u, v)
    if t <= 0.0:
        return a
    b = mips[l0 + 1].bilinear(u, v)
    return [p + (q - p) * t for p, q in zip(a, b)]


class EnvDistribution:
    """Выборка направлений окружения по важности (АРХ_ОКРУЖЕНИЕ §5, ТЗ E4): плотность ∝ яркость уровня
    цепочки (r = 0.15, 128×64 — софтбоксы чуть размыты, этого хватает для важности) × cos широты, плюс
    равномерная доля `_FLOOR` (нет «дыр» плотности: оценка несмещённа при любом поле). Сэмпл — тексель
    по маргинальной и условной функциям распределения, точка — равномерно внутри текселя по (u, v).
    `pdf(d)` — плотность по телесному углу в направлении d (для MIS)."""
    __slots__ = ("W", "H", "rows", "cols", "pix")
    _FLOOR = 0.05

    def __init__(self, level, h=None):
        h = _builder_h(h)
        W, H, d = level.width, level.height, level.data
        h.stress()
        h.stress_amount(W * H / 256.0)
        lum = [0.2126 * d[3 * i] + 0.7152 * d[3 * i + 1] + 0.0722 * d[3 * i + 2] for i in range(W * H)]
        avg = sum(lum) / (W * H) or 1.0
        rows = []
        cols = []
        pix = []
        acc_r = 0.0
        for y in range(H):
            c = math.cos(((0.5 - (y + 0.5) / H)) * math.pi)
            acc = 0.0
            cr = []
            prow = []
            for x in range(W):
                w = (max(0.0, lum[y * W + x]) / avg + self._FLOOR) * c
                prow.append(w)
                acc += w
                cr.append(acc)
            cols.append([v / acc for v in cr] if acc > 0.0 else [(i + 1.0) / W for i in range(W)])
            pix.append(prow)
            acc_r += acc
            rows.append(acc_r)
        tot = acc_r
        self.rows = [v / tot for v in rows]
        # плотность текселя по (u, v) ∈ [0,1]²: вес / Σ · (W·H)
        self.pix = [[w / tot * W * H for w in prow] for prow in pix]
        self.cols = cols
        self.W = W
        self.H = H

    def sample(self, u1, u2):
        """(u1, u2) ∈ [0, 1)² → (направление, плотность по телесному углу) или None."""
        y = _bisect(self.rows, u1)
        x = _bisect(self.cols[y], u2)
        r0 = self.rows[y - 1] if y else 0.0
        fy = (u1 - r0) / ((self.rows[y] - r0) or 1.0)
        c0 = self.cols[y][x - 1] if x else 0.0
        fx = (u2 - c0) / ((self.cols[y][x] - c0) or 1.0)
        u = (x + min(max(fx, 0.0), 1.0)) / self.W
        v = 1.0 - (y + min(max(fy, 0.0), 1.0)) / self.H
        d = _dir(u, v)
        p = self.pdf_uv(x, y, v)
        return (d, p) if p > 0.0 else None

    def pdf_uv(self, x, y, v):
        ct = math.cos((v - 0.5) * math.pi)
        if ct <= 1e-9:
            return 0.0
        return self.pix[y][x] / (2.0 * math.pi * math.pi * ct)

    def pdf(self, d):
        u, v = _uv(d)
        x = min(self.W - 1, max(0, int(u * self.W)))
        y = min(self.H - 1, max(0, int((1.0 - v) * self.H)))
        return self.pdf_uv(x, y, v)


def _bisect(cdf, u):
    lo, hi = 0, len(cdf) - 1
    while lo < hi:
        mid = (lo + hi) // 2
        if cdf[mid] < u:
            lo = mid + 1
        else:
            hi = mid
    return lo


def env_distribution(env, h=None):
    """Выборка окружения `env` по важности или None (константа / поле без цепочки). Кэш — у цепочки."""
    if env is None or env.node is None:
        return None
    try:
        ch = prefilter_chain(env, h)
    except MalformedError:
        return None
    k = ("dist",) + _key(env)
    hit = _CACHE.get(k)
    if hit is None:
        hit = (EnvDistribution(_dist_level(env, ch), h), env.node)
        _CACHE[k] = hit
    return hit[0]


def _dist_level(env, ch):
    """Растр для важности: мип текстуры окружения шириной ≤ 256 (края софтбоксов чёткие — плотность
    там, где свет), иначе уровень цепочки r = 0.15. Сила текстуры — множитель, на важность не влияет."""
    tex = _plain_latlong(env.node)
    mips = getattr(tex, "mips", None) if tex is not None else None
    if mips:
        for mp in mips:
            if mp.width <= 256 and mp.depth == "f" and mp.channels == 3:
                return EnvLevel(0.0, mp.width, mp.height, mp.data)
    return ch.levels[1]


_ATLAS = {}


def env_atlas(chain, w0, h=None):
    """Цепочка → атлас уровней одной таблицей для шейдеров (рендерер на видеокарте, просмотрщик):
    (ширина, высота, array 'f' RGBA построчно, [(ширина, высота, строка, шероховатость)] по уровням). Уровень 0
    (зеркальный) — мип источника шириной ≤ `w0` (бокс 2×2 в линейном свете). Раз на цепочку и `w0`."""
    h = _builder_h(h)
    h.stress()
    hit = _ATLAS.get((id(chain), w0))
    if hit is not None and hit[0] is chain:
        return hit[1]
    levels = []
    for lv in chain.levels:
        W, H, d = lv.width, lv.height, lv.data
        while W > w0 and H > 1:
            h.stress_amount(W * H / 1024.0)
            W2, H2 = W // 2, max(1, H // 2)
            nd = h.alloc_array("f", W2 * H2 * 3, 0)
            for y in range(H2):
                if y % 64 == 0:
                    h.stress()
                r0 = 2 * y * W * 3
                r1 = min(2 * y + 1, H - 1) * W * 3
                a = d[r0:r0 + W * 3]
                b = d[r1:r1 + W * 3]
                o = y * W2 * 3
                for c in range(3):
                    nd[o + c:o + W2 * 3:3] = _array.array("f", [(p + q + r + t) * 0.25 for p, q, r, t in
                                                                zip(a[c::6], a[c + 3::6], b[c::6], b[c + 3::6])])
            W, H, d = W2, H2, nd
        levels.append((W, H, d, lv.roughness))
    aw = max(lv[0] for lv in levels)
    ah = sum(lv[1] + 2 for lv in levels)              # + строки полюсов (север, юг) — `EnvLevel.poles`
    out = h.alloc_array("f", aw * ah * 4, 0)
    geo = []
    yo = 0
    for W, H, d, r in levels:
        for y in range(H):
            o = (yo + y) * aw * 4
            for c in range(3):
                out[o + c:o + W * 4:4] = d[y * W * 3 + c:(y + 1) * W * 3:3]
        for k, pole in enumerate(EnvLevel(r, W, H, d).poles()):
            o = (yo + H + k) * aw * 4
            for c in range(3):
                out[o + c:o + W * 4:4] = _array.array("f", [pole[c]]) * W
        geo.append((float(W), float(H), float(yo), float(r)))
        yo += H + 2
    res = (aw, ah, out, geo)
    if len(_ATLAS) > 4:                                # несколько окружений подряд — не копить
        _ATLAS.clear()
    _ATLAS[(id(chain), w0)] = (chain, res)
    return res


#: ширина зеркального уровня цепочки, которую рендер везёт в задание (растр и видеокарта — одна): мип
#: источника; полный растр лайтбокса (2048) воркерам каждого кадра не нужен
TRANSPORT_W0 = 1024


def transport_chain(chain, w0=TRANSPORT_W0, h=None):
    """Цепочка для задания рендера: уровень 0 — мип источника шириной ≤ `w0` (те же уровни, что у атласа
    видеокарты — сканлайн и видеокарта видят одну картинку), прочие — как есть. Раз на цепочку."""
    if chain.levels[0].width <= w0:
        return chain
    h = _builder_h(h)
    h.stress()
    k = ("transport", id(chain), w0)
    hit = _CACHE.get(k)
    if hit is not None and hit[1] is chain:
        return hit[0]
    aw, _ah, adata, geo = env_atlas(chain, w0, h)
    W, H = int(geo[0][0]), int(geo[0][1])
    d = h.alloc_array("f", W * H * 3, 0)
    for y in range(H):
        o = y * aw * 4
        for c in range(3):
            d[y * W * 3 + c:(y + 1) * W * 3:3] = adata[o + c:o + W * 4:4]
    tc = EnvChain([EnvLevel(0.0, W, H, d)] + list(chain.levels[1:]), chain.mean, chain.strength)
    _CACHE[k] = (tc, chain)
    return tc
