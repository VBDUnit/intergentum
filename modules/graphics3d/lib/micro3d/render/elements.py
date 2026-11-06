# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""render.elements — элементы рендера: объявления, источники, фильтры, сведение сэмплов
(АРХ_РЕНДЕР_МАТЕРИАЛЫ.md §10, §10.4а).

Элемент — именованный буфер, который рендер может выдать: `Element(имя, код, компоненты, фильтр,
clear, referred, источник)`. Три независимых оси, каждая — иерархия классов, а не ветки:

  * ИСТОЧНИК (`Source`) — откуда значение сэмпла: ядро (глубина), запись попадания (позиция,
    нормаль, ключ вершины), треугольник пакета (грань, узел, материал), вектор света материала
    (`beauty`, классы лепестков, источники). Источник сам говорит, что ему нужно (`needs_hit`,
    `slots`), и выдаёт пишущую функцию, связанную с раскладкой — горячий цикл без поиска по именам.
  * ФИЛЬТР (`Filter`) — как сэмплы пикселя сводятся в пиксель: mean / min / nearest / topn. Он же
    знает свои плоскости в кадре и как прочесть значение пикселя.
  * СЕМЕЙСТВА имён — `face.<ключ>`, `vertex.<ключ>`, `light.<имя>`: новый ключ грани сразу
    доступен как элемент без кода.

