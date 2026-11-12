# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""scene.primitives.text — модуль пакета micro3d (см. ARCHITECTURE.md)."""
import math

from ...core.errors import MalformedError
from ...core.limits import (_builder_h, _chk_seg)
from ...image.font import FAMILIES, VARIANTS, FontLibrary
from ...mesh.builders import (_merge_polymeshes, extrude)
from ...mesh.triangulate import (_point_in_polygon)
from .base import (GeneratedObject)

#: начертания: обычный, жирный, курсив, жирный курсив (шрифты — `image/font.py`, один модуль на либу)
FONT_VARIANTS = VARIANTS


# ─────────────────────────────────────────────────────────────────────────────
# ТЕКСТ (Этап 6). Глиф → контуры → выдавливание.
#
# Флаги гладкости берутся ИЗ ШРИФТА, а не размечаются руками и не угадываются по углу:
#   • внутренние точки разбитой кривой Безье гладкие ПО ПОСТРОЕНИЮ;
#   • узел между двумя сегментами гладкий ⟺ касательные КОЛЛИНЕАРНЫ.
# Это точный геометрический факт (SMOOTHING_micro3d.md §3), не эвристика.
# ─────────────────────────────────────────────────────────────────────────────

def _tan_start(seg):
    """Касательная в начале сегмента."""
    if seg[0] == "l":
        return (seg[2][0] - seg[1][0], seg[2][1] - seg[1][1])
    p, c1, c2, q = seg[1], seg[2], seg[3], seg[4]
    for a in (c1, c2, q):
        t = (a[0] - p[0], a[1] - p[1])
        if t[0]*t[0] + t[1]*t[1] > 1e-18:
            return t
    return (0.0, 0.0)


def _tan_end(seg):
    """Касательная в конце сегмента."""
    if seg[0] == "l":
        return (seg[2][0] - seg[1][0], seg[2][1] - seg[1][1])
    p, c1, c2, q = seg[1], seg[2], seg[3], seg[4]
    for a in (c2, c1, p):
        t = (q[0] - a[0], q[1] - a[1])
        if t[0]*t[0] + t[1]*t[1] > 1e-18:
            return t
    return (0.0, 0.0)


def _collinear(a, b, eps=1e-4):
    """Касательные сонаправлены → узел ГЛАДКИЙ. Иначе излом."""
    la = math.sqrt(a[0]*a[0] + a[1]*a[1]); lb = math.sqrt(b[0]*b[0] + b[1]*b[1])
    if la < 1e-12 or lb < 1e-12:
        return False
    cross = a[0]*b[1] - a[1]*b[0]
    dot = a[0]*b[0] + a[1]*b[1]
    return abs(cross) <= eps * la * lb and dot > 0.0


def _cubic(p, c1, c2, q, t):
    u = 1.0 - t
    a = u*u*u; b = 3.0*u*u*t; c = 3.0*u*t*t; d = t*t*t
    return (a*p[0] + b*c1[0] + c*c2[0] + d*q[0],
            a*p[1] + b*c1[1] + c*c2[1] + d*q[1])


def _glyph_contour(path, steps, h):
    """
    Контур глифа (`FontFace.contours`: "M", затем "L"/"C") → (точки 2D, флаги гладкости).
    Кривые Безье разбиваются на `steps`
    отрезков; их внутренние точки гладкие. Узлы между сегментами — по касательным.
    """
    hh = _builder_h(h)
    if len(path) < 2:
        return None
    start = (path[0][1], path[0][2])
    segs = []; cur = start
    for e in path[1:]:
        if e[0] == "L":
            q = (e[1], e[2])
            if abs(q[0]-cur[0]) > 1e-9 or abs(q[1]-cur[1]) > 1e-9:
                segs.append(("l", cur, q)); cur = q
        else:
            q = (e[5], e[6])
            segs.append(("c", cur, (e[1], e[2]), (e[3], e[4]), q)); cur = q
    if abs(cur[0]-start[0]) > 1e-9 or abs(cur[1]-start[1]) > 1e-9:
        segs.append(("l", cur, start))          # замыкание контура
    if len(segs) < 2:
        return None
    hh.stress()
    hh.stress_amount(len(segs)   * steps / 32.0)
    pts = []; flags = []
    n = len(segs)
    for k in range(n):
        s = segs[k]
        prev = segs[k - 1]
        node = s[1]
        smooth = _collinear(_tan_end(prev), _tan_start(s))
        pts.append(node); flags.append(smooth)
        if s[0] == "c":
            for j in range(1, steps):
                pts.append(_cubic(s[1], s[2], s[3], s[4], j / float(steps)))
                flags.append(True)               # внутри кривой — гладко по построению
    return pts, flags


