# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""render.native_stacks — таблицы материалов рендерера `FastNativeAccelerated` (`АРХ_РЕНДЕР_GPU.md` §6б):
стопка лепестков → листья (множитель, таблица связи слоёв, MIS), шаблон стопки с полями цвета уровня
точки (F3б-2: программы `native_fields`), стопки кадра по треугольникам и буфер ключей вершин `attrs`.
Только данные — шейдеры и вызовы устройства в `render.native`."""
import array as _array
import struct as _struct

from ..materials.graph import (FACE, OBJECT, DiffuseNode, GGXNode, LayerNode, MixNode, NormalMap,
                               StandardStackNode, _scalar)
from ..materials.lobes import _MU_NODES, GLOSSY, TRANSMIT, Dielectric, Diffuse, GGXReflect, Layer, Mix
from .hit import Hit
from . import native_fields as _NF

#: узлы μ таблиц стопки (`materials.lobes._MU_NODES`; интерполяция — по правилу `_iw`)
MU = _MU_NODES
#: таблица окружения `albedo_mu` — по тем же узлам
ENV = MU
#: листьев стопки на материал — не больше (стандартная стопка — 3)
MAX_LEAVES = 4
#: float4 на лист: (вид, a2, ior, α), множитель, F0, cm; затем MU узлов (C.rgb, S0)
LEAF = 4 + MU
#: начало таблиц выбора лепестка (MIS, `_sum_sample`): MU узлов — вероятность выбора листьев 0…3, MU узлов —
#: доля косинусной выборки GGX-листа (`_ms_share`)
MISO = 1 + ENV + 2 + MAX_LEAVES * LEAF
#: начало строк-констант полей стопки (АРХ §6б F3б-2): у каждого из 3 полей (цвет листьев 1 и 2, излучение) —
#: `native_fields.MAX_CONSTS` строк
FCO = MISO + 2 * MU
#: полей на стопку: два входа цвета листьев, излучение, непрозрачность, значение карты нормалей
NFIELDS = 5
#: float4 на материал: заголовок (листьев, глянец, поле 1, поле 2), окружение, (излучение, непрозрачность),
#: флаги (тонкий, поле излучения, поле непрозрачности), листья, MIS, константы полей
#: строка карты нормалей (программа значения, сила)
NRO = FCO + NFIELDS * _NF.MAX_CONSTS
#: стекло (АРХ §6е): строка (есть пропускание, ior), строка (σa среды), затем MU узлов `transmit_mu` (rgb)
GRO = NRO + 1
#: Matte/Shadow (АРХ_РЕНДЕРЕРЫ §6а.1): строка (matte, тени, доля бликов, непрозрачная альфа), строка (цвет тени,
#: альфа — доля тени)
MTO = GRO + 2 + MU
#: отражение окружения (ТЗ_ОКРУЖЕНИЕ E5): ENV узлов μ — (отражающая часть альбедо rgb, её шероховатость) —
#: `Lobe.env_parts`: рассеянная часть = альбедо − отражающая (средней), отражающая — цепочкой по взгляду
SPO = MTO + 2
MSTRIDE = SPO + ENV
#: виды листьев
L_DIFFUSE, L_GGX, L_DIEL = 1.0, 2.0, 3.0
#: флаги материала в таблице
F_THIN = 1.0

def _f4(*v):
    return _struct.pack("<4f", *v)


def _flatten(lobe, mult, table, out, notes, layer=None, depth=0):
    """Стопка → листья (АРХ §6б): (лист, множитель rgb, таблица связи C в узлах μ или None, слой, чьё дно —
    сам лист (или None), множитель без K этого слоя, слоёв над листом)."""
    if isinstance(lobe, Mix):
        u = 1.0 - lobe.w
        _flatten(lobe.a, tuple(c * u for c in mult), table, out, notes, None, depth)
        _flatten(lobe.b, tuple(c * lobe.w for c in mult), table, out, notes, None, depth)
    elif isinstance(lobe, Layer):
        _flatten(lobe.top, mult, table, out, notes, None, depth)
        T = list(zip(lobe._T0, lobe._T1, lobe._T2))
        tb = T if table is None else [tuple(x * y for x, y in zip(p, q)) for p, q in zip(table, T)]
        out_k = len(out)
        _flatten(lobe.bottom, tuple(c * k for c, k in zip(mult, lobe.K)), tb, out, notes, None, depth + 1)
        if len(out) == out_k + 1 and out[out_k][0] is lobe.bottom:
            lf, m, t, _l, _pre, d = out[out_k]
            out[out_k] = (lf, m, t, lobe, mult, d)        # дно слоя — сам лист: K слоя от его цвета
    elif isinstance(lobe, (Diffuse, GGXReflect, Dielectric)):
        out.append((lobe, mult, table, layer, mult, depth))
    else:
        notes.add("lobe %s — not on the device (not counted)" % type(lobe).__name__)
    return out


def _sel(lobe, mu, p, out):
    """Вероятности выбора листьев выборкой стопки при μ (`_sum_sample`: Mix — 1 − w / w, Layer — `_q_top`) в
    порядке `_flatten`; ветвь, которой нет на устройстве, пропускается (как там)."""
    if isinstance(lobe, Mix):
        _sel(lobe.a, mu, p * (1.0 - lobe.w), out)
        _sel(lobe.b, mu, p * lobe.w, out)
    elif isinstance(lobe, Layer):
        q = lobe._q_top(mu)
        _sel(lobe.top, mu, p * q, out)
        _sel(lobe.bottom, mu, p * (1.0 - q), out)
    elif isinstance(lobe, (Diffuse, GGXReflect, Dielectric)):
        out.append(p)
    return out


def _mis_rows(surf, leaves):
    """Таблицы MIS стопки по узлам μ: выбор листа (до 4 в float4) и доля косинусной выборки GGX-листа."""
    sel = []
    ms = []
    for k in range(MU):
        mu = (k + 0.5) / MU
        ps = (_sel(surf, mu, 1.0, []) + [0.0] * MAX_LEAVES)[:MAX_LEAVES]
        sel.append(_f4(*ps))
        q = [e[0]._ms_share(mu) if isinstance(e[0], GGXReflect) and e[0].a2 > 0.0 else 0.0 for e in leaves]
        ms.append(_f4(*(q + [0.0] * MAX_LEAVES)[:MAX_LEAVES]))
    return sel + ms


def _leaf_rows(leaf, mult, table):
    if table is None:
        table = [(1.0, 1.0, 1.0)] * MU
    s0 = getattr(leaf, "s0", None) or [0.0] * MU
    if isinstance(leaf, Diffuse):
        head = [_f4(L_DIFFUSE, 0, 0, 0), _f4(*(tuple(c * k for c, k in zip(mult, leaf._c)) + (0.0,))),
                _f4(0, 0, 0, 0), _f4(0, 0, 0, 0)]
    elif isinstance(leaf, GGXReflect):
        head = [_f4(L_GGX, leaf.a2, 0, leaf.ag), _f4(*(tuple(mult) + (0.0,))), _f4(*(tuple(leaf.f0) + (0.0,))),
                _f4(*(tuple(leaf._cm) + (0.0,)))]
    else:
        head = [_f4(L_DIEL, leaf.a2, leaf.ior, leaf.ag), _f4(*(tuple(mult) + (0.0,))), _f4(0, 0, 0, 0), _f4(0, 0, 0, 0)]
    return head + [_f4(table[k][0], table[k][1], table[k][2], s0[k]) for k in range(MU)]


class _NoTemplate(Exception):
    """Поле материала не выражается шаблоном стопки — материал значением в центре треугольника."""


def _slot_leaf(lf, mult, table, layer, pre, depth, slot, tables, h):
    """Строки листа с полем цвета (АРХ §6б F3б-2) и его вклад в альбедо при цвете центра по узлам μ
    (вычитается из таблицы стопки — на устройстве добавляется вклад при цвете точки)."""
    if isinstance(lf, Diffuse):
        if depth > 1 or (depth == 1 and layer is None):
            raise _NoTemplate()
        c = lf.color
        if layer is not None:
            unit, _fac = lf.factor()
            T, WT, et = tables.layer_core(layer.top, unit, h)
            wm = tuple(max(w[i] for w in WT) for i in range(3))
            U = [T[k][0] * WT[k][0] for k in range(MU)]
            if any(abs(T[k][i] * WT[k][i] - U[k]) > 1e-9 * max(1.0, abs(U[k])) for k in range(MU) for i in (1, 2)):
                raise _NoTemplate()                      # цветной верх — связь по каналам (таблица одна)
            K = layer.K
            head = [_f4(L_DIFFUSE, 0, 0, 0), _f4(*(tuple(pre) + (0.0,))), _f4(*(tuple(et) + (float(slot),))),
                    _f4(*(wm + (1.0,)))]
            C = table
        else:
            U = [1.0] * MU
            K = (1.0, 1.0, 1.0)
            head = [_f4(L_DIFFUSE, 0, 0, 0), _f4(*(tuple(pre) + (0.0,))), _f4(0, 0, 0, float(slot)), _f4(0, 0, 0, 0)]
            C = table or [(1.0, 1.0, 1.0)] * MU
        rows = head + [_f4(C[k][0], C[k][1], C[k][2], U[k]) for k in range(MU)]
        contrib = [tuple(pre[i] * K[i] * c[i] * U[k] for i in range(3)) for k in range(MU)]
        return rows, contrib
    if isinstance(lf, GGXReflect) and table is None:
        f = lf.f0
        rows = [_f4(L_GGX, lf.a2, 0, lf.ag), _f4(*(tuple(mult) + (0.0,))), _f4(*(tuple(f) + (float(slot),))),
                _f4(*(tuple(lf._cm) + (lf.e1bar,)))]
        rows += [_f4(lf.s1[k], 1.0, 1.0, lf.s0[k]) for k in range(MU)]
        contrib = [tuple(mult[i] * (f[i] * lf.s0[k] + (1.0 - f[i]) * lf.s1[k] + lf.kms[i] * (1.0 - lf.s0[k]))
                         for i in range(3)) for k in range(MU)]
        return rows, contrib
    raise _NoTemplate()


def _alpha_code(cm):
    """Режим прозрачности материала в строке флагов (w): −1 — OPAQUE, порог ≥ 0 — MASK, −2 — BLEND."""
    if cm.alpha_mode == "MASK":
        return float(cm.alpha_cutoff)
    return -2.0 if cm.alpha_mode == "BLEND" else -1.0


def _stack_rows(surf, em, op, thin, notes, slots=None, progs=(0, 0, 0, 0, 0), fconsts=(), tables=None, h=None,
                strength=0.0, alpha=-1.0, medium=None, glass=True, res=None):
    """Строки одной стопки (float4 × MSTRIDE): листья, окружение `albedo_mu`, излучение, флаги, MIS, константы
    полей. `slots` — {id(лист): номер поля 1|2} (лист с полем цвета), `progs` — номера программ полей
    (цвет 1, цвет 2, излучение, непрозрачность; 0 — нет), `fconsts` — строки-константы каждого поля."""
    leaves = _flatten(surf, (1.0, 1.0, 1.0), None, [], notes)
    if len(leaves) > MAX_LEAVES:
        if slots:
            raise _NoTemplate()
        notes.add("a stack of %d leaves — the first %d are counted" % (len(leaves), MAX_LEAVES))
        leaves = leaves[:MAX_LEAVES]
    alb = [surf.albedo_mu((k + 0.5) / MU) for k in range(ENV)]
    spec = [_env_spec(surf, (k + 0.5) / MU, notes) for k in range(ENV)]
    lrows = []
    for lf, mu_, tb, layer, pre, depth in leaves:
        sl = (slots or {}).get(id(lf))
        if sl is None:
            lrows += _leaf_rows(lf, mu_, tb)
            continue
        rows, contrib = _slot_leaf(lf, mu_, tb, layer, pre, depth, sl, tables, h)
        lrows += rows
        alb = [tuple(a[i] - c[i] for i in range(3)) for a, c in zip(alb, contrib)]
        if not isinstance(lf, Diffuse):                # отражающий лист поля — его часть добавит шейдер
            spec = [(tuple(sp[0][i] - c[i] for i in range(3)), sp[1]) for sp, c in zip(spec, contrib)]
    out = [_f4(len(leaves), 1.0 if surf.flags & GLOSSY else 0.0, float(progs[0]), float(progs[1]))]
    out += [_f4(a[0], a[1], a[2], 0.0) for a in alb]
    out.append(_f4(em[0], em[1], em[2], op))
    out.append(_f4(F_THIN if thin else 0.0, float(progs[2]), float(progs[3]) if len(progs) > 3 else 0.0, alpha))
    out += lrows
    out += [_f4(0, 0, 0, 0)] * ((MAX_LEAVES - len(leaves)) * LEAF)
    out += _mis_rows(surf, leaves)
    for k in range(NFIELDS):
        fc = list(fconsts[k]) if k < len(fconsts) else []
        out += [_f4(*_NF._const_row(v)) for v in fc] + [_f4(0, 0, 0, 0)] * (_NF.MAX_CONSTS - len(fc))
    out.append(_f4(float(progs[4]) if len(progs) > 4 else 0.0, float(strength), 0.0, 0.0))
    out += _glass_rows(surf, leaves, medium if glass else False)
    if res is not None and res.matte:
        sc = res.matte_shadow_color
        out += [_f4(1.0, 1.0 if res.matte_shadows else 0.0, float(res.matte_reflect), 1.0 if res.matte_opaque_alpha else 0.0),
                _f4(sc[0], sc[1], sc[2], 1.0 if res.matte_shadow_alpha else 0.0)]
    else:
        out += [_f4(0, 0, 0, 0)] * 2
    out += [_f4(sp[0][0], sp[0][1], sp[0][2], sp[1]) for sp in spec]
    return out


def _env_spec(surf, mu, notes):
    """Отражающая часть альбедо при μ (`Lobe.env_parts`) и её шероховатость — средняя частей по яркости
    (у стандартных материалов части одной шероховатости — точно; разные — приближение, в заметки кадра)."""
    acc = [0.0, 0.0, 0.0]
    wr = 0.0
    wl = 0.0
    rs = set()
    for r, p in surf.env_parts(mu):
        if r is None:
            continue
        acc[0] += p[0]; acc[1] += p[1]; acc[2] += p[2]
        y = 0.2126 * p[0] + 0.7152 * p[1] + 0.0722 * p[2]
        wr += y * r
        wl += y
        rs.add(round(r, 6))
    if len(rs) > 1:
        notes.add("environment reflection: lobes of different roughness — by one mean")
    return tuple(acc), (wr / wl if wl > 0.0 else 0.0)


def _glass_rows(surf, leaves, medium):
    """Строки стекла стопки: пропускание по узлам μ (`transmit_mu`), ior первого диэлектрика, σa среды."""
    if medium is False:                                  # режим стекла пакета — граница (разметка, данные)
        return [_f4(0, 0, 0, 0)] * (2 + MU)
    T = [surf.transmit_mu((k + 0.5) / MU) for k in range(MU)]
    glass = surf.flags & TRANSMIT and any(max(t) > 0.0 for t in T)
    if not glass:
        return [_f4(0, 0, 0, 0)] * (2 + MU)
    ior = next((e[0].ior for e in leaves if isinstance(e[0], Dielectric)), 1.5)
    sa = tuple(medium.sigma_a) if medium is not None else (0.0, 0.0, 0.0)
    return [_f4(1.0, ior, 0, 0), _f4(sa[0], sa[1], sa[2], 0.0)] + [_f4(t[0], t[1], t[2], 0.0) for t in T]


def _rgb3(v):
    return tuple(float(c) for c in v) if isinstance(v, (tuple, list)) else (float(v),) * 3


#: уникальных стопок кадра — не больше (поля уровня грани у огромных мешей — approx сверх него)
MAX_STACKS = 4096


def _tpl_fields(cm, node, out):
    """Поля шаблона стопки (АРХ §6б F3б-2): узлы-поля цвета листьев в порядке обхода; узел вне шаблона —
    `_NoTemplate`. Шаблон: лепестки, чьё ЧИСЛО от поля точки — только цвет диффуза и F0 GGX (и база
    StandardMaterial без пропускания); веса, шероховатость, металличность — не выше грани."""
    lv = cm.levels
    if lv[node] <= FACE:
        return out
    if isinstance(node, DiffuseNode):
        f = node.inputs["color"]
    elif isinstance(node, GGXNode):
        if lv[node.inputs["roughness"]] > FACE:
            raise _NoTemplate()
        f = node.inputs["f0"]
    elif isinstance(node, StandardStackNode):
        if "transmission" in node.inputs or lv[node.inputs["metallic"]] > FACE or lv[node.inputs["roughness"]] > FACE:
            raise _NoTemplate()
        f = node.inputs["base_color"]
    elif isinstance(node, MixNode):
        if lv[node.inputs["w"]] > FACE:
            raise _NoTemplate()
        _tpl_fields(cm, node.inputs["a"], out)
        return _tpl_fields(cm, node.inputs["b"], out)
    elif isinstance(node, LayerNode):
        _tpl_fields(cm, node.inputs["top"], out)
        return _tpl_fields(cm, node.inputs["bottom"], out)
    else:
        raise _NoTemplate()
    if f not in out:
        out.append(f)
    return out


def _templ(cm, node, slots, fidx):
    """Лепесток стопки в текущей точке материала (`_enter` сделан) и листья с полем цвета: {id(лист): поле}."""
    if cm.levels[node] <= FACE:
        return cm._value(node)
    if isinstance(node, (DiffuseNode, GGXNode)):
        lobe = cm._value(node)
        slots[id(lobe)] = fidx[node.inputs["color" if isinstance(node, DiffuseNode) else "f0"]]
        return lobe
    if isinstance(node, StandardStackNode):
        lobe = cm._value(node)
        f = fidx[node.inputs["base_color"]]
        lay = lobe.a if isinstance(lobe, Mix) else (lobe if isinstance(lobe, Layer) else None)
        met = lobe.b if isinstance(lobe, Mix) else (lobe if isinstance(lobe, GGXReflect) else None)
        if lay is not None:
            slots[id(lay.bottom)] = f
        if met is not None:
            slots[id(met)] = f
        return lobe
    ctx = cm._ctx
    if isinstance(node, MixNode):
        return Mix(_templ(cm, node.inputs["a"], slots, fidx), _templ(cm, node.inputs["b"], slots, fidx),
                   _scalar(cm._value(node.inputs["w"])))
    return Layer(_templ(cm, node.inputs["top"], slots, fidx), _templ(cm, node.inputs["bottom"], slots, fidx),
                 h=ctx.h, tables=ctx.tables)


class _Fields:
    """Программы полей кадра (`native_fields`) и каналы ключей вершин буфера `attrs`."""

    def __init__(self, pkg):
        self.pkg = pkg
        self.progs = []                          # тексты (номер программы = индекс + 1)
        self.mprogs = []                         # программы промаха: (текст, константы в точке промаха)
        self.sprogs = []                         # программы неба-лампы по направлению (номер = индекс + 1)
        self.by = {}                             # (материал, узел) → (номер, Program) | None
        self.attrs = []
        self.textures = []                       # картинки (`@T:k@` — база в `aux`, ставит `render.native`)
        self._comp = {}

    def attr_comp(self, ch):
        if ch == _NF.OBJPOS:
            return 3
        if ch not in self._comp:
            comps = {rm.channels[ch][0] for rm in self.pkg.nodes if ch in rm.channels}
            self._comp[ch] = comps.pop() if len(comps) == 1 else None
        return self._comp[ch]

    def frame_attrs(self):
        """Каналы касательного базиса (`Hit.tangent_frame`): касательная с знаком, нормаль объекта (w — есть оба
        ключа), позиция объекта. False — не помещаются в `MAX_ATTRS`."""
        need = [a for a in (_NF.TANGENT4, _NF.NORMAL_TF, _NF.OBJPOS) if a not in self.attrs]
        if len(self.attrs) + len(need) > _NF.MAX_ATTRS:
            return False
        self.attrs += need
        return True

    def miss_program(self, field, rgba):
        """Поле промаха (фон — `rgba`, видимое окружение — RGB) → номер программы промаха; None — вне
        генератора. Поддеревья не выше грани у промаха — константы (точка без объекта и грани)."""
        pg = _NF.compile_rgb(field.node, field.levels, field._value, lambda ch: None, self.tex_slot, rgba, axes=self.pkg.axes)
        if pg is None or pg.attrs:
            return None
        self.mprogs.append((pg.text, [field._value(n) for n in pg.consts]))
        return len(self.mprogs)

    def sky_program(self, field):
        """Поле неба-лампы (направление, без следа) → (номер программы неба, константы) или None — вне генератора."""
        pg = _NF.compile_rgb(field.node, field.levels, field._value, lambda ch: None, self.tex_slot, False, axes=self.pkg.axes)
        if pg is None or pg.attrs:
            return None
        self.sprogs.append(pg.text)
        return len(self.sprogs), [field._value(n) for n in pg.consts]

    def tex_slot(self, tx):
        for k, t in enumerate(self.textures):
            if t is tx:
                return "@T:%d@" % k
        self.textures.append(tx)
        return "@T:%d@" % (len(self.textures) - 1)

    def program(self, mi, cm, node):
        key = (mi, node)
        if key in self.by:
            return self.by[key]
        pg = _NF.compile_rgb(node, cm.levels, cm._value, self.attr_comp, self.tex_slot, axes=self.pkg.axes)
        got = None
        if pg is not None:
            new = [a for a in pg.attrs if a not in self.attrs]
            if len(self.attrs) + len(new) <= _NF.MAX_ATTRS:
                self.attrs += new
                text = pg.text
                for a in pg.attrs:
                    text = text.replace("@A:%s@" % a, "%du" % self.attrs.index(a))
                self.progs.append(text)
                got = (len(self.progs), pg)
        self.by[key] = got
        return got


def _tpl_rows(fs, mi, cm, hit, notes, h):
    """Строки стопки-шаблона материала в центре треугольника (`hit`) или None — не шаблон."""
    try:
        fields = _tpl_fields(cm, cm.outputs["surface"], [])
    except _NoTemplate:
        return None
    if len(fields) > 2:
        return None
    em_node = cm.outputs["emission"]
    op_node = cm.outputs["opacity"]
    cm._enter(hit)
    try:
        progs = [fs.program(mi, cm, f) for f in fields]
        pe = fs.program(mi, cm, em_node) if cm.levels[em_node] > FACE else None
        if any(p is None for p in progs) or (cm.levels[em_node] > FACE and pe is None):
            return None
        po = fs.program(mi, cm, op_node) if cm.levels[op_node] > FACE else None
        if cm.levels[op_node] > FACE and po is None:
            notes.add("opacity by a field outside the generator — the value at the triangle center")
        pn, strength = None, 0.0
        nm_node = cm.outputs["normal"]
        if cm.levels[nm_node] > FACE:
            if isinstance(nm_node, NormalMap) and cm.levels[nm_node.inputs["strength"]] <= FACE \
                    and fs.frame_attrs():
                pn = fs.program(mi, cm, nm_node.inputs["value"])
                strength = float(_scalar(cm._value(nm_node.inputs["strength"])))
            if pn is None:
                notes.add("normal map outside the generator — no normal perturbation")
        slots = {}
        lobe = _templ(cm, cm.outputs["surface"], slots, {f: k + 1 for k, f in enumerate(fields)})
        allp = progs + [None] * (2 - len(progs)) + [pe, po, pn]
        fconsts = [[cm._value(n) for n in p[1].consts] if p is not None else [] for p in allp]
    finally:
        cm._ctx.inner = None
    res = cm.evaluate(hit)
    op = res.opacity
    try:
        return _stack_rows(lobe, _rgb3(res.emission), float(op if not isinstance(op, (tuple, list)) else op[0]),
                           bool(res.thin_walled), notes, slots, [p[0] if p is not None else 0 for p in allp],
                           fconsts, cm._ctx.tables, h, strength, _alpha_code(cm), res.medium,
                           getattr(fs.pkg, "glass", "presence") == "presence", res)
    except _NoTemplate:
        return None


def _key_level(cm):
    """Уровень ключа стопки шаблона: наибольший среди узлов графа уровня не выше грани."""
    return max([lv for lv in cm.levels.values() if lv <= FACE] or [0])


def _stacks(pkg, notes, h):
    """Стопки кадра (АРХ §6б): материал-константа — одна; поле уровня объекта и грани — материал,
    вычисленный CPU в точке грани (точно); поле уровня точки — шаблон стопки с полями цвета на устройстве
    (`native_fields`, F3б-2), иначе — значение в центре треугольника (approx). → (строки, номер стопки на
    треугольник, поля кадра)."""
    n = pkg.count
    h.stress()
    h.stress_amount(n / 32.0)
    rows = []
    index = {}
    tri_stack = _array.array("I", bytes(4 * n))
    hit = Hit(pkg)
    fs = _Fields(pkg)
    levels = []
    tpl = {}
    for mi, cm in enumerate(pkg.materials):
        o = cm.outputs
        levels.append(max(cm.levels[o[k]] for k in ("surface", "emission", "opacity", "thin_walled", "normal")))
        if levels[-1] > FACE:
            tpl[mi] = _key_level(cm)
            if cm.levels[o["thin_walled"]] > FACE:
                notes.add("thinness by a point field — the value at the triangle center")
    tm = pkg.tri_mat; tn = pkg.tri_node
    for t in range(n):
        if not t & 1023:
            h.stress()
        mi = tm[t]
        lv = levels[mi]
        if lv > FACE and tpl.get(mi) is not None:
            kl = tpl[mi]
            if kl <= 0:
                key = (mi, "t")
            elif kl <= OBJECT:
                key = (mi, "t", tn[t])
            else:
                hit.set(t, 1.0 / 3.0, 1.0 / 3.0)
                key = (mi, "t", tn[t], hit.face)
        elif lv <= 0:
            key = (mi,)
        elif lv <= OBJECT:
            key = (mi, tn[t])
        elif lv <= FACE:
            hit.set(t, 1.0 / 3.0, 1.0 / 3.0)
            key = (mi, tn[t], hit.face)
        else:
            key = (mi, t)
        k = index.get(key)
        if k is None:
            if len(index) >= MAX_STACKS:
                notes.add("more than %d unique stacks — the rest as the last one" % MAX_STACKS)
                k = len(index) - 1
            else:
                hit.set(t, 1.0 / 3.0, 1.0 / 3.0)
                cm = pkg.materials[mi]
                got = _tpl_rows(fs, mi, cm, hit, notes, h) if (lv > FACE and tpl.get(mi) is not None) else None
                if got is None:
                    if lv > FACE:
                        if tpl.get(mi) is not None:
                            tpl[mi] = None                 # не шаблон — дальше по треугольнику
                            key = (mi, t)
                        notes.add("material fields outside the stack template (node outside the field generator, images — F4) — the "
                                  "value at the triangle center")
                    res = cm.evaluate(hit)
                    op = res.opacity
                    got = _stack_rows(res.surface, _rgb3(res.emission),
                                      float(op if not isinstance(op, (tuple, list)) else op[0]),
                                      bool(res.thin_walled), notes, alpha=_alpha_code(cm), medium=res.medium,
                                      glass=getattr(pkg, "glass", "presence") == "presence", res=res)
                rows += got
                k = index[key] = len(index)
        tri_stack[t] = k
    return rows, tri_stack, fs


def _attr_rows(pkg, chans, h):
    """Буфер `attrs` (АРХ §6б F3б-2): на угол треугольника и канал — float4 (значение, w — есть ли ключ у меша)."""
    n = pkg.count
    na = max(1, len(chans))
    if not chans:
        return _f4(0, 0, 0, 0)
    h.stress()
    h.stress_amount(n * na / 16.0)
    out = _array.array("f", bytes(16 * 3 * n * na))
    tn = pkg.tri_node; tl = pkg.tri_local
    for t in range(n):
        if not t & 1023:
            h.stress()
        rm = pkg.nodes[tn[t]]
        b = tl[t] * 3
        for c in range(3):
            vi = rm.indices[b + c]
            for a, ch in enumerate(chans):
                o = ((t * 3 + c) * na + a) * 4
                if ch == _NF.TANGENT4 or ch == _NF.NORMAL_TF:
                    tc = rm.channels.get("tangent")
                    nc = rm.channels.get("normal")
                    if tc is None or nc is None:
                        continue
                    comp, data = (tc if ch == _NF.TANGENT4 else nc)
                    for k in range(min(comp, 4)):
                        out[o + k] = data[vi * comp + k]
                    if ch == _NF.NORMAL_TF:
                        out[o + 3] = 1.0
                    continue
                if isinstance(ch, tuple):                 # ключ элемента `vertex.<ключ>`: компоненты с ch[2], до 3
                    col = rm.channels.get(ch[1])
                    if col is not None:
                        comp, data = col
                        for k in range(max(0, min(comp - ch[2], 3))):
                            out[o + k] = data[vi * comp + ch[2] + k]
                    continue
                if ch == _NF.OBJPOS:
                    comp, data = 3, rm.positions
                else:
                    col = rm.channels.get(ch)
                    if col is None:
                        continue
                    comp, data = col
                o = ((t * 3 + c) * na + a) * 4
                for k in range(min(comp, 3)):
                    out[o + k] = data[vi * comp + k]
                out[o + 3] = 1.0
    return out.tobytes()


