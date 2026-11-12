# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""render.native_fields — поля материалов рендерера `FastNativeAccelerated` на устройстве
(`АРХ_РЕНДЕР_GPU.md` §6б, F3б-2): узел графа поля → текст шейдера, вычисляющий значение в точке
теми же формулами, что CPU (`materials.graph`, `materials.mapping`, `materials.texture`).

Точка шейдера: барицентрики `fb1`, `fb2` (вес вершины 0 — `fb0`), мировая позиция `wpos`, след —
производные барицентриков по экрану `fpd` (db1/dx, db2/dx, db1/dy, db2/dy; шаг — сэмпл, как
`Hit.footprint`) и его наличие `fpok`, экранная позиция `fsx`, `fsy` в сэмплах; ключи вершин —
буфер `attrs` (float4 на угол и канал: значение, w — есть ли ключ у меша). Поддерево уровня не выше
грани — значение CPU в центре треугольника, строкой стопки (`consts`). Узел, которого нет здесь, —
`None`: материал рисуется значением в центре треугольника (approx в перечне).
"""
from ..materials.environment import _Scaled
from ..materials.graph import FACE, Add, Attr, Component, Const, Lerp, Mul, Tex
from ..materials.mapping import (BoxMap, CylindricalMap, DirectionMap, FieldMap, PlanarMap, ScreenMap,
                                 SphericalMap, UVMap, XYZMap)
from ..materials.texture import Checker, Gradient, ImageTexture, Noise, _layout, _to_linear

#: строк-констант поля на стопку — не больше
MAX_CONSTS = 8
#: каналов ключей вершин кадра — не больше (буфер `attrs`: угол × канал)
MAX_ATTRS = 4
#: канал «позиция в координатах объекта» (рендер-меш узла) в буфере `attrs`
OBJPOS = "@object_position"
#: касательная вершин с знаком битангента (4 компоненты) и нормаль объекта (w — есть и касательная, и нормаль)
TANGENT4 = "@tangent4"
NORMAL_TF = "@normal_tf"

# чистые функции шейдера: 64-битная арифметика хеша шума (`texture._hash` — целые Python;
# у |n| < 2⁶³ дополнительный код по модулю 2⁶⁴ даёт те же младшие биты), волна шахматки
FUNCS = """
uint2 i64(int v) {
    uint hi = 0u;
    if (v < 0) { hi = 4294967295u; }
    return uint2(uint(v), hi);
}
uint2 add64(uint2 a, uint2 b) {
    uint lo = a.x + b.x;
    uint c = 0u;
    if (lo < a.x) { c = 1u; }
    return uint2(lo, a.y + b.y + c);
}
uint2 mulk64(uint2 a, uint k) {
    uint a0 = a.x & 65535u;
    uint a1 = a.x >> 16u;
    uint k0 = k & 65535u;
    uint k1 = k >> 16u;
    uint p00 = a0 * k0;
    uint p01 = a0 * k1;
    uint p10 = a1 * k0;
    uint p11 = a1 * k1;
    uint mid = (p00 >> 16u) + (p01 & 65535u) + (p10 & 65535u);
    uint lo = (p00 & 65535u) | (mid << 16u);
    uint hi = p11 + (p01 >> 16u) + (p10 >> 16u) + (mid >> 16u) + a.y * k;
    return uint2(lo, hi);
}
uint2 xsr13(uint2 n) {
    uint hi = n.y >> 13u;
    if ((n.y >> 31u) != 0u) { hi = hi | 4294443008u; }
    return uint2(n.x ^ ((n.x >> 13u) | (n.y << 19u)), n.y ^ hi);
}
float nhash(int seed, int c0, int c1, int c2, uint dims) {
    uint2 n = mulk64(i64(seed), 1274126177u);
    n = add64(n, mulk64(i64(c0), 374761393u));
    n = add64(n, mulk64(i64(c1), 668265263u));
    if (dims > 2u) { n = add64(n, mulk64(i64(c2), 2246822519u)); }
    n = mulk64(xsr13(n), 1274126177u);
    uint r = (n.x ^ ((n.x >> 16u) | (n.y << 16u))) & 16777215u;
    return float(r) / 16777215.0;
}
float wave_int(float t) {
    float n = floor(t);
    float f = t - n;
    if (n - 2.0 * floor(n * 0.5) == 0.0) { return f; }
    return 1.0 - f;
}
float wave(float t, float w) {
    if (w <= 1e-12) {
        float n = floor(t);
        if (n - 2.0 * floor(n * 0.5) == 0.0) { return 1.0; }
        return -1.0;
    }
    float h = 0.5 * w;
    return clamp((wave_int(t + h) - wave_int(t - h)) / w, -1.0, 1.0);
}
float smooth3(float t) { return t * t * (3.0 - 2.0 * t); }
// texel index wrap at the border (`texture._wrap`): 0 — repeat, 1 — clamp, 2 — mirror
int wrapi(int i, int n, int mode) {
    if (mode == 1) { return clamp(i, 0, n - 1); }
    if (mode == 0) { return i - n * int(floor(float(i) / float(n))); }
    int m2 = 2 * n;
    int m = i - m2 * int(floor(float(i) / float(m2)));
    if (m < n) { return m; }
    return m2 - 1 - m;
}
"""
#: переносы по краю картинки — коды шейдера
WRAPS = {"repeat": 0, "clamp": 1, "mirror": 2}

_C = "xyzw"


class _No(Exception):
    """Узел вне генератора — материал рисуется значением в центре (approx)."""


class _V:
    """Значение: имя float4, число компонент, вектор ли (кортеж Python; скаляр — нет)."""
    __slots__ = ("e", "n", "vec")

    def __init__(self, e, n, vec):
        self.e = e; self.n = n; self.vec = vec


class _Co:
    """Координаты: позиция, производные по экрану (float4), есть ли след (выражение), размерность."""
    __slots__ = ("p", "dx", "dy", "ok", "dims")

    def __init__(self, p, dx, dy, ok, dims):
        self.p = p; self.dx = dx; self.dy = dy; self.ok = ok; self.dims = dims


def _lit(x):
    r = repr(float(x))
    return r if ("." in r or "e" in r or "inf" in r or "nan" in r) else r + ".0"


def _f4(vals):
    v = [float(x) for x in vals][:4]
    v = v + [0.0] * (4 - len(v))
    return "float4(%s)" % ", ".join(_lit(x) for x in v)


class Program:
    """Скомпилированное поле: текст (пишет `float3 fv`), узлы-константы (по стопке), каналы ключей."""
    __slots__ = ("text", "consts", "attrs", "const_shapes", "need_all")

    def __init__(self, text, consts, attrs, const_shapes, need_all):
        self.text = text; self.consts = consts; self.attrs = attrs; self.const_shapes = const_shapes
        self.need_all = need_all


def compile_rgb(node, levels, center, attr_comp, tex_slot, rgba=False, axes=None):
    """Узел-поле → `Program`, пишущий `fv` = `_rgb(значение)` (как вход цвета лепестка); None — узел вне
    генератора. `center(узел)` — значение поддерева уровня ≤ грани в центре первого треугольника
    (форма значения для константы); `attr_comp(канал)` — число компонент ключа вершин у мешей кадра
    (None — ни у одного нет); `tex_slot(текстура)` — метка базы картинки в буфере `aux` (`@T:k@`).
    `rgba` — поле фона: пишет `fv4` = `_rgba(значение)` (серый — на три канала, без альфы — непрозрачный).
    `axes` — оси сцены (АРХ_ОСИ): небо и умолчания осей проекций — в каноне (знаковая перестановка свизлом)."""
    g = _Gen(levels, center, attr_comp, tex_slot)
    g.axes = axes if axes is not None and not axes.identity else None
    try:
        v = g.val(node)
    except _No:
        return None
    if rgba:
        n = v.n if v.vec else 1
        if not isinstance(n, int):
            return None
        out = {1: "float4(%(e)s.x, %(e)s.x, %(e)s.x, 1.0)", 2: "float4(%(e)s.x, %(e)s.x, %(e)s.x, %(e)s.y)",
               3: "float4(%(e)s.xyz, 1.0)"}.get(n, "%(e)s") % {"e": v.e}
        g.lines.append("fv4 = %s;" % out)
        return Program("\n".join(g.lines), g.consts, g.attrs, g.shapes, g.need_all)
    if not v.vec:
        out = "float3(%s.x, %s.x, %s.x)" % (v.e, v.e, v.e)
    elif v.n >= 3:
        out = "%s.xyz" % v.e
    else:
        out = "float3(%s.x, %s.x, %s.x)" % (v.e, v.e, v.e)
    g.lines.append("fv = %s;" % out)
    return Program("\n".join(g.lines), g.consts, g.attrs, g.shapes, g.need_all)


def _shape(v):
    """(число компонент, вектор ли) значения Python — форма константы поля."""
    if isinstance(v, (tuple, list)):
        return (len(v), True)
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return (1, False)
    return None


def _const_row(v):
    """Значение константы поля → 4 float строки стопки."""
    if isinstance(v, (tuple, list)):
        return tuple(float(x) for x in v[:4]) + (0.0,) * (4 - min(4, len(v)))
    return (float(v), 0.0, 0.0, 0.0)


class _Gen:
    def __init__(self, levels, center, attr_comp, tex_slot):
        self.axes = None
        self.tex_slot = tex_slot
        self.levels = levels
        self.center = center
        self.attr_comp = attr_comp
        self.lines = []
        self.memo = {}
        self.k = 0
        self.consts = []
        self.shapes = []
        self.attrs = []
        self.need_all = []

    def tmp(self):
        self.k += 1
        return "q%d" % self.k

    def emit(self, s):
        self.lines.append(s)

    def attr_slot(self, ch):
        if ch not in self.attrs:
            if len(self.attrs) >= MAX_ATTRS:
                raise _No()
            self.attrs.append(ch)
        return "@A:%s@" % ch

    # ——— значения —————————————————————————————————————————————————————————————
    def val(self, node):
        got = self.memo.get(node)
        if got is not None:
            return got
        v = self._val(node)
        self.memo[node] = v
        return v

    def _val(self, node):
        lvl = self.levels.get(node)
        if isinstance(node, Const):
            s = _shape(node.value)
            if s is None or s[0] < 1 or s[0] > 4:
                raise _No()
            t = self.tmp()
            vals = node.value if s[1] else (node.value,)
            self.emit("float4 %s = %s;" % (t, _f4(vals)))
            return _V(t, s[0], s[1])
        if lvl is not None and lvl <= FACE:
            s = _shape(self.center(node))
            if s is None or s[0] < 1 or s[0] > 4 or len(self.consts) >= MAX_CONSTS:
                raise _No()
            j = len(self.consts)
            self.consts.append(node)
            self.shapes.append(s)
            t = self.tmp()
            self.emit("float4 %s = LOAD(mtab, mb + @FC@u + %du);" % (t, j))
            return _V(t, s[0], s[1])
        if isinstance(node, Attr):
            return self._attr(node)
        if isinstance(node, Tex):
            return self._tex(node)
        if isinstance(node, (Mul, Add)):
            a = self.val(node.inputs["a"]); b = self.val(node.inputs["b"])
            op = "*" if isinstance(node, Mul) else "+"
            return self._bin(a, b, lambda x, y: "%s %s %s" % (x, op, y))
        if isinstance(node, Lerp):
            a = self.val(node.inputs["a"]); b = self.val(node.inputs["b"]); tt = self.val(node.inputs["t"])
            if tt.vec:
                raise _No()                            # у CPU вектор t — ошибка типа
            return self._bin(a, b, lambda x, y: "%s + (%s - %s) * %s.x" % (x, y, x, tt.e))
        if isinstance(node, _Scaled):                  # сила окружения: цвет × k (`environment._Scaled`)
            v = self.val(node.inputs["v"])
            t = self.tmp()
            if v.vec:
                if not isinstance(v.n, int):
                    raise _No()
                self.emit("float4 %s = %s * %s;" % (t, v.e, _lit(node.k)))
                if v.n < 3:
                    self.emit("%s = float4(%s.xyz, 0.0);" % (t, t))
                return _V(t, min(v.n, 3), True)
            self.emit("float4 %s = float4(%s.x, %s.x, %s.x, 0.0) * %s;" % (t, v.e, v.e, v.e, _lit(node.k)))
            return _V(t, 3, True)
        if isinstance(node, Component):
            v = self.val(node.inputs["value"])
            t = self.tmp()
            i = node.index
            d = node.default
            if _shape(d) is None or _shape(d)[1]:
                raise _No()
            if v.vec:
                src = ("%s.%s" % (v.e, _C[i])) if 0 <= i < min(v.n, 4) else _lit(d)
            else:
                src = ("%s.x" % v.e) if i == 0 else _lit(d)
            self.emit("float4 %s = float4(%s, 0.0, 0.0, 0.0);" % (t, src))
            return _V(t, 1, False)
        raise _No()

    def _bin(self, a, b, f):
        """`graph._bin`: скаляр расширяется до вектора, два вектора — по короткому (zip)."""
        t = self.tmp()
        if a.vec or b.vec:
            n = min(a.n, b.n) if (a.vec and b.vec) else (a.n if a.vec else b.n)
            xa = a.e if a.vec else "float4(%s.x, %s.x, %s.x, %s.x)" % ((a.e,) * 4)
            xb = b.e if b.vec else "float4(%s.x, %s.x, %s.x, %s.x)" % ((b.e,) * 4)
            self.emit("float4 %s = %s;" % (t, f(xa, xb)))
            return _V(t, n, True)
        self.emit("float4 %s = %s;" % (t, f(a.e, b.e)))
        return _V(t, 1, False)

    def _corner(self, ch, name):
        """Ключ вершин канала `ch`: значение и производные (как `Hit.attr` и `_corner_d`)."""
        a = self.attr_slot(ch)
        self.emit("float4 %s_0 = LOAD(attrs, (vtri * 3u) * @NA@u + %s);" % (name, a))
        self.emit("float4 %s_1 = LOAD(attrs, (vtri * 3u + 1u) * @NA@u + %s);" % (name, a))
        self.emit("float4 %s_2 = LOAD(attrs, (vtri * 3u + 2u) * @NA@u + %s);" % (name, a))
        self.emit("float4 %s = %s_0 * fb0 + %s_1 * fb1 + %s_2 * fb2;" % (name, name, name, name))
        self.emit("float4 %s_dx = (%s_1 - %s_0) * fpd.x + (%s_2 - %s_0) * fpd.y;" % ((name,) * 5))
        self.emit("float4 %s_dy = (%s_1 - %s_0) * fpd.z + (%s_2 - %s_0) * fpd.w;" % ((name,) * 5))
        return name

    def _attr(self, node):
        if node.table != "vertex":
            raise _No()
        n = self.attr_comp(node.key)
        d = node.default
        ds = _shape(d) if d is not None else None
        if (n is None or n > 3) or (d is not None and ds is None) or (d is not None and ds != ((n, n > 1))):
            raise _No()                                # форма значения обязана быть одна у всех точек
        t = self.tmp()
        self._corner(node.key, t)
        r = self.tmp()
        if d is None:
            # нет ключа — None у CPU: вход лепестка не вычислится; на устройстве — только если ключ есть у всех
            self.need_all.append(node.key)
            self.emit("float4 %s = %s;" % (r, t))
        else:
            self.emit("float4 %s = %s; if (%s_0.w < 0.5) { %s = %s; }" % (r, t, t, r, _f4(d if ds[1] else (d,))))
        return _V(r, n, n > 1)

    # ——— проекции ————————————————————————————————————————————————————————————
    def coords(self, m):
        if isinstance(m, UVMap):
            t = self.tmp()
            self._corner(m.channel, t)
            p, dx, dy, ok = t, t + "_dx", t + "_dy", "(fpok && %s_0.w > 0.5)" % t
            dims = 2
        elif isinstance(m, (XYZMap, PlanarMap, BoxMap, CylindricalMap, SphericalMap)):
            space = getattr(m, "space", "object")
            t = self.tmp()
            if space == "world":
                self.emit("float4 %s = float4(wpos, 0.0);" % t)
                self.emit("float4 %s_dx = float4(fe1 * fpd.x + fe2 * fpd.y, 0.0);" % t)
                self.emit("float4 %s_dy = float4(fe1 * fpd.z + fe2 * fpd.w, 0.0);" % t)
            else:
                self._corner(OBJPOS, t)
            p, dx, dy, ok = t, t + "_dx", t + "_dy", "fpok"
            if isinstance(m, (PlanarMap, CylindricalMap)) and m.axis is None or isinstance(m, SphericalMap):
                p, dx, dy = self._canon3(p, dx, dy)    # умолчание оси — по осям сцены (АРХ_ОСИ)
            if isinstance(m, XYZMap):
                dims = 3
            elif isinstance(m, PlanarMap):
                i, j = {"x": (1, 2), "y": (0, 2), "z": (0, 1)}[m.axis or "z"]
                p, dx, dy = (self._sw(x, i, j) for x in (p, dx, dy))
                dims = 2
            elif isinstance(m, BoxMap):
                if space != "object":
                    raise _No()
                n = self.tmp()
                self.emit("float3 %s = cross(%s_1.xyz - %s_0.xyz, %s_2.xyz - %s_0.xyz);" % ((n,) + (t,) * 4))
                self.emit("float3 %s_a = abs(%s);" % (n, n))
                # max(range(3), key=|n|) — первая наибольшая: x, затем y, затем z
                sel = []
                for x in (p, dx, dy):
                    r = self.tmp()
                    self.emit("float4 %s = float4(%s.y, %s.z, 0.0, 0.0);" % (r, x, x))
                    self.emit("if (%s_a.y > %s_a.x && %s_a.y >= %s_a.z) { %s = float4(%s.x, %s.z, 0.0, 0.0); }"
                              % (n, n, n, n, r, x, x))
                    self.emit("else if (%s_a.z > %s_a.x && %s_a.z > %s_a.y) { %s = float4(%s.x, %s.y, 0.0, 0.0); }"
                              % (n, n, n, n, r, x, x))
                    sel.append(r)
                p, dx, dy = sel
                dims = 2
            elif isinstance(m, CylindricalMap):
                a_ = m.axis or "y"
                i, j = {"x": (1, 2), "y": (0, 2), "z": (0, 1)}[a_]
                kk = "xyz".index(a_)
                ci, cj, ck = _C[i], _C[j], _C[kk]
                r = self.tmp()
                self.emit("float4 %s = float4(0.5, %s.%s, 0.0, 0.0);" % (r, p, ck))   # atan2(0, 0) — NaN на D3D11
                self.emit("if (%s.%s != 0.0 || %s.%s != 0.0) { %s.x = atan2(%s.%s, %s.%s) / 6.283185307179586 + 0.5; }"
                          % (p, cj, p, ci, r, p, cj, p, ci))
                outs = [r]
                for d in (dx, dy):
                    rd = self.tmp()
                    self.emit("float %s_r = %s.%s * %s.%s + %s.%s * %s.%s;" % (rd, p, ci, p, ci, p, cj, p, cj))
                    self.emit("float %s_a = 0.0; if (%s_r != 0.0) { %s_a = (%s.%s * %s.%s - %s.%s * %s.%s) / %s_r; }"
                              % (rd, rd, rd, p, ci, d, cj, p, cj, d, ci, rd))
                    self.emit("float4 %s = float4(%s_a / 6.283185307179586, %s.%s, 0.0, 0.0);" % (rd, rd, d, ck))
                    outs.append(rd)
                p, dx, dy = outs
                dims = 2
            else:                                      # сферическая
                p, dx, dy = self._sphere(p, dx, dy)
                dims = 2
        elif isinstance(m, DirectionMap):
            # промах: направление луча камеры и его производные по экрану (`Miss.view_dir_d`)
            p, dx, dy, ok = "vdir", "vdx", "vdy", "true"
            p, dx, dy = self._canon3(p, dx, dy)        # небо — в каноне (АРХ_ОСИ §3)
            if m.kind == "direction":
                dims = 3
            else:
                p, dx, dy = self._sphere(p, dx, dy)
                dims = 2
        elif isinstance(m, ScreenMap):
            t = self.tmp()
            self.emit("float4 %s = float4(fsx / fsz.y, fsy / fsz.y, 0.0, 0.0);" % t)
            self.emit("float4 %s_dx = float4(1.0 / fsz.y, 0.0, 0.0, 0.0);" % t)
            self.emit("float4 %s_dy = float4(0.0, 1.0 / fsz.y, 0.0, 0.0);" % t)
            p, dx, dy, ok, dims = t, t + "_dx", t + "_dy", "true", 2
        elif isinstance(m, FieldMap):
            v = self.val(m.inputs["field"])
            t = self.tmp()
            self.emit("float4 %s = %s;" % (t, v.e))
            if not v.vec:
                self.emit("%s = float4(%s.x, 0.0, 0.0, 0.0);" % (t, t))
            elif isinstance(v.n, int) and v.n < m.dims:
                self.emit("%s = float4(%s);" % (t, ", ".join(("%s.%s" % (t, _C[c])) if c < v.n else "0.0"
                                                             for c in range(4))))
            elif not isinstance(v.n, int):
                raise _No()
            z = self.tmp()
            self.emit("float4 %s = float4(0.0, 0.0, 0.0, 0.0);" % z)
            p, dx, dy, ok, dims = t, z, z, "false", m.dims
        else:
            raise _No()
        L = m._lin
        if any(L[i][j] != (1.0 if i == j else 0.0) for i in range(dims) for j in range(dims)) \
                or any(x != 0.0 for x in m.offset):
            outs = []
            for x, off in ((p, m.offset), (dx, None), (dy, None)):
                r = self.tmp()
                comps = []
                for i in range(4):
                    if i < dims:
                        s = " + ".join("%s * %s.%s" % (_lit(L[i][j]), x, _C[j]) for j in range(dims))
                        if off is not None:
                            s += " + " + _lit(off[i])
                        comps.append(s)
                    else:
                        comps.append("0.0")
                self.emit("float4 %s = float4(%s);" % (r, ", ".join(comps)))
                outs.append(r)
            p, dx, dy = outs
        return _Co(p, dx, dy, ok, dims)

    def _sphere(self, p, dx, dy):
        """Точка/направление → (долгота, широта) и их производные (`mapping._sphere_uv`, `_sphere_uv_d`)."""
        r = self.tmp()
        self.emit("float %s_h = sqrt(%s.x * %s.x + %s.z * %s.z);" % (r, p, p, p, p))
        # atan2(0, 0) не определён (D3D11 на видеокарте — NaN): у полюса u любой, у нулевого вектора — экватор
        self.emit("float4 %s = float4(0.5, 0.5, 0.0, 0.0);" % r)
        self.emit("if (%s_h > 0.0) { %s.x = atan2(%s.x, -%s.z) / 6.283185307179586 + 0.5; }" % (r, r, p, p))
        self.emit("if (%s_h > 0.0 || %s.y != 0.0) { %s.y = atan2(%s.y, %s_h) / 3.14159265358979 + 0.5; }"
                  % (r, p, r, p, r))
        outs = [r]
        for d in (dx, dy):
            rd = self.tmp()
            self.emit("float %s_h2 = %s.x * %s.x + %s.z * %s.z;" % (rd, p, p, p, p))
            self.emit("float %s_r2 = %s_h2 + %s.y * %s.y;" % (rd, rd, p, p))
            self.emit("float4 %s = float4(0.0, 0.0, 0.0, 0.0);" % rd)
            self.emit("if (%s_h2 != 0.0 && %s_r2 != 0.0) { float %s_h = sqrt(%s_h2); "
                      "float %s_dr = (%s.x * %s.x + %s.z * %s.z) / %s_h; "
                      "%s = float4((-%s.z * %s.x + %s.x * %s.z) / %s_h2 / 6.283185307179586, "
                      "(%s_h * %s.y - %s.y * %s_dr) / %s_r2 / 3.14159265358979, 0.0, 0.0); }"
                      % (rd, rd, rd, rd, rd, p, d, p, d, rd, rd, p, d, p, d, rd, rd, d, p, rd, rd))
            outs.append(rd)
        return outs

    def _canon3(self, *xs):
        """Векторы в осях сцены → каноническая рамка («Y вверх», АРХ_ОСИ §3): R⁻¹ свизлом со знаками; тождество —
        как есть."""
        ax = self.axes
        if ax is None:
            return xs
        out = []
        for x in xs:
            comp = [None] * 3
            for i in range(3):
                comp[ax._src[i]] = ("-" if ax._sgn[i] < 0 else "") + "%s.%s" % (x, _C[i])
            r = self.tmp()
            self.emit("float4 %s = float4(%s, 0.0);" % (r, ", ".join(comp)))
            out.append(r)
        return tuple(out)

    def _sw(self, x, i, j):
        r = self.tmp()
        self.emit("float4 %s = float4(%s.%s, %s.%s, 0.0, 0.0);" % (r, x, _C[i], x, _C[j]))
        return r

    # ——— текстуры ————————————————————————————————————————————————————————————
    def _color(self, node):
        """`texture._color`: кортеж — как есть, число — (v,)."""
        v = self.val(node)
        if not isinstance(v.n, int):
            raise _No()
        return v.e, (v.n if v.vec else 1)

    def _tex(self, node):
        tx = node.texture
        if isinstance(tx, ImageTexture):
            return self._image(node, tx)
        if not isinstance(tx, (Checker, Noise, Gradient)):
            raise _No()
        co = self.coords(node.inputs["coords"])
        a, na = self._color(node.inputs["p:color_a"])
        b, nb = self._color(node.inputs["p:color_b"])
        t = self.tmp()
        n = co.dims
        if isinstance(tx, Checker):
            s = _lit(tx.scale)
            self.emit("float %s = 1.0;" % t)
            for i in range(n):
                c = _C[i]
                self.emit("%s = %s * wave(%s.%s * %s, (%s) ? max(abs(%s.%s), abs(%s.%s)) * %s : 0.0);"
                          % (t, t, co.p, c, s, co.ok, co.dx, c, co.dy, c, s))
            self.emit("%s = 0.5 - 0.5 * %s;" % (t, t))
        elif isinstance(tx, Gradient):
            if tx.kind == "linear":
                self.emit("float %s = %s.x * %s;" % (t, co.p, _lit(tx.scale)))
            else:
                self.emit("float %s = length(%s.%s) * %s;" % (t, co.p, "xyz"[:n] if n > 1 else "x", _lit(tx.scale)))
            self.emit("%s = clamp(%s, 0.0, 1.0);" % (t, t))
        else:
            w = self.tmp()
            self.emit("float %s = 0.0;" % w)
            for i in range(n):
                c = _C[i]
                self.emit("%s = max(%s, max(abs(%s.%s), abs(%s.%s)));" % (w, w, co.dx, c, co.dy, c))
            self.emit("float %s = 0.0; float %s_n = 0.0; float %s_a = 1.0; float %s_f = %s;"
                      % (t, t, t, t, _lit(tx.scale)))
            for k in range(tx.octaves):
                o = self.tmp()
                self.emit("float4 %s_p = %s * %s_f;" % (o, co.p, t))
                self.emit("float4 %s_c = floor(%s_p);" % (o, o))
                self.emit("float4 %s_t = float4(smooth3(%s_p.x - %s_c.x), smooth3(%s_p.y - %s_c.y), "
                          "smooth3(%s_p.z - %s_c.z), 0.0);" % ((o,) * 7))
                self.emit("float %s = 0.0;" % o)
                sd = tx.seed + 131 * k
                for corner in range(1 << n):
                    bits = [(corner >> i) & 1 for i in range(n)]
                    wt = " * ".join(("%s_t.%s" % (o, _C[i])) if bits[i] else ("(1.0 - %s_t.%s)" % (o, _C[i]))
                                    for i in range(n))
                    cells = ["int(%s_c.%s) + %d" % (o, _C[i], bits[i]) for i in range(n)] + ["0"] * (3 - n)
                    self.emit("%s = %s + %s * nhash(%d, %s, %du);" % (o, o, wt, sd, ", ".join(cells), n))
                self.emit("if (fpok && %s) { %s = 0.5 + (%s - 0.5) * clamp(1.5 - %s * %s_f, 0.0, 1.0); }"
                          % (co.ok, o, o, w, t))
                self.emit("%s = %s + %s_a * %s; %s_n = %s_n + %s_a; %s_a = %s_a * 0.5; %s_f = %s_f * 2.0;"
                          % (t, t, t, o, t, t, t, t, t, t, t))
            self.emit("%s = %s / %s_n;" % (t, t, t))
        # `texture._mix`: короткий цвет дополняется своей последней компонентой
        m = max(na, nb)
        r = self.tmp()
        ca = ["%s.%s" % (a, _C[min(i, na - 1)]) for i in range(min(m, 4))]
        cb = ["%s.%s" % (b, _C[min(i, nb - 1)]) for i in range(min(m, 4))]
        comps = ["%s + (%s - %s) * %s" % (x, y, x, t) for x, y in zip(ca, cb)] + ["0.0"] * (4 - min(m, 4))
        self.emit("float4 %s = float4(%s);" % (r, ", ".join(comps)))
        return _V(r, m, True)

    def _image(self, node, tx):
        """`ImageTexture.evaluate`: тексели — линейные (таблица / формула CPU), предумножение альфой,
        билинейная по центрам текселей, мип по следу (`lod`), трилинейная — смесь соседних уровней."""
        co = self.coords(node.inputs["coords"])
        if co.dims != 2:
            raise _No()
        ens = getattr(tx, "ensure", None)              # ленивый растр (лайтбокс): готов до текста шейдера
        if ens is not None and tx.image is None:
            ens()
        img = tx.image
        c = img.channels
        if c < 1 or c > 4:
            raise _No()
        alpha, _nc = _layout(c)
        T = self.tex_slot(tx)
        t = self.tmp()
        W, H = img.width, img.height
        top = len(tx.mips) - 1
        wu, wv = WRAPS[tx.wrap[0]], WRAPS[tx.wrap[1]]
        e = self.emit
        e("float4 %s = float4(0.0, 0.0, 0.0, 0.0);" % t)
        e("{")
        e("float u_ = %s.x; float v_ = %s.y;" % (co.p, co.p))
        e("float lod_ = 0.0;")
        if tx.filter == "trilinear":
            e("if (%s) { float rho_ = max(length(float2(%s.x * %s, %s.y * %s)), length(float2(%s.x * %s, %s.y * %s))); "
              "if (rho_ > 1.0) { lod_ = log2(rho_); } }" % (co.ok, co.dx, _lit(W), co.dx, _lit(H), co.dy, _lit(W),
                                                             co.dy, _lit(H)))
        e("uint l0_ = 0u; float lt_ = 0.0; uint nl_ = 1u;")
        e("if (lod_ >= %s) { l0_ = %du; } else { l0_ = uint(lod_); lt_ = lod_ - float(l0_); if (lt_ != 0.0) { nl_ = 2u; } }"
          % (_lit(top), top))
        e("for (uint k_ = 0u; k_ < nl_; k_++) {")
        e("float4 dl_ = LOAD(aux, %s + l0_ + k_);" % T)
        e("int w_ = int(dl_.y + 0.5); int h_ = int(dl_.z + 0.5); uint o_ = %s + uint(dl_.x + 0.5);" % T)
        e("float4 acc_ = float4(0.0, 0.0, 0.0, 0.0);")
        if tx.filter == "nearest":
            taps = [("floor(u_ * float(w_))", "floor((1.0 - v_) * float(h_))", "1.0")]
            e("float x_ = 0.0; float y_ = 0.0; float fx_ = 0.0; float fy_ = 0.0;")
        else:
            e("float x_ = u_ * float(w_) - 0.5; float y_ = (1.0 - v_) * float(h_) - 0.5;")
            e("float fx_ = x_ - floor(x_); float fy_ = y_ - floor(y_);")
            taps = [("floor(x_)", "floor(y_)", "(1.0 - fx_) * (1.0 - fy_)"),
                    ("floor(x_) + 1.0", "floor(y_)", "fx_ * (1.0 - fy_)"),
                    ("floor(x_)", "floor(y_) + 1.0", "(1.0 - fx_) * fy_"),
                    ("floor(x_) + 1.0", "floor(y_) + 1.0", "fx_ * fy_")]
        for xs, ys, ws in taps:
            e("{ int xi_ = wrapi(int(%s), w_, %d); int yi_ = wrapi(int(%s), h_, %d);" % (xs, wu, ys, wv))
            e("float4 q_ = LOAD(aux, o_ + uint(yi_ * w_ + xi_));")
            if c == 4:
                e("q_ = float4(q_.xyz * q_.w, q_.w);")
            elif c == 2:
                e("q_ = float4(q_.x * q_.y, q_.y, 0.0, 0.0);")
            e("acc_ = acc_ + q_ * (%s); }" % ws)
        e("float wl_ = 1.0; if (nl_ == 2u) { wl_ = 1.0 - lt_; if (k_ == 1u) { wl_ = lt_; } }")
        e("%s = %s + acc_ * wl_;" % (t, t))
        e("}")
        if alpha:
            ai = "w" if c == 4 else "y"
            e("float a_ = %s.%s;" % (t, ai))
            if c == 4:
                e("if (a_ > 0.0) { %s = float4(%s.xyz / a_, a_); } else { %s = float4(0.0, 0.0, 0.0, a_); }" % (t, t, t))
            else:
                e("if (a_ > 0.0) { %s = float4(%s.x / a_, a_, 0.0, 0.0); } else { %s = float4(0.0, a_, 0.0, 0.0); }"
                  % (t, t, t))
        e("}")
        return _V(t, c, True)


def _image_rows(tx, h):
    """Картинка текстуры → строки float4 буфера `aux`: по уровню мипа (смещение данных, ширина, высота), затем
    тексели всех уровней — ЛИНЕЙНЫЕ значения каналов (как `_texel` до предумножения)."""
    import array as _array
    levels = tx.mips
    srgb = tx.colorspace == "srgb"
    head = []
    data = []
    off = len(levels)
    for img in levels:
        head.append((float(off), float(img.width), float(img.height), 0.0))
        off += img.width * img.height
    out = _array.array("f", [0.0]) * (4 * off)
    for i, (o, w, hh, _z) in enumerate(head):
        out[4 * i:4 * i + 4] = _array.array("f", (o, w, hh, 0.0))
    for img, (o, _w, _h, _z) in zip(levels, head):
        h.stress()
        h.stress_amount(img.width * img.height * img.channels / 64.0)
        c = img.channels
        alpha, nc = _layout(c)
        n = img.width * img.height
        base = int(o) * 4
        for k in range(c):
            sr = srgb and not (alpha and k == nc)
            out[base + k:base + 4 * n:4] = _array.array("f", [_to_linear(v, img.depth, sr) for v in img.data[k::c]])
    del data
    return out.tobytes()