def _group_contours(contours, h):
    """
    Разложить контуры глифа на группы (внешний, [дырки]) по вложенности.
    Чётная глубина вложения — внешний контур, нечётная — дырка ближайшего внешнего.
    («Ы» = два внешних, у одного дырка; «8» = один внешний, две дырки.)
    """
    hh = _builder_h(h)
    n = len(contours)
    # Реестр: n = число контуров глифа. Норма — единицы (Ы=3, 8=3); за ~1024 (10 бит)
    # абсурд. Плата ДО n² (попарная вложенность), иначе n·n станет bigint-бомбой.
    hh.bits_cost(n, 10)                              # разрядность ДО n² (§14)
    hh.stress()                                      # §1 пол + §2 упорство
    hh.stress_amount(n * n / 4.0)                    # §3 величина: попарно ~ n²
    inside = [[False] * n for _ in range(n)]
    for i in range(n):
        px, py = contours[i][0]
        for j in range(n):
            if i == j:
                continue
            inside[i][j] = _point_in_polygon(px, py, contours[j], range(len(contours[j])))
    depth = [sum(1 for j in range(n) if inside[i][j]) for i in range(n)]
    groups = []
    for i in range(n):
        if depth[i] % 2 == 0:
            holes = [j for j in range(n) if depth[j] == depth[i] + 1 and inside[j][i]]
            groups.append((i, holes))
    return groups