Плоскости элементов — в кадре (`Framebuffer.planes`, арена общей памяти при параллели, §21).
"""
import array as _array
import bisect as _bisect
import math

from ..core.errors import MalformedError, UnsupportedError, AbstractMethodError
from ..core.ident import frame_face_id, stable_id
from ..core.colorspace import linear_to_srgb8, unit_to_byte
from ..core.limits import _builder_h, armed
from ..core.palette import id_color
from ..mesh.faceid import face_color_id
from ..mesh.surfaces import FOUNDER_COLUMN
from .display import display_rgb, luminance

_INF = float("inf")
#: id-заглушка пустого слота top-N
ID_NONE = -1
#: число старших id в пикселе (АРХ §10.4)
TOPN = 4
_INT_TC = frozenset("bBhHiIlLqQ")
_FLOAT_TC = frozenset("fd")


# ─────────────────────────────────────────────────────────────────────────────
# ГЕОМЕТРИЯ СЭМПЛОВ ТАЙЛА
# ─────────────────────────────────────────────────────────────────────────────

class TileSamples:
    """Сетка сэмплов тайла: s×s на пиксель, номер сэмпла — строка-major в пространстве сэмплов
    тайла (ширина `tw·s`). `sub` — смещения сэмплов пикселя от его первого; `order` — те же
    смещения по удалению от центра пикселя (для `nearest`; равные — меньший номер)."""
    __slots__ = ("x0", "y0", "tw", "th", "s", "TW", "n", "sub", "order")

    def __init__(self, rect, s):
        x0, y0, x1, y1 = rect
        self.x0 = x0; self.y0 = y0
        self.tw = x1 - x0; self.th = y1 - y0
        self.s = s
        self.TW = self.tw * s
        self.n = self.TW * self.th * s
        sub = []
        dist = []
        c = (s - 1) / 2.0
        for j in range(s):
            for i in range(s):
                sub.append(j * self.TW + i)
                dist.append(((i - c) ** 2 + (j - c) ** 2, j * s + i))
        self.sub = sub
        self.order = [sub[k] for _, k in sorted(dist)]

    def pixels(self, width):
        """(номер первого сэмпла пикселя, номер пикселя в кадре) по всем пикселям тайла."""
        s = self.s; TW = self.TW
        for ly in range(self.th):
            row = (self.y0 + ly) * width + self.x0
            base = ly * s * TW
            for lx in range(self.tw):
                yield base + lx * s, row + lx


# ─────────────────────────────────────────────────────────────────────────────
# ФИЛЬТРЫ
# ─────────────────────────────────────────────────────────────────────────────

class Filter:
    """Правило сведения сэмплов. `blurrable` — применимы ли размывающие постпроцессоры (§10.4).
    Фильтры — одиночки модуля (MEAN, MIN, NEAREST, TOP): при передаче воркеру сериализуются
    ссылкой на имя (`glob`), чтобы сравнение `is` оставалось верным и в воркере."""
    name = ""
    glob = ""
    blurrable = False

    # ⛔━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
    # ⛔ ПАРАЛЛЕЛЬ-СТРАЖ: pickle-filter {
    # ⛔ «НЕ ЛЕЗЬ СЮДА СВОИМИ ПОТНЫМИ РУЧОНКАМИ — НЕ ЛОМАЙ РАСПАРАЛЛЕЛИВАНИЕ, ЗДЕСЬ ВСЁ
    # ⛔ СДЕЛАНО ПО УМУ.» Почему так и почему нельзя иначе — ПАРАЛЛЕЛЬ_НЕ_ЛОМАТЬ.md §5 `pickle-filter`.
    # ⛔ Любая правка ниже валит стенд (tools/check_parallel_guard.py), пока не принята явно:
    # ⛔ --accept pickle-filter --why "почему параллель цела".
    # ⛔━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
    def __reduce__(self):
        return self.glob
    # ⛔ ПАРАЛЛЕЛЬ-СТРАЖ: pickle-filter }

    def planes(self, el, npx):
        """[(имя плоскости, код, число элементов, заливка)] этого элемента в кадре."""
        return [(el.name, el.typecode, el.comps * npx, el.clear)]

    def store_typecode(self, el):
        """Код хранилища сэмплов тайла — тот же, что у плоскости: при s = 1 сведение — копия
        строк хранилища в плоскость (ось сэмплов длины 1 — тождество, не особый случай)."""
        return el.typecode

    def new_store(self, h, el, n):
        """Хранилище сэмплов тайла, ЗАРАНЕЕ залитое `clear`: промах сэмпла уже несёт фон, и
        среднее/минимум сводятся без проверки попаданий."""
        tc = self.store_typecode(el)
        a = h.alloc_array(tc, n * el.comps, 0)
        clear = el.clear if len(el.clear) == el.comps else el.clear[:1] * el.comps
        if n and any(c != 0 for c in clear):
            a[:] = _array.array(tc, clear) * n
        return a

    def _copy_rows(self, el, store, ts, fb):
        """s = 1: строка сэмплов тайла и есть строка пикселей — копия байтов в плоскость."""
        plane = fb.planes[el.name]
        c = el.comps; W = fb.width; n = ts.tw * c
        for ly in range(ts.th):
            b = ((ts.y0 + ly) * W + ts.x0) * c
            sb = ly * ts.TW * c
            plane[b:b + n] = store[sb:sb + n]

    def resolve(self, el, store, vis, ts, fb):
        raise AbstractMethodError()

    def value(self, el, planes, i):
        """Значение пикселя i: кортеж компонент."""
        p = planes[el.name]
        c = el.comps
        return tuple(p[i * c:(i + 1) * c])

    def gather(self, el, srcs, dst, i, src=None):
        """ПЕРЕСБОРКА пикселя `i` кадра-приёмника `dst` (плоскости) из пикселей других кадров
        (АРХ_СВЕТ_КАМЕРЫ §4.1: грани куба, проходы DOF): `srcs` — [(плоскости источника, номер
        пикселя, вес > 0)], `src` — имя плоскости в источнике (по умолчанию имя элемента).
        Основа — источник наибольшего веса (значение не смешивается); MEAN/MIN/TOP — свои."""
        if not srcs:
            return
        name = src or el.name
        pl, j, _w = max(srcs, key=lambda t: t[2])
        c = el.comps
        dst[el.name][i * c:(i + 1) * c] = pl[name][j * c:(j + 1) * c]


def _fill_rows(fb, ts, name, tc, fill, per_px):
    """Залить строки тайла в плоскости значением-шаблоном (копированием байтов): так пиксели без
    попаданий получают `clear` без поэлементного цикла; дальше пишутся только покрытые."""
    plane = fb.planes[name]
    row = _array.array(tc, fill) * (ts.tw * per_px // len(fill))
    W = fb.width
    n = ts.tw * per_px
    for ly in range(ts.th):
        b = ((ts.y0 + ly) * W + ts.x0) * per_px
        plane[b:b + n] = row
    return plane


class MeanFilter(Filter):
    """Среднее по всем сэмплам пикселя; промах сэмпла несёт `clear` (хранилище залито им)."""
    name = "mean"
    glob = "MEAN"
    blurrable = True

    def gather(self, el, srcs, dst, i, src=None):
        if not srcs:
            return
        name = src or el.name
        c = el.comps; out = dst[el.name]
        tot = 0.0
        for _pl, _j, w in srcs:
            tot += w
        inv = 1.0 / tot
        for q in range(c):
            acc = 0.0
            for pl, j, w in srcs:
                acc += w * pl[name][j * c + q]
            out[i * c + q] = acc * inv

    def resolve(self, el, store, vis, ts, fb):
        if ts.s == 1:
            return self._copy_rows(el, store, ts, fb)
        plane = fb.planes[el.name]
        c = el.comps; sub = ts.sub
        inv = 1.0 / len(sub)
        rng = range(c)
        s = ts.s; TW = ts.TW; W = fb.width
        for ly in range(ts.th):
            base = ly * s * TW
            prow = (ts.y0 + ly) * W + ts.x0
            for lx in range(ts.tw):
                k0 = base + lx * s
                b = (prow + lx) * c
                for q in rng:
                    acc = 0.0
                    for o in sub:
                        acc += store[(k0 + o) * c + q]
                    plane[b + q] = acc * inv


class MinFilter(Filter):
    """Минимум по сэмплам (глубина: ближайшее); промах несёт `clear` (бесконечность)."""
    name = "min"
    glob = "MIN"

    def gather(self, el, srcs, dst, i, src=None):
        if srcs:
            name = src or el.name
            dst[el.name][i] = min(pl[name][j] for pl, j, _w in srcs)

    def resolve(self, el, store, vis, ts, fb):
        if ts.s == 1:
            return self._copy_rows(el, store, ts, fb)
        plane = fb.planes[el.name]
        sub = ts.sub
        s = ts.s; TW = ts.TW; W = fb.width
        for ly in range(ts.th):
            base = ly * s * TW
            prow = (ts.y0 + ly) * W + ts.x0
            for lx in range(ts.tw):
                k0 = base + lx * s
                plane[prow + lx] = min(store[k0 + o] for o in sub)


class NearestFilter(Filter):
    """Попавший сэмпл, ближайший к центру пикселя — значение НЕ усредняется (нормаль остаётся
    единичной, uv — существующей точкой); нет попавших — `clear` (им залито хранилище)."""
    name = "nearest"
    glob = "NEAREST"

    def resolve(self, el, store, vis, ts, fb):
        if ts.s == 1:
            return self._copy_rows(el, store, ts, fb)
        c = el.comps; order = ts.order
        plane = _fill_rows(fb, ts, el.name, el.typecode, el.clear, c)
        rng = range(c)
        s = ts.s; TW = ts.TW; W = fb.width
        for ly in range(ts.th):
            base = ly * s * TW
            prow = (ts.y0 + ly) * W + ts.x0
            for lx in range(ts.tw):
                k0 = base + lx * s
                for o in order:
                    k = k0 + o
                    if vis[k] >= 0:
                        b = (prow + lx) * c; sb = k * c
                        for q in rng:
                            plane[b + q] = store[sb + q]
                        break


class TopNFilter(Filter):
    """Гистограмма id попавших сэмплов (вес 1/s² каждому), N старших — id НЕ усредняются;
    Σ весов = покрытие. Пустой слот — `ID_NONE` с весом 0."""
    name = "topn"
    glob = "TOP"

    def planes(self, el, npx):
        return [(el.name + "#id", "q", TOPN * npx, (ID_NONE,)),
                (el.name + "#w", "f", TOPN * npx, (0.0,))]

    def store_typecode(self, el):
        return "q"

    def resolve(self, el, store, vis, ts, fb):
        ids = _fill_rows(fb, ts, el.name + "#id", "q", (ID_NONE,), TOPN)
        ws = _fill_rows(fb, ts, el.name + "#w", "f", (0.0,), TOPN)
        sub = ts.sub
        w1 = 1.0 / len(sub)
        s = ts.s; TW = ts.TW; W = fb.width
        for ly in range(ts.th):
            base = ly * s * TW
            prow = (ts.y0 + ly) * W + ts.x0
            for lx in range(ts.tw):
                k0 = base + lx * s
                hist = None
                for o in sub:
                    k = k0 + o
                    if vis[k] >= 0:
                        if hist is None:
                            hist = {}
                        v = store[k]
                        hist[v] = hist.get(v, 0) + 1
                if hist is not None:
                    _write_topn(ids, ws, prow + lx, hist, w1)

    def value(self, el, planes, i):
        ids = planes[el.name + "#id"]; ws = planes[el.name + "#w"]
        b = i * TOPN
        return [(ids[b + q], ws[b + q]) for q in range(TOPN) if ws[b + q] > 0.0]

    def gather(self, el, srcs, dst, i, src=None):
        """Слияние гистограмм источников: вес id = Σ вес источника × его доля (покрытие сохраняется)."""
        if not srcs:
            return
        name = src or el.name
        tot = 0.0
        for _pl, _j, w in srcs:
            tot += w
        hist = {}
        for pl, j, w in srcs:
            ids = pl[name + "#id"]; ws = pl[name + "#w"]
            b = j * TOPN
            for q in range(TOPN):
                wq = ws[b + q]
                if wq > 0.0:
                    k = ids[b + q]
                    hist[k] = hist.get(k, 0.0) + wq * w / tot
        _write_topn(dst[el.name + "#id"], dst[el.name + "#w"], i, hist, 1.0)


def _write_topn(ids, ws, pix, hist, w1):
    """Записать top-N гистограммы {id: счёт} в слоты пикселя (порядок: больший счёт, затем
    первое появление — словарь хранит порядок вставки, сортировка устойчива)."""
    b = pix * TOPN
    top = sorted(hist.items(), key=lambda kv: -kv[1])[:TOPN]
    for q in range(TOPN):
        if q < len(top):
            ids[b + q] = top[q][0]; ws[b + q] = top[q][1] * w1
        else:
            ids[b + q] = ID_NONE; ws[b + q] = 0.0


MEAN = MeanFilter()
MIN = MinFilter()
NEAREST = NearestFilter()
TOP = TopNFilter()


# ─────────────────────────────────────────────────────────────────────────────
# ИСТОЧНИКИ
# ─────────────────────────────────────────────────────────────────────────────

class Source:
    """Откуда значение сэмпла. `needs_hit` — нужна запись попадания в точке сэмпла; `slots` —
    какие слоты вектора света материала читает; `derived` — значение выводится после сведения
    из другого элемента (не копится по сэмплам). `light_kind` — имя возможности интегратора
    (None — источник не от интегратора, его даёт любая запись попадания)."""
    needs_hit = False
    slots = ()
    derived = False
    light_kind = None

    def writer(self, el, ctx):
        """Пишущая функция `(store, b, sc)` — значение сэмпла в store[b : b + comps]."""
        raise AbstractMethodError()

    def miss_writer(self, el, ctx):
        """Пишущая функция ПРОМАХА `(store, b, ms)` (АРХ §22.6: `ms.bg` — фон display RGBA или
        None, `ms.env` — яркость видимого окружения RGB или None, `ms.explicit_bg` — фон задан
        явно) — или None: промах несёт `clear` элемента (хранилище им залито)."""
        return None

    def matte_writer(self, el, ctx):
        """Пишущая функция сэмпла на Matte/Shadow-фрагменте (АРХ_РЕНДЕРЕРЫ §6а.1) `(store, b, sc)`:
        промах в этой точке уже записан (фон/окружение — в store), `sc.vec` — вектор matte
        (блики, доля тени), `sc.res` — выходы материала. None — как попадание (элементы данных)."""
        return None


class _Depth(Source):
    def writer(self, el, ctx):
        def put(store, b, sc):
            store[b] = sc.depth
        return put


class _Distance(Source):
    needs_hit = True

    def writer(self, el, ctx):
        cx, cy, cz = ctx.cam

        def put(store, b, sc):
            hit = sc.hit
            dx = hit.px - cx; dy = hit.py - cy; dz = hit.pz - cz
            store[b] = math.sqrt(dx * dx + dy * dy + dz * dz)
        return put


class _Position(Source):
    needs_hit = True

    def writer(self, el, ctx):
        def put(store, b, sc):
            hit = sc.hit
            store[b] = hit.px; store[b + 1] = hit.py; store[b + 2] = hit.pz
        return put


class _Normal(Source):
    """Нормаль, развёрнутая к зрителю. Затеняющая (`geometric=False`): при частоте flat —
    геометрическая (так затенение её и видит); геометрическая — всегда."""
    needs_hit = True

    def __init__(self, geometric):
        self.geometric = geometric

    def writer(self, el, ctx):
        cx, cy, cz = ctx.cam
        geo = self.geometric or ctx.freq == "flat"

        def put(store, b, sc):
            hit = sc.hit
            if geo:
                nx = hit.gx; ny = hit.gy; nz = hit.gz
            else:
                nx = hit.nx; ny = hit.ny; nz = hit.nz
            if nx * (cx - hit.px) + ny * (cy - hit.py) + nz * (cz - hit.pz) < 0.0:
                nx = -nx; ny = -ny; nz = -nz
            store[b] = nx; store[b + 1] = ny; store[b + 2] = nz
        return put


class _TriArray(Source):
    """Значение — из массива пакета по треугольнику (грань пакета, узел, материал)."""

    def __init__(self, attr):
        self.attr = attr

    def writer(self, el, ctx):
        arr = getattr(ctx.pkg, self.attr)

        def put(store, b, sc):
            store[b] = arr[sc.tri]
        return put


class _Const(Source):
    def __init__(self, v):
        self.v = v

    def writer(self, el, ctx):
        v = self.v

        def put(store, b, sc):
            store[b] = v
        return put


class _VertexKey(Source):
    """Ключ вершин, интерполированный барицентриками сэмпла."""
    needs_hit = True

    def __init__(self, key):
        self.key = key

    def writer(self, el, ctx):
        key = self.key; c = el.comps

        def put(store, b, sc):
            v, ok = sc.hit.attr("vertex", key)
            if not ok:
                sc.hit.note_missing("vertex", key)
                for q in range(c):
                    store[b + q] = 0.0
            elif c == 1:
                store[b] = v
            else:
                for q in range(c):
                    store[b + q] = v[q]
        return put


class _Slot(Source):
    """Слот вектора света, который интегратор считает в точке оценки материала (§10.3, §10.4а)."""

    def __init__(self, slot, light_kind=None):
        self.slots = (slot,)
        self.slot = slot
        self.light_kind = light_kind if light_kind is not None else slot

    def writer(self, el, ctx):
        off = ctx.layout.offset(self.slot); c = el.comps

        def put(store, b, sc):
            v = sc.vec
            for q in range(c):
                store[b + q] = v[off + q]
        return put

    def matte_writer(self, el, ctx):
        """Matte (АРХ_РЕНДЕРЕРЫ §6а.1): окружение за matte — то, что промах записал, гасится долей
        тени a; beauty = окружение + цвет тени·a + блики; alpha — альфа кадра matte."""
        lay = ctx.layout
        oa = lay.offset("alpha")
        if self.slot == "alpha":
            def put(store, b, sc):
                store[b] = _matte_alpha(sc, sc.vec[oa], 0.0)
            return put
        if self.slot not in ("beauty", "environment"):
            return None
        oe = lay.offset("environment") if "environment" in lay.offsets else None
        beauty = self.slot == "beauty"
        ob = lay.offset("beauty")

        def put(store, b, sc):
            v = sc.vec
            a = v[oa]
            sc_ = sc.res.matte_shadow_color
            for q in range(3):
                e = store[b + q] * (1.0 - a)
                if beauty:
                    store[b + q] = e + sc_[q] * a + v[ob + q]   # vec.beauty = блики (прямые + окружения)
                else:
                    store[b + q] = e + (v[oe + q] if oe is not None else 0.0)
        return put

    def miss_writer(self, el, ctx):
        """Видимое окружение — яркость промаха в `beauty` и `environment` (scene-referred)."""
        if self.slot not in ("beauty", "environment"):
            return None

        def put(store, b, ms):
            e = ms.env
            if e is not None:
                store[b] = e[0]; store[b + 1] = e[1]; store[b + 2] = e[2]
        return put


def _zero_writer(c):
    """Пишущая функция «ноль» на c компонент (сэмпл не относится к элементу)."""
    def put(store, b, sc):
        for q in range(c):
            store[b + q] = 0.0
    return put


class _Surface(_Slot):
    """Сценовая яркость ТОЛЬКО попаданий (АРХ_ПОСТПРОЦЕСС §1.2): промах и Matte-сэмпл — ноль;
    `square` — второй момент (квадрат по каналам) для дисперсии шумодава."""

    def __init__(self, square=False):
        _Slot.__init__(self, "beauty")
        self.square = square

    def writer(self, el, ctx):
        if not self.square:
            return _Slot.writer(self, el, ctx)
        off = ctx.layout.offset("beauty")

        def put(store, b, sc):
            v = sc.vec
            store[b] = v[off] * v[off]; store[b + 1] = v[off + 1] * v[off + 1]
            store[b + 2] = v[off + 2] * v[off + 2]
        return put

    def matte_writer(self, el, ctx):
        return _zero_writer(el.comps)

    def miss_writer(self, el, ctx):
        return None


class _SurfaceCover(_Const):
    """Доля сэмплов-попаданий без Matte (АРХ_ПОСТПРОЦЕСС §1.2)."""

    def __init__(self):
        _Const.__init__(self, 1.0)

    def matte_writer(self, el, ctx):
        return _zero_writer(1)


def _matte_alpha(sc, a, glow):
    """Альфа кадра matte (АРХ_РЕНДЕРЕРЫ §6а.1): непрозрачная — 1; иначе max(доля тени / фона a,
    яркость добавки бликов), не больше 1."""
    if sc.res.matte_opaque_alpha:
        return 1.0
    return min(1.0, max(a, glow))


class _Color(Source):
    """Прежний кадр: яркость сэмпла → (ч/б) → экспозиция и тонмап; альфа — opacity (§10.4а п.3).
    `display` — отображение запроса (экспозиция, тонмап, ч/б): объявление `color` несёт его звеньям
    графа (пересвод `Display(output="color")`, АРХ_ПОСТПРОЦЕСС §1.2) — и в воркере."""
    slots = ("beauty", "alpha")
    light_kind = "beauty"

    def __init__(self, display=None):
        self.display = display

    def writer(self, el, ctx):
        ob = ctx.layout.offset("beauty"); oa = ctx.layout.offset("alpha")
        ex = ctx.exposure; mode = ctx.tonemap; luma = ctx.luma

        def put(store, b, sc):
            v = sc.vec
            r = v[ob]; g = v[ob + 1]; bl = v[ob + 2]
            if luma:
                r = g = bl = luminance(r, g, bl)
            r, g, bl = display_rgb(r, g, bl, ex, mode)
            store[b] = r; store[b + 1] = g; store[b + 2] = bl; store[b + 3] = v[oa]
        return put

    def matte_writer(self, el, ctx):
        """Matte (АРХ_РЕНДЕРЕРЫ §6а.1): цвет тени с альфой a ПОВЕРХ записанного промахом фона
        («over», прямая альфа), затем блики — добавкой (display), альфа ≥ яркости добавки;
        непрозрачная альфа — 1."""
        ob = ctx.layout.offset("beauty"); oa = ctx.layout.offset("alpha")
        ex = ctx.exposure; mode = ctx.tonemap; luma = ctx.luma

        def put(store, b, sc):
            v = sc.vec
            res = sc.res
            a = v[oa]
            r0 = store[b]; g0 = store[b + 1]; b0 = store[b + 2]; a0 = store[b + 3]
            if a > 0.0:
                s_ = res.matte_shadow_color
                ao = a + a0 * (1.0 - a)
                k = a0 * (1.0 - a)
                r0 = (s_[0] * a + r0 * k) / ao; g0 = (s_[1] * a + g0 * k) / ao; b0 = (s_[2] * a + b0 * k) / ao
                a0 = ao
            rr = v[ob]; rg = v[ob + 1]; rb = v[ob + 2]
            if rr != 0.0 or rg != 0.0 or rb != 0.0:
                if luma:
                    rr = rg = rb = luminance(rr, rg, rb)
                rr, rg, rb = display_rgb(rr, rg, rb, ex, mode)
                an = _matte_alpha(sc, a0, luminance(rr, rg, rb))
                if an > 0.0:
                    r0 = (r0 * a0 + rr) / an; g0 = (g0 * a0 + rg) / an; b0 = (b0 * a0 + rb) / an
                a0 = an
            elif res.matte_opaque_alpha:
                a0 = 1.0
            store[b] = r0; store[b + 1] = g0; store[b + 2] = b0; store[b + 3] = a0
        return put

    def miss_writer(self, el, ctx):
        """Промах: фон-поле (display, как есть) или — если фона не задано вовсе — видимое
        окружение тем же отображением, что попадания (экспозиция, тонмап, ч/б), непрозрачное
        (АРХ §22.6). Явный фон-константа живёт в `clear` и окружением не перекрывается."""
        ex = ctx.exposure; mode = ctx.tonemap; luma = ctx.luma

        def put(store, b, ms):
            bg = ms.bg
            if bg is not None:
                store[b] = bg[0]; store[b + 1] = bg[1]; store[b + 2] = bg[2]; store[b + 3] = bg[3]
                return
            e = ms.env
            if e is not None and not ms.explicit_bg:   # явный фон (и константа) выигрывает
                r, g, bl = e
                if luma:
                    r = g = bl = luminance(r, g, bl)
                r, g, bl = display_rgb(r, g, bl, ex, mode)
                store[b] = r; store[b + 1] = g; store[b + 2] = bl; store[b + 3] = 1.0
        return put


class _AO(Source):
    """Доля открытой полусферы в точке сэмпла (АРХ_ПОСТПРОЦЕСС §5): лучами по BVH пакета (`pkg.ao` —
    `render.trace.AOTest`, ставит рендерер), нормали — к зрителю, зерно — сэмпла (`sc.seed`)."""
    needs_hit = True

    def writer(self, el, ctx):
        pkg = ctx.pkg
        test = pkg.ao
        if test is None:
            raise UnsupportedError("ao: рендерер не подготовил лучи AO (pkg.ao)")

        def put(store, b, sc):
            hit = sc.hit
            t = pkg.to_camera(hit.px, hit.py, hit.pz)
            gx = hit.gx; gy = hit.gy; gz = hit.gz
            if gx * t[0] + gy * t[1] + gz * t[2] < 0.0:
                gx = -gx; gy = -gy; gz = -gz
            nx = hit.nx; ny = hit.ny; nz = hit.nz
            if nx * gx + ny * gy + nz * gz < 0.0:
                nx = -nx; ny = -ny; nz = -nz
            store[b] = test.open_fraction(hit.px, hit.py, hit.pz, gx, gy, gz, nx, ny, nz, sc.seed)
        return put


class _Backdrop(_Color):
    """Отображённый RGBA ТОЛЬКО промахов и Matte-сэмплов (АРХ_ПОСТПРОЦЕСС §1.2): попадание — ноль,
    промах и ловец — как у кадра."""

    def writer(self, el, ctx):
        return _zero_writer(4)


class _Passive(Source):
    """Буфер без пишущей функции на сэмпл: хранилище залито `clear`, в него рисуют оверлеи
    (слои `overlay.<имя>`, `color` при проходе только глубины), сводится как обычно."""

    def writer(self, el, ctx):
        return None


class _FaceKey(Source):
    """`face.<ключ>` — НЕ копится по сэмплам: выводится из top-N элемента `face` поиском в
    таблицах граней (веса те же). Целый ключ — top-N значений (равные значения сливаются),
    числовой — взвешенное среднее с `clear` на непокрытой доле (§10.2, §10.4а п.4)."""
    derived = True

    def __init__(self, key):
        self.key = key


# ─────────────────────────────────────────────────────────────────────────────
# ОБЪЯВЛЕНИЕ И РЕЕСТР
# ─────────────────────────────────────────────────────────────────────────────

class Element:
    """Объявление элемента (АРХ §10.1). Неизменяемо по смыслу: подмена `clear` — `with_clear`."""
    __slots__ = ("name", "typecode", "comps", "filter", "clear", "referred", "source")

    def __init__(self, name, typecode, comps, filt, clear, referred, source):
        self.name = name; self.typecode = typecode; self.comps = comps
        self.filter = filt; self.clear = tuple(clear); self.referred = referred
        self.source = source

    def with_clear(self, clear):
        return Element(self.name, self.typecode, self.comps, self.filter, clear, self.referred,
                       self.source)

    def planes(self, npx):
        return self.filter.planes(self, npx)

    def __repr__(self):
        return "Element(%r, %s×%d, %s, %s)" % (self.name, self.typecode, self.comps,
                                               self.filter.name, self.referred)


_Z3 = (0.0, 0.0, 0.0)
_FIXED = {e.name: e for e in (
    Element("depth", "f", 1, MIN, (_INF,), "data", _Depth()),
    Element("distance", "f", 1, MIN, (_INF,), "data", _Distance()),
    Element("position", "f", 3, NEAREST, _Z3, "data", _Position()),
    Element("normal", "f", 3, NEAREST, _Z3, "data", _Normal(False)),
    Element("normal.geometric", "f", 3, NEAREST, _Z3, "data", _Normal(True)),
    Element("face", "q", 1, TOP, (ID_NONE,), "data", _TriArray("tri_face")),
    Element("object", "q", 1, TOP, (ID_NONE,), "data", _TriArray("tri_node")),
    Element("material", "q", 1, TOP, (ID_NONE,), "data", _TriArray("tri_mat")),
    Element("coverage", "f", 1, MEAN, (0.0,), "data", _Const(1.0)),
    Element("alpha", "f", 1, MEAN, (0.0,), "data", _Slot("alpha")),
    Element("albedo", "f", 3, MEAN, _Z3, "data", _Slot("albedo")),
    Element("emission", "f", 3, MEAN, _Z3, "scene", _Slot("emission")),
    Element("beauty", "f", 3, MEAN, _Z3, "scene", _Slot("beauty")),
    # пересвод сцены в отображение (АРХ_ПОСТПРОЦЕСС §1.2) и дисперсия шумодава (§4.2)
    Element("beauty.surface", "f", 3, MEAN, _Z3, "scene", _Surface()),
    Element("beauty.surface.m2", "f", 3, MEAN, _Z3, "scene", _Surface(square=True)),
    Element("backdrop", "f", 4, MEAN, (0.0, 0.0, 0.0, 0.0), "display", _Backdrop()),
    Element("coverage.surface", "f", 1, MEAN, (0.0,), "data", _SurfaceCover()),
    Element("ao", "f", 1, MEAN, (1.0,), "data", _AO()),
    Element("color", "f", 4, MEAN, (0.0, 0.0, 0.0, 0.0), "display", _Color()),
    Element("diffuse.direct", "f", 3, MEAN, _Z3, "scene", _Slot("diffuse")),
    Element("specular.direct", "f", 3, MEAN, _Z3, "scene", _Slot("specular")),
    Element("environment", "f", 3, MEAN, _Z3, "scene", _Slot("environment")),
    # объявлены, но их даёт только интегратор переноса (подсистемы «свет и камеры», «рендереры»)
    Element("shadow", "f", 1, MEAN, (0.0,), "data", _Slot("shadow")),
    Element("matte.shadow", "f", 1, MEAN, (0.0,), "data", _Slot("matte.shadow", "shadow")),
    Element("diffuse.indirect", "f", 3, MEAN, _Z3, "scene", _Slot("diffuse.indirect")),
    Element("specular.indirect", "f", 3, MEAN, _Z3, "scene", _Slot("specular.indirect")),
    Element("transmission", "f", 3, MEAN, _Z3, "scene", _Slot("transmission")),
)}

#: стандартные ключи граней и вершин (АРХ §3.3): (компоненты, код) — тип, известный без сцены
STANDARD_COLUMNS = {
    "face": {"debug_id": (1, "q"), "material_id": (1, "I"), "debug_color": (3, "f"),
             "name": (1, None), "surface": (1, None),
             # уровни разметки (ТЗ_MVP М3): поверхность (по грани-основателю) и узел — id кадра и цвет
             "surface_id": (1, "q"), "surface_color": (3, "f"), "node_id": (1, "q"), "node_color": (3, "f")},
    "vertex": {"normal": (3, "f"), "uv": (2, "f"), "uv.natural": (2, "f"), "uv.metric": (2, "f"),
               "color": (3, "f")},
}


def fixed_names():
    """Имена фиксированных элементов (семейства — `face.`, `vertex.`, `light.` — сверх них)."""
    return tuple(_FIXED)


def _column_type(table, key, columns):
    cols = (columns or {}).get(table) or {}
    t = cols.get(key)
    if t is None:
        t = STANDARD_COLUMNS[table].get(key)
    return t


def element(name, columns=None, lights=None):
    """
    Объявление элемента по имени. `columns` — {"face"|"vertex": {ключ: (компоненты, код|None)}}
    из пакета рендера (тип ключа сцены); без него — стандартные ключи. `lights` — имена
    источников пакета (для `light.<имя>`); без него имя источника не проверяется.
    Неизвестное или некладущееся в буфер → UnsupportedError с причиной.
    """
    el = _FIXED.get(name)
    if el is not None:
        return el
    if name.startswith("face."):
        key = name[5:]
        t = _column_type("face", key, columns)
        if t is None:
            raise UnsupportedError("%s: у граней нет ключа %r" % (name, key))
        comps, tc = t
        if tc is None:
            raise UnsupportedError("%s: ключ — не число (строки не кладутся в буфер — они в "
                                   "манифесте граней)" % name)
        if tc in _INT_TC:
            if comps != 1:
                raise UnsupportedError("%s: целый ключ из %d компонент — не id" % (name, comps))
            return Element(name, "q", 1, TOP, (ID_NONE,), "data", _FaceKey(key))
        return Element(name, "f", comps, MEAN, (0.0,) * comps, "data", _FaceKey(key))
    if name.startswith("vertex."):
        key = name[7:]
        t = _column_type("vertex", key, columns)
        if t is None:
            raise UnsupportedError("%s: у вершин нет ключа %r" % (name, key))
        comps, tc = t
        if tc is None:
            raise UnsupportedError("%s: ключ — не число" % name)
        return Element(name, "f", comps, NEAREST, (0.0,) * comps, "data", _VertexKey(key))
    if name.startswith("overlay."):
        return Element(name, "f", 4, MEAN, (0.0, 0.0, 0.0, 0.0), "display", _Passive())
    if name.startswith("light."):
        lname = name[6:]
        if lights is not None and lname not in lights:
            raise UnsupportedError("%s: в сцене нет источника %r (есть: %s)"
                                   % (name, lname, ", ".join(lights) or "—"))
        return Element(name, "f", 3, MEAN, _Z3, "scene", _Slot(name, light_kind="light"))
    raise UnsupportedError("элемент %r неизвестен (фиксированные: %s; семейства: face.<ключ>, "
                           "vertex.<ключ>, light.<имя>, overlay.<слой>)" % (name, ", ".join(_FIXED)))


#: элементы, которых растровый интегратор (сканлайн, рейкаст) не даёт, и почему (АРХ §10.3)
RASTER_UNSUPPORTED = {
    "diffuse.indirect": "непрямой свет считают трассировщики путей (подсистема «рендереры»)",
    "specular.indirect": "непрямой свет считают трассировщики путей (подсистема «рендереры»)",
    "transmission": "пропускание и преломление — трассировщики со средами (подсистема «рендереры»)",
}


def raster_support(name, columns=None, lights=None, path=False):
    """Ответ растрового конвейера на элемент: ("exact", "") или ("unsupported", причина). `path` —
    интегратор пути (АРХ_РЕНДЕРЕРЫ §2.1): непрямой свет и пропускание он даёт."""
    try:
        el = element(name, columns, lights)
    except UnsupportedError as e:
        return "unsupported", str(e)
    why = None if path else RASTER_UNSUPPORTED.get(el.name)
    return ("unsupported", why) if why else ("exact", "")


@armed(size_of=lambda names, *a, **k: len(names), bytes_per=64)
def check_request(names, columns=None, lights=None, path=False):
    """Все неподдержанные элементы запроса — ОДНИМ исключением с перечнем, до работы рендера.
    Существо — ключевым словом `h=` (длина списка имён — вход вызывающего)."""
    bad = []
    for n in names:
        st, why = raster_support(n, columns, lights, path)
        if st == "unsupported":
            bad.append("%s — %s" % (n, why))
    if bad:
        raise UnsupportedError("элементы не поддержаны растровым рендером: " + "; ".join(bad))


# ─────────────────────────────────────────────────────────────────────────────
# ВЕКТОР СВЕТА: раскладка слотов, которые нужны запрошенным элементам
# ─────────────────────────────────────────────────────────────────────────────

#: слоты интегратора: имя → (код раскладки, ширина)
_SLOT_KIND = {"beauty": (0, 3), "diffuse": (1, 3), "specular": (2, 3), "environment": (3, 3),
              "emission": (4, 3), "alpha": (5, 1), "albedo": (6, 3), "shadow": (7, 1),
              "matte.shadow": (8, 1), "diffuse.indirect": (9, 3), "specular.indirect": (10, 3),
              "transmission": (11, 3)}
#: код раскладки первой лампы (`light.<имя>` — _LIGHT0 + номер лампы)
_LIGHT0 = 12
#: нулевые части пути (непрямой диффуз, непрямой глянец, пропускание — 9 чисел) у растра
_Z9 = (0.0,) * 9


def _pack_beauty_alpha(dr, dg, db, sr, sg, sb, er, eg, eb, mr, mg, mb, a, alb, per, sh, mt=0.0, ix=_Z9):
    """Упаковщик раскладки beauty + alpha растра (кадр `color`) — самый частый."""
    return (dr + sr + er + mr, dg + sg + eg + mg, db + sb + eb + mb, a)


def _pack_beauty_alpha_path(dr, dg, db, sr, sg, sb, er, eg, eb, mr, mg, mb, a, alb, per, sh, mt=0.0, ix=_Z9):
    """То же у интегратора пути: beauty с непрямым светом и пропусканием."""
    return (dr + sr + er + mr + ix[0] + ix[3] + ix[6], dg + sg + eg + mg + ix[1] + ix[4] + ix[7],
            db + sb + eb + mb + ix[2] + ix[5] + ix[8], a)


def _make_pack(plan, path):
    """Упаковщик раскладки `plan` (коды `_SLOT_KIND`, лампы — `_LIGHT0 + номер`): замыкание, выражения
    слотов — те же, что `SlotLayout._EXPR` / `_BEAUTY_PATH`."""
    plan = tuple(plan)

    def pack(dr, dg, db, sr, sg, sb, er, eg, eb, mr, mg, mb, a, alb, per, sh, mt=0.0, ix=_Z9):
        out = []
        for code in plan:
            if code >= _LIGHT0:
                q = per[code - _LIGHT0]
                out += (q[0], q[1], q[2])
            elif code == 0:
                if path:
                    out += (dr + sr + er + mr + ix[0] + ix[3] + ix[6], dg + sg + eg + mg + ix[1] + ix[4] + ix[7],
                            db + sb + eb + mb + ix[2] + ix[5] + ix[8])
                else:
                    out += (dr + sr + er + mr, dg + sg + eg + mg, db + sb + eb + mb)
            elif code == 1:
                out += (dr, dg, db)
            elif code == 2:
                out += (sr, sg, sb)
            elif code == 3:
                out += (er, eg, eb)
            elif code == 4:
                out += (mr, mg, mb)
            elif code == 5:
                out.append(a)
            elif code == 6:
                out += (alb[0], alb[1], alb[2])
            elif code == 7:
                out.append(sh)
            elif code == 8:
                out.append(mt)
            elif code == 9:
                out += (ix[0], ix[1], ix[2])
            elif code == 10:
                out += (ix[3], ix[4], ix[5])
            else:
                out += (ix[6], ix[7], ix[8])
        return tuple(out)
    return pack


class SlotLayout:
    """Какие величины точки оценки материала нужны запрошенным элементам и где они лежат в
    векторе. Интегратор считает части всегда (одно определение); раскладка лишь выбирает, что
    сохранить, — поэтому вектор `color`-рендера короткий (beauty + alpha), как прежде.

    `pack` — упаковщик под раскладку (вызывается на каждую точку оценки — самый горячий вызов
    затенения после лепестков: частый случай — рукописная функция, прочее — замыкание `_make_pack`).
    Собирается в каждом процессе заново (в задание не сериализуется). `path` — раскладка интегратора пути
    (АРХ_РЕНДЕРЕРЫ §2.1): `beauty` включает непрямой свет и пропускание (аргумент `ix`); у растра
    выражения прежние бит-в-бит."""
    __slots__ = ("slots", "offsets", "plan", "size", "light_index", "want_albedo", "want_lights",
                 "pack", "path")

    #: выражения слотов над аргументами упаковщика
    _EXPR = {0: ("dr + sr + er + mr", "dg + sg + eg + mg", "db + sb + eb + mb"),
             1: ("dr", "dg", "db"), 2: ("sr", "sg", "sb"), 3: ("er", "eg", "eb"),
             4: ("mr", "mg", "mb"), 5: ("a",), 6: ("alb[0]", "alb[1]", "alb[2]"), 7: ("sh",), 8: ("mt",),
             9: ("ix[0]", "ix[1]", "ix[2]"), 10: ("ix[3]", "ix[4]", "ix[5]"), 11: ("ix[6]", "ix[7]", "ix[8]")}
    _BEAUTY_PATH = ("dr + sr + er + mr + ix[0] + ix[3] + ix[6]", "dg + sg + eg + mg + ix[1] + ix[4] + ix[7]",
                    "db + sb + eb + mb + ix[2] + ix[5] + ix[8]")

    def __init__(self, slots, light_names, path=False):
        self.path = bool(path)
        self.slots = []
        self.offsets = {}
        plan = []
        off = 0
        light_index = {n: i for i, n in enumerate(light_names)}
        for s in slots:
            if s in self.offsets:
                continue
            if s.startswith("light."):
                code, width = _LIGHT0 + light_index[s[6:]], 3
            else:
                code, width = _SLOT_KIND[s]
            self.offsets[s] = off
            self.slots.append(s)
            plan.append(code)
            off += width
        self.plan = tuple(plan)
        self.size = off
        self.light_index = light_index
        self.want_albedo = "albedo" in self.offsets
        self.want_lights = any(c >= _LIGHT0 for c in plan)
        self._build()

    def _build(self):
        """Упаковщик под раскладку — БЕЗ сборки текстом (exec в библиотеке запрещён, ТЗ_ВОЗМОЖНОСТИ):
        частый случай (beauty + alpha) — рукописная функция, прочее — замыкание над планом; выражения
        слотов — ровно `_EXPR`/`_BEAUTY_PATH` в том же порядке сложения (бит-в-бит, гейт
        `test_no_exec`)."""
        if self.plan == (0, 5):
            self.pack = _pack_beauty_alpha_path if self.path else _pack_beauty_alpha
            return
        self.pack = _make_pack(self.plan, self.path)

    # ⛔━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
    # ⛔ ПАРАЛЛЕЛЬ-СТРАЖ: pickle-slots {
    # ⛔ «НЕ ЛЕЗЬ СЮДА СВОИМИ ПОТНЫМИ РУЧОНКАМИ — НЕ ЛОМАЙ РАСПАРАЛЛЕЛИВАНИЕ, ЗДЕСЬ ВСЁ
    # ⛔ СДЕЛАНО ПО УМУ.» Почему так и почему нельзя иначе — ПАРАЛЛЕЛЬ_НЕ_ЛОМАТЬ.md §5 `pickle-slots`.
    # ⛔ Любая правка ниже валит стенд (tools/check_parallel_guard.py), пока не принята явно:
    # ⛔ --accept pickle-slots --why "почему параллель цела".
    # ⛔━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
    def __getstate__(self):
        return {k: getattr(self, k) for k in self.__slots__ if k != "pack"}

    def __setstate__(self, st):
        for k, v in st.items():
            setattr(self, k, v)
        self._build()
    # ⛔ ПАРАЛЛЕЛЬ-СТРАЖ: pickle-slots }

    def offset(self, slot):
        return self.offsets[slot]


# ─────────────────────────────────────────────────────────────────────────────
# ЗАПРОС: элементы кадра, раскладка, плоскости
# ─────────────────────────────────────────────────────────────────────────────

class _WriterCtx:
    __slots__ = ("pkg", "cam", "layout", "freq", "exposure", "tonemap", "luma")


class Request:
    """
    Запрошенные элементы одного рендера, разрешённые против пакета (типы ключей, имена
    источников). Picklable — уходит воркерам в задании; пишущие функции строятся лениво в каждом
    процессе (`writers`), в задание не сериализуются.
    """
    __slots__ = ("elements", "derived", "sampled", "layout", "need_hit", "need_material",
                 "exposure", "tonemap", "luma", "freq", "_writers")

    def __init__(self, names, pkg, background=(0.0, 0.0, 0.0, 0.0), exposure=1.0,
                 tonemap="neutral", luma=False, freq="phong", h=None, passive=()):
        """`passive` — элементы без записи на сэмпл (их хранилище несёт только `clear` и то, что
        нарисуют оверлеи): `color` у прохода только глубины."""
        seen = []
        for n in names:
            if n not in seen:
                seen.append(n)
        path = bool(getattr(pkg, "path", False))      # интегратор пути (АРХ_РЕНДЕРЕРЫ §2.1)
        check_request(seen, pkg.columns, pkg.light_names, path, h=h)
        els = []
        for n in seen:
            el = element(n, pkg.columns, pkg.light_names)
            if n == "color":
                el = el.with_clear(tuple(background))
                # отображение запроса — в объявлении кадра (АРХ_ПОСТПРОЦЕСС §1.2)
                el = Element(el.name, el.typecode, el.comps, el.filter, el.clear, el.referred,
                             _Color((exposure, tonemap, luma)))
            elif n == "backdrop":
                el = el.with_clear(tuple(background))
            if n in passive:
                el = Element(el.name, el.typecode, el.comps, el.filter, el.clear, el.referred,
                             _Passive())
            els.append(el)
        # выводимые элементы опираются на сводимые: face.<ключ> — на face
        if any(e.source.derived for e in els) and "face" not in seen:
            els.append(_FIXED["face"])
        self.elements = els
        self.sampled = [e for e in els if not e.source.derived]
        self.derived = [e for e in els if e.source.derived]
        slots = [s for e in self.sampled for s in e.source.slots]
        if slots and any(cm.may_matte for cm in pkg.materials):
            slots.append("alpha")                      # доля тени matte — его пишущим (АРХ §6а.1)
        self.layout = SlotLayout(slots, pkg.light_names, path)
        self.need_hit = any(e.source.needs_hit for e in self.sampled)
        self.need_material = bool(slots)
        self.exposure = exposure; self.tonemap = tonemap; self.luma = luma; self.freq = freq
        self._writers = None

    # ⛔━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
    # ⛔ ПАРАЛЛЕЛЬ-СТРАЖ: pickle-request {
    # ⛔ «НЕ ЛЕЗЬ СЮДА СВОИМИ ПОТНЫМИ РУЧОНКАМИ — НЕ ЛОМАЙ РАСПАРАЛЛЕЛИВАНИЕ, ЗДЕСЬ ВСЁ
    # ⛔ СДЕЛАНО ПО УМУ.» Почему так и почему нельзя иначе — ПАРАЛЛЕЛЬ_НЕ_ЛОМАТЬ.md §5 `pickle-request`.
    # ⛔ Любая правка ниже валит стенд (tools/check_parallel_guard.py), пока не принята явно:
    # ⛔ --accept pickle-request --why "почему параллель цела".
    # ⛔━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
    def __getstate__(self):
        return {k: getattr(self, k) for k in self.__slots__ if k != "_writers"}

    def __setstate__(self, st):
        for k, v in st.items():
            setattr(self, k, v)
        self._writers = None
    # ⛔ ПАРАЛЛЕЛЬ-СТРАЖ: pickle-request }

    def names(self):
        return [e.name for e in self.elements]

    def planes(self, npx):
        out = []
        for e in self.elements:
            out.extend(e.planes(npx))
        return out

    def _build_writers(self, pkg):
        """Пишущие функции попаданий и промахов — строятся в КАЖДОМ процессе (замыкания в задание
        не сериализуются: оба списка живут в `_writers`)."""
        w = self._writers
        if w is None:
            ctx = _WriterCtx()
            ctx.pkg = pkg; ctx.cam = pkg.cam_pos; ctx.layout = self.layout; ctx.freq = self.freq
            ctx.exposure = self.exposure; ctx.tonemap = self.tonemap; ctx.luma = self.luma
            hw = [e.source.writer(e, ctx) for e in self.sampled]
            w = (hw, [e.source.miss_writer(e, ctx) for e in self.sampled],
                 [e.source.matte_writer(e, ctx) or h for e, h in zip(self.sampled, hw)])
            self._writers = w
        return w

    def writers(self, pkg):
        return self._build_writers(pkg)[0]

    def miss_writers(self, pkg):
        """Пишущие функции промахов (None у элементов, чей промах — `clear`), АРХ §22.6."""
        return self._build_writers(pkg)[1]

    def matte_writers(self, pkg):
        """Пишущие функции сэмплов на Matte/Shadow (АРХ_РЕНДЕРЕРЫ §6а.1): свои — у кадра и света,
        у элементов данных — те же, что у попаданий."""
        return self._build_writers(pkg)[2]


def local_face_id(pkg, ni, lf, cache):
    """ЛОКАЛЬНАЯ идентичность грани (АРХ §23.2): колонка `debug_id` геометрии, без неё — номер."""
    ck = (ni, lf, "local_id")
    v = cache.get(ck)
    if v is None:
        faces = pkg.nodes[ni].faces
        v = faces.value(lf, "debug_id") if "debug_id" in faces and lf < len(faces) else lf
        cache[ck] = v
    return v


def _frame_debug_id(pkg, ni, lf, cache):
    """Идентичность грани в КАДРЕ: локальная, солёная узлом — «имя узла#локальный id» (имена узлов
    пакета уникальны). Две копии тела в разных узлах — разные грани кадра (АРХ §23.2); без колонки
    локальный id = номер грани, и формула совпадает с прежним умолчанием бит-в-бит."""
    return frame_face_id(pkg.node_names[ni], local_face_id(pkg, ni, lf, cache))


def _default_debug_color(pkg, ni, lf, cache):
    """Палитра — от соли узла и ЛОКАЛЬНОГО id (`mesh.faceid.face_color_id`, ТЗ_ДИАГНОСТИКА Д4): та же
    формула, что у событий дельты и манифеста; пакет без солей (не сцена) — соль 0."""
    salts = getattr(pkg, "color_salts", None)
    return id_color(face_color_id(salts[ni] if salts else 0, local_face_id(pkg, ni, lf, cache)))


def _founder(pkg, ni, lf, cache):
    """Локальный id грани-основателя поверхности (`mesh.surfaces`); без колонки — сама грань."""
    ck = (ni, lf, "founder")
    v = cache.get(ck)
    if v is None:
        faces = pkg.nodes[ni].faces
        v = (faces.value(lf, FOUNDER_COLUMN) if FOUNDER_COLUMN in faces and lf < len(faces)
             else local_face_id(pkg, ni, lf, cache))
        cache[ck] = v
    return v


def _salt(pkg, ni):
    salts = getattr(pkg, "color_salts", None)
    return salts[ni] if salts else 0


def _frame_surface_id(pkg, ni, lf, cache):
    """Поверхность в КАДРЕ = id кадра её грани-основателя: манифест и подпись берут сведения о
    поверхности у основателя (имя, цвет) — одно пространство имён с гранями (ТЗ_MVP М3)."""
    return frame_face_id(pkg.node_names[ni], _founder(pkg, ni, lf, cache))


def _surface_color(pkg, ni, lf, cache):
    """Цвет поверхности = цвет её грани-основателя (та же палитра, та же соль узла)."""
    return id_color(face_color_id(_salt(pkg, ni), _founder(pkg, ni, lf, cache)))


def _frame_node_id(pkg, ni, lf, cache):
    """Узел в кадре (уровень «деталь»): id по уникальному имени узла пакета."""
    return stable_id("узел:%s" % pkg.node_names[ni])


def _node_color(pkg, ni, lf, cache):
    """Цвет детали: по постоянной соли узла (ТЗ_ДИАГНОСТИКА Д4); вне сцены — по имени узла."""
    s = _salt(pkg, ni)
    return id_color(stable_id("цвет узла:%d" % s if s else "цвет узла:%s" % pkg.node_names[ni]))


#: умолчания ключей граней (АРХ §14.5 п.2): явная колонка выигрывает — кроме id кадра (`debug_id`,
#: `surface_id`, `node_id`): они ВСЕГДА солятся узлом (колонка — локальная идентичность, §23.2)
FACE_DEFAULTS = {"debug_id": _frame_debug_id, "debug_color": _default_debug_color,
                 "surface_id": _frame_surface_id, "surface_color": _surface_color,
                 "node_id": _frame_node_id, "node_color": _node_color}
_ALWAYS_DERIVED = ("debug_id", "surface_id", "node_id")


def face_value(pkg, ni, lf, key, cache):
    """Значение ключа грани `lf` узла `ni` пакета: колонка таблицы граней, иначе умолчание ключа,
    иначе None (`debug_id` — идентичность кадра, всегда из локальной). `cache` — словарь процесса
    (умолчания считаются хешем — один раз на грань)."""
    ck = (ni, lf, key)
    if ck in cache:
        return cache[ck]
    faces = pkg.nodes[ni].faces
    if key not in _ALWAYS_DERIVED and key in faces and lf < len(faces):
        v = faces.value(lf, key)
    else:
        f = FACE_DEFAULTS.get(key)
        v = f(pkg, ni, lf, cache) if f is not None else None
    cache[ck] = v
    return v


def resolve_derived(req, pkg, ts, fb, h):
    """`face.<ключ>` пикселей тайла из сведённого top-N `face` (АРХ §10.4а п.4): значение ключа
    грани — колонкой или умолчанием (`face_value`), веса — те же."""
    if not req.derived:
        return
    h.stress()
    h.stress_amount(ts.tw * ts.th * len(req.derived) * TOPN / 256.0)
    fids = fb.planes["face#id"]; fws = fb.planes["face#w"]
    base = pkg.face_base
    cache = {}
    for el in req.derived:
        key = el.source.key
        topn = el.filter is TOP
        if topn:
            ids = fb.planes[el.name + "#id"]; ws = fb.planes[el.name + "#w"]
        else:
            plane = fb.planes[el.name]
        c = el.comps; clear = el.clear
        for _k0, pix in ts.pixels(fb.width):
            b = pix * TOPN
            if topn:
                hist = {}
            else:
                acc = [0.0] * c; wsum = 0.0
            for q in range(TOPN):
                w = fws[b + q]
                if w <= 0.0:
                    continue
                f = fids[b + q]
                ni = _bisect.bisect_right(base, f) - 1
                v = face_value(pkg, ni, f - base[ni], key, cache)
                if v is None:
                    continue
                if topn:
                    hist[v] = hist.get(v, 0.0) + w
                else:
                    if c == 1:
                        acc[0] += w * v
                    else:
                        for i in range(c):
                            acc[i] += w * v[i]
                    wsum += w
            if topn:
                _write_topn(ids, ws, pix, hist, 1.0)
            else:
                pb = pix * c
                for i in range(c):
                    plane[pb + i] = acc[i] + (1.0 - wsum) * clear[i]


# ─────────────────────────────────────────────────────────────────────────────
# ВЫДАЧА ВЫЗЫВАЮЩЕМУ
# ─────────────────────────────────────────────────────────────────────────────

class ElementBuffer:
    """Готовый элемент кадра: объявление + его плоскости. `value(x, y)` — кортеж компонент (top-N
    — список (id, доля) с ненулевой долей); `data` — плоскость (кроме top-N); `ids`/`weights` —
    плоскости top-N; `tobytes()` — все плоскости подряд (сравнение бит-в-бит)."""
    __slots__ = ("element", "width", "height", "_planes")

    def __init__(self, el, width, height, planes):
        self.element = el; self.width = width; self.height = height
        self._planes = {n: planes[n] for n, _tc, _c, _f in el.planes(0)}

    @property
    def name(self):
        return self.element.name

    @property
    def data(self):
        if self.element.filter is TOP:
            raise MalformedError("%s — top-N: плоскости ids и weights" % self.name)
        return self._planes[self.element.name]

    @property
    def ids(self):
        return self._planes[self.element.name + "#id"]

    @property
    def weights(self):
        return self._planes[self.element.name + "#w"]

    def value(self, x, y):
        return self.element.filter.value(self.element, self._planes, y * self.width + x)

    def tobytes(self):
        return b"".join(p.tobytes() for p in self._planes.values())

    def to_rgba8(self, h=None):
        """→ bytes RGBA8 (sRGB) — посмотреть элемент глазами / `write_png(путь, буфер)` (ТЗ_MVP М5).
        Значения — линейные (как `color` кадра): кривая sRGB, отсечение 0…1, БЕЗ тонмапа (элемент сцены
        с яркостью > 1 — через постпроцесс). 1 компонента — серый, 2 — (x, y, 0), 3 — RGB, 4 — RGBA;
        top-N (`face`, `object`, `material`) — цвет идентичности ведущего id (`id_color`), пусто — прозрачно."""
        h = _builder_h(h)
        n = self.width * self.height
        h.stress()
        h.stress_amount(n / 2048.0)
        out = bytearray(4 * n)
        el = self.element
        if el.filter is TOP:
            for i in range(n):
                v = el.filter.value(el, self._planes, i)
                if v and v[0][0] != ID_NONE:
                    c = id_color(v[0][0])
                    j = 4 * i
                    out[j] = linear_to_srgb8(c[0]); out[j + 1] = linear_to_srgb8(c[1])
                    out[j + 2] = linear_to_srgb8(c[2]); out[j + 3] = 255
            return bytes(out)
        d = self._planes[el.name]
        k = el.comps
        for i in range(n):
            b = i * k
            j = 4 * i
            if k == 1:
                out[j] = out[j + 1] = out[j + 2] = linear_to_srgb8(d[b]); out[j + 3] = 255
                continue
            out[j] = linear_to_srgb8(d[b]); out[j + 1] = linear_to_srgb8(d[b + 1])
            out[j + 2] = linear_to_srgb8(d[b + 2]) if k >= 3 else 0
            a = d[b + 3] if k >= 4 else 1.0
            out[j + 3] = unit_to_byte(a)
        return bytes(out)