class Text(GeneratedObject):
    """
    Трёхмерный текст: глифы встроенного шрифта → контуры → выдавливание.
    Лежит в плоскости XY (базовая линия y = 0, начало x = 0), выдавливается вдоль +Z.

    text     — строка (латиница, кириллица, цифры, пунктуация);
    font     — начертание: "r" / "b" / "i" / "bi";
    family   — семейство библиотеки шрифтов (`fonts`, у сцены — `Scene.fonts`, АРХ_ШРИФТЫ §4):
               встроенное "serif" (STIX Two Text) / "sans" (Noto Sans), имя явного файла
               (`Scene.fonts.add_file(путь)`) или установленное в системе ("DejaVu Sans") —
               неизвестное — отказ с причиной до построения;
    size     — высота кегля (em) в мировых единицах;
    height   — глубина выдавливания;
    segments — на сколько отрезков дробится кривая Безье;
    spacing  — добавочный межбуквенный зазор.

    Группы сглаживания приходят из шрифта: скругления гладкие, углы угловатые,
    крышки — своя группа. Никто ничего не размечает руками.
    """
    dimensions = ("size", "height")  # размеры-длины: отрицательный — GeometryWarning (АРХ_СЦЕНА_API §4)
    closed = True  # поверхность замкнута? — проверка сцены `OPEN` (ТЗ_MVP М2)
    persist = ("text", "font", "size", "height", "segments", "spacing", "family", "fonts")  # m3d: аргументы конструктора (АРХ_IO §2)
    __slots__ = ("text", "font", "size", "height", "segments", "spacing", "family", "_fonts")
    type_name = "text"
    upright = True                 # стоит по вертикали сцены (АРХ_ОСИ §4.1)

    def __init__(self, text="Text", font="r", size=1.0, height=0.2,
                 segments=4, spacing=0.0, family="serif", fonts=None):
        super().__init__()
        self.text = text; self.font = font
        self.size = float(size); self.height = float(height)
        self.segments = segments; self.spacing = float(spacing)
        self.family = family
        # библиотека шрифтов владельца (`Scene.fonts`); без сцены — своя, лениво пустая
        object.__setattr__(self, "_fonts", fonts if fonts is not None else FontLibrary())

    @property
    def fonts(self):
        """Библиотека шрифтов, из которой строится текст (`image/font.py`)."""
        return self._fonts

    def _build(self, h):
        steps = _chk_seg(h, "segments", self.segments, 1)
        if not isinstance(self.text, str) or not self.text:
            raise MalformedError("Text: empty string")
        if self.height <= 1e-9:
            raise MalformedError("Text: height > 0")
        # §7: бояться на этапе ПОДГОТОВКИ. Заряд по (буквы × детализация) ДО того, как
        # из них построятся контуры и меш — иначе беда материализуется в накопительных
        # списках раньше, чем существо испугается (проверено: строка в 20 000 букв
        # молча строила гигантский меш, а не выгорала).
        # ИЗМЕРЕНО: глиф при steps=4 даёт ~200 точек контура → ~40 КБ питоновских
        # списков, то есть ~10 КБ на (букву × шаг). Округляем в сторону опасности.
        n_ch = len(self.text)
        # Реестр: n_ch = число букв, steps = детализation кривой. Норма — сотни-тысячи
        # букв, steps единицы-десятки; за ~65536 (16 бит) любого — абсурд. Плата ДО
        # n_ch*steps, иначе произведение станет bigint (steps приходит от вызывающего).
        h.bits_cost(n_ch, 16); h.bits_cost(steps, 16)
        h.stress()                                     # §1 пол + §2 упорство
        h.stress_amount(n_ch * steps * 4.0)            # §3 величина: буквы × детализация
        h.charge(n_ch * steps * 16384)                 # память списков ДО построения
        if self.font not in VARIANTS:
            raise MalformedError("Text: style ∈ %s" % (list(VARIANTS),))
        face = self._fonts.face(self.family, self.font, h)
        s = self.size / float(face.upem)

        glyph_pms = []                                 # PolyMesh каждой глиф-группы
        pen = 0.0
        for ch in self.text:
            h.stress()
            gid = face.gid(ord(ch))
            paths = face.contours(gid, h)
            if paths:
                cs = []
                for p in paths:
                    r = _glyph_contour(p, steps, h)
                    if r and len(r[0]) >= 3:
                        cs.append(r)
                if cs:
                    for (oi, his) in _group_contours([c[0] for c in cs], h):
                        # контур В 3D (плоскость XY, z=0), выдавливаем по +Z
                        outer = [(pen + px*s, py*s, 0.0) for (px, py) in cs[oi][0]]
                        holes = [[(pen + px*s, py*s, 0.0) for (px, py) in cs[j][0]]
                                 for j in his]
                        gpm = extrude(
                            outer, height=self.height, direction=(0.0, 0.0, 1.0),
                            segments=1, contour_smooth=cs[oi][1],
                            holes=holes or None,
                            holes_smooth=[cs[j][1] for j in his] if his else None,
                            normal_mode="outward", h=h)
                        glyph_pms.append(gpm)
                        h.charge(gpm.vertex_count * 32)
            pen += face.advance(gid) * s + self.spacing
        if not glyph_pms:
            raise MalformedError("Text: the string has no glyphs with a contour")
        # объединить все глиф-группы в ОДИН PolyMesh (буквы независимы, не сшиваются)
        pm = _merge_polymeshes(h, glyph_pms)
        _string_caps_uv(pm, h)
        return pm


def _string_caps_uv(pm, h):
    """Крышки текста — ОДНА плоская развёртка по габариту всей строки в плоскости XY (АРХ §22.7а:
    надпись читается целиком, а не по буквам); стенки — развёртка выдавливания как есть."""
    col = pm.corners.column("uv")
    if col is None:
        return
    h.stress()
    h.stress_amount(len(pm.he_vertex) / 256.0)
    p = pm.positions
    xs = p[0::3]; ys = p[1::3]
    x0 = min(xs); y0 = min(ys)
    span = max(max(xs) - x0, max(ys) - y0) or 1.0
    data = col[1]
    for f in range(pm.face_count):
        hs = pm.face_halfedges(f)
        if any(abs(p[3 * pm.he_vertex[e] + 2] - p[3 * pm.he_vertex[hs[0]] + 2]) > 1e-9 for e in hs):
            continue                                   # не в плоскости z = const — стенка
        for e in hs:
            v = pm.he_vertex[e]
            data[2 * e] = (p[3 * v] - x0) / span
            data[2 * e + 1] = (p[3 * v + 1] - y0) / span
