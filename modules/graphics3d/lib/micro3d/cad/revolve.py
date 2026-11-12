# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""cad.revolve — вращение профиля вокруг оси (ТЗ v2.1 §4.2).

**360°** — обобщение `make_cylinder_brep`: у каждой вершины профиля своя ЗАМКНУТАЯ окружность
(`v_start is v_end`), отрезки профиля становятся ШВАМИ своих граней (оба коэджа в одной петле),
торцевых граней нет. Цилиндр = revolve одного отрезка: (2,3,3) — 2 окружности, 1 шов, 3 грани.

Отрезок профиля → поверхность (все аналитические, никаких «дощечек»):
- параллельный оси      → `CylinderSurface`
- перпендикулярный оси  → `PlaneSurface` (кольцо/диск)
- наклонный             → `ConeSurface`

Вершина НА оси — полюс: окружности нет (как у `make_cone_brep`/`make_sphere_brep`).
"""
from ..core.limits import armed
import math

from ..brep.align import brep_normalize, align_edge_curve
from ..core.errors import UnsupportedError
from ..core.linalg import Vec3
from ..geom.curve import Circle, Line
from ..geom.surface import PlaneSurface, CylinderSurface, ConeSurface
from ..brep.topology import BRep



from ..brep.primitives import make_box_brep
from ..brep.topology import brep_translate, brep_rotate
from ..ops.boolean import brep_boolean
from ..ops.sew import _brep_sew_coincident, _brep_weld_vertices
from ..brep.query import _face_normal_at
from ..brep.euler import kfmrh, lmekr, sweep_face, mvfs, lmev, lmef, lkef, lkev
from .sketch2d import Seg2

_EPS_AXIS = 1e-9


def _v(p):
    return p if isinstance(p, Vec3) else Vec3(*p)


def _ce_from(loop, vertex):
    for ce in loop.coedges:
        if ce.start_vertex() is vertex:
            return ce
    return None


def profile_points(contour, plane, axis_o2, axis_d2, arcs="refuse", arc_seg=None):
    """Контур эскиза → упорядоченный ОТКРЫТЫЙ профиль в координатах (радиус, высота).

    Отрезки, лежащие НА оси, отбрасываются: они не порождают граней (внутренность сплошного
    вала — §4.2). Возвращает [(r, h), ...] по порядку обхода.
    """
    ox, oy = axis_o2
    dx, dy = axis_d2
    dl = math.hypot(dx, dy)
    if dl < 1e-12:
        raise UnsupportedError("Revolve: the axis is degenerate", code="AXIS_DEGENERATE",
                               hint="give two different axis ends")
    dx, dy = dx / dl, dy / dl

    def rh(p):
        vx, vy = p[0] - ox, p[1] - oy
        hgt = vx * dx + vy * dy                    # вдоль оси
        rad = vx * (-dy) + vy * dx                 # поперёк (знаковый)
        return (rad, hgt)

    pts = []
    for e, rev in zip(contour.entities, contour.reversed_flags):
        if isinstance(e, Seg2):
            a, b = e.ends()
            if rev:
                a, b = b, a
            pts.append((rh(a), rh(b)))
            continue
        # ДУГА В ПРОФИЛЕ (§4.2 гейт 12). По умолчанию — ЧЕСТНЫЙ ОТКАЗ: молчаливая
        # аппроксимация недопустима, пользователь обязан ЗНАТЬ, что получил приближение.
        if arcs != "approximate":
            raise UnsupportedError(
                "Revolve: the profile has an arc (%s), and arcs=%r" % (type(e).__name__, arcs),
                code="ARCS_REFUSED",
                hint='pass arcs="approximate" to split the arc into chords (the body will be FACETED), or replace the arc '
                     "with segments; analytic torus/sphere from an arc is a separate stage")
        точка = getattr(e, "point", None)
        if callable(точка):
            n = int(arc_seg) if arc_seg else 16
            цепь = [точка(i / float(n)) for i in range(n + 1)]
        else:
            a, b = e.ends()
            цепь = [a, b]
        if rev:
            цепь = list(reversed(цепь))
        for i in range(len(цепь) - 1):
            pts.append((rh(цепь[i]), rh(цепь[i + 1])))

    side = 0
    for a, b in pts:
        for r, _h in (a, b):
            if abs(r) > _EPS_AXIS:
                s = 1 if r > 0 else -1
                if side and s != side:
                    raise UnsupportedError(
                        "Revolve: the profile crosses the rotation axis",
                        code="PROFILE_CROSSES_AXIS",
                        hint="the profile must lie entirely on ONE side of the axis")
                side = s
    if side < 0:                                    # нормализуем радиус к положительному
        pts = [((-a[0], a[1]), (-b[0], b[1])) for a, b in pts]

    # выбросить отрезки, целиком лежащие на оси
    kept = [(a, b) for a, b in pts if not (abs(a[0]) <= _EPS_AXIS and abs(b[0]) <= _EPS_AXIS)]
    if not kept:
        raise UnsupportedError("Revolve: the whole profile lies on the axis", code="PROFILE_EMPTY",
                               hint="the profile must have a non-zero radius")

    # собрать открытую цепочку вершин
    chain = [kept[0][0], kept[0][1]]  # noqa: E501
    used = [False] * len(kept)
    used[0] = True
    changed = True
    while changed:
        changed = False
        for i, (a, b) in enumerate(kept):
            if used[i]:
                continue
            if _close(chain[-1], a):
                chain.append(b); used[i] = True; changed = True
            elif _close(chain[-1], b):
                chain.append(a); used[i] = True; changed = True
            elif _close(chain[0], b):
                chain.insert(0, a); used[i] = True; changed = True
            elif _close(chain[0], a):
                chain.insert(0, b); used[i] = True; changed = True
    # вершины НА ОСИ (r≈0) — полюса: окружность там вырождается в точку, отдельной грани
    # не порождает (как у make_cone_brep/make_sphere_brep). Держим их только внутри цепочки,
    # а с концов срезаем: иначе получаются лишние вырожденные кольца.
    # ПОЛЮС НА КОНЦЕ ЦЕПОЧКИ ОСТАЁТСЯ (S2, Fable): revolve_360/sector умеют полюс (конус с
    # апексом, сфера). Срезать надо только ПОВТОРНЫЕ полюсы (два подряд на оси — отрезок на оси,
    # он уже отброшен выше). Прежнее «срезать все полюса с концов» превращало нижний конус
    # ромба (0,0)→(2,1.5) в плоскую крышку — терялась половина тела.
    # Полюс на конце срезается, если отрезок от него ⊥ оси (dh≈0): это ТОРЕЦ-диск, а не пояс
    # (крышку строит revolve_360 сам). Наклонный отрезок от полюса — конус/«сфера»: полюс остаётся.
    def _pole_cap(a, b):
        return abs(a[0]) <= _EPS_AXIS and (abs(b[0]) <= _EPS_AXIS or abs(b[1] - a[1]) <= 1e-9)
    while len(chain) > 2 and _pole_cap(chain[0], chain[1]):
        chain.pop(0)
    while len(chain) > 2 and _pole_cap(chain[-1], chain[-2]):
        chain.pop()
    return chain


def _close(a, b, tol=1e-7):
    return abs(a[0] - b[0]) < tol and abs(a[1] - b[1]) < tol


CLOSED_PROFILE_360 = True    # S2: труба замкнутым профилем — род 1, герметична, объём сходится


@armed(size_of=lambda chain, *a, **k: len(chain))
def revolve_360(chain, plane, axis_o2, axis_d2):
    """Профиль (r, h) → тело вращения на 360°.

    СХЕМА «СТРОИМ НА КРЫШКЕ» (Fable #6). После каждого `lmef(he, he)` есть две грани: старая
    (в ней всё копится) и новая 1-коэджевая — КРЫШКА. Шпильку следующего этажа вставляем
    В ПЕТЛЮ КРЫШКИ, а не в старую грань. Тогда каждый пояс рождается отдельной гранью в момент
    своего `lmef`, потому что старая грань перед этим содержала ровно одну окружность.

    Почему не «резать накопленное»: `lmef` создаёт ребро между `he1.start` и `he2.start`, то
    есть два разных коэджа дают ХОРДУ, а не окружность. Замкнутое ребро (`v_start is v_end`)
    получается только при `lmef(he, he)` — вопрос был не в паре коэджей, а в выборе ГРАНИ.

    При n=1 схема дословно вырождается в `make_cylinder_brep`.
    """
    ox, oy = axis_o2
    dx, dy = axis_d2
    dl = math.hypot(dx, dy)
    dx, dy = dx / dl, dy / dl
    a_o = plane.to_world(ox, oy)
    a_d = plane.to_world(ox + dx, oy + dy) - a_o
    a_d = a_d * (1.0 / a_d.length())
    perp = plane.to_world(ox - dy, oy + dx) - a_o
    perp = perp * (1.0 / perp.length())
    second = a_d.cross(perp)

    def pt3(rh):
        r, hgt = rh
        return a_o + a_d * hgt + perp * r

    if len(chain) < 2:
        raise UnsupportedError("Revolve: the profile is shorter than two vertices", code="PROFILE_EMPTY",
                               hint="needs at least one segment off the axis")
    # полюс ВНУТРИ профиля («песочные часы») — тело сжимается в точку, две доли через одну
    # вершину: не манифолд, B-rep такое не представляет (Fable #6)
    for k in range(1, len(chain) - 1):
        if abs(chain[k][0]) <= _EPS_AXIS:
            raise UnsupportedError(
                "Revolve: the profile touches the axis INSIDE (r=0 in the middle) — the body pinches into a point "
                "and stops being manifold",
                code="PROFILE_TOUCHES_AXIS_INSIDE",
                hint="split into two bodies or give the bridge a radius >= 0.01")

    p0 = pt3(chain[0])
    solid, v_prev, face = mvfs((p0.x, p0.y, p0.z))
    brep = BRep([solid])
    circles = {}                 # vertex → ребро-окружность
    seams = []                   # (edge, v_from, v_to)
    bands = []                   # (face, rh_lo, rh_hi) — пояса
    caps = []                    # (face, rh, знак нормали)

    if abs(chain[0][0]) > _EPS_AXIS:
        he0 = face.loops[0].coedges[0]
        cap_bottom, e_circ = lmef(he0, he0)          # нижняя крышка (1 коэдж)
        circles[id(v_prev)] = (e_circ, chain[0])
        caps.append((cap_bottom, chain[0], -1.0))
        cap = face                                   # текущая «крышка», которая станет поясом
    else:
        cap = face                                   # полюс в начале: крышки нет

    prev_rh = chain[0]
    for rh in chain[1:]:
        p = pt3(rh)
        loop = cap.loops[0]
        he = _ce_from(loop, v_prev)
        if he is None:
            raise UnsupportedError("Revolve: coedge of the previous vertex not found",
                                   code="REVOLVE_TOPOLOGY",
                                   hint="the profile must be a simple open chain")
        e_seam, v_new = lmev(he, he, (p.x, p.y, p.z))
        seams.append((e_seam, prev_rh, rh))
        if abs(rh[0]) > _EPS_AXIS:
            he_tip = _ce_from(cap.loops[0], v_new)   # единственный коэдж в острие шпильки
            new_cap, e_circ = lmef(he_tip, he_tip)
            circles[id(v_new)] = (e_circ, rh)
            bands.append((cap, prev_rh, rh))         # старая крышка стала ПОЯСОМ
            cap = new_cap
        else:                                        # полюс в конце: lmef не нужен
            bands.append((cap, prev_rh, rh))
            cap = None
        v_prev = v_new
        prev_rh = rh
    # ЗАМКНУТЫЙ ПРОФИЛЬ, не касающийся оси (труба, кольцо): цепочка пришла с повторённой первой
    # точкой A'. «На крышке» строит пояса AB…DA' и ДВЕ крышки на одной окружности (A и A').
    # Замыкание: убить обе крышки (их коэджи отцепить), склеить C_A' с C_A (sew) и сварить A' с A
    # (weld). Эйлер: F−2, E−1, V−1 → χ 2 → 0, труба рода 1. Без этого получалось тело рода 0 с
    # внутренним цилиндром и двумя дисками (I9 в S1 это вскрыл).
    замкнутый = (len(chain) > 3 and abs(chain[0][0] - chain[-1][0]) < 1e-9
                 and abs(chain[0][1] - chain[-1][1]) < 1e-9 and abs(chain[0][0]) > _EPS_AXIS)
    if замкнутый and not CLOSED_PROFILE_360:
        raise UnsupportedError(
            "Revolve 360: a closed profile not touching the axis (tube/ring) is not supported yet",
            code="PROFILE_CLOSED_OFF_AXIS",
            hint="build the body with an open profile to the axis and cut the bore with Hole (bushing); closing the "
                 "belt D→A exists in the code (CLOSED_PROFILE_360), but one belt comes out wound against the material "
                 "— see STATE.md S2")
    if замкнутый and cap is not None and caps:
        cap_first, rh_first, _s = caps[0]
        for fdel in (cap, cap_first):
            for lp in list(fdel.loops):
                for ce in list(lp.coedges):
                    e = ce.edge
                    if e is not None and ce in e.coedges:
                        e.coedges.remove(ce)
            fdel.loops = []
            sh = getattr(fdel, "shell", None)
            if sh is not None and fdel in sh.faces:
                sh.faces.remove(fdel)
        caps = caps[1:]
        cap = None
        _замкнуть_позже = True
    else:
        _замкнуть_позже = False
    if cap is not None:
        caps.append((cap, prev_rh, +1.0))

    # СМЫСЛ ОКРУЖНОСТЕЙ — ПО ПОСТРОЕНИЮ (S2, Fable). В схеме «на крышке» первый пояс держит оба
    # коэджа True (обе окружности обходятся по +t), остальные пояса — False/True. Значит для
    # обхода с материалом слева ВСЕ окружности, кроме первой, должны иметь ОБРАТНЫЙ смысл —
    # ровно как верхний обод в make_cylinder_brep. Без вердиктов и проб: правило вытекает из
    # порядка операторов. (Прежний единый смысл делал первый пояс наполовину против материала;
    # у тел с полюсом в начале первой окружности нет и первый пояс — обычный False/True.)
    order = list(circles.items())              # dict сохраняет порядок создания: первая — C_0
    for k, (_vid, (e, rh)) in enumerate(order):
        _set_circle(e, a_o, a_d, perp, second, rh)
        первая = (k == 0 and abs(chain[0][0]) > _EPS_AXIS)
        if not первая:
            c = e.curve
            c.v_dir = _v(c.v_dir) * -1.0
            if getattr(c, "axis", None) is not None:
                c.axis = _v(c.axis) * -1.0
            e.t0 = e.t1 = None
            align_edge_curve(e)
    for e, ra, rb in seams:
        pa, pb = pt3(ra), pt3(rb)
        e.curve = Line(pa, pb - pa)
        e.t0, e.t1 = 0.0, (pb - pa).length()
        e.flags.add("seam")
    # ОРИЕНТАЦИЯ ПОЯСА — ИЗ ПРОФИЛЯ (S2, Fable): интерьер профиля слева от ребра CCW-контура
    # (замкнутого; открытая цепочка замыкается по оси). Естественная нормаль поверхности пояса
    # (цилиндр/конус — радиально наружу, плоскость — +a_d) против направления «в материал» →
    # `orientation=False`. Расточка (внутренний цилиндр) и нижнее кольцо иначе смотрят внутрь.
    poly = list(chain)
    if abs(poly[0][0] - poly[-1][0]) < 1e-9 and abs(poly[0][1] - poly[-1][1]) < 1e-9 and len(poly) > 2:
        poly = poly[:-1]                                  # замкнутый профиль вне оси
    else:
        # открытая цепочка (profile_points отбросил отрезки на оси и торцевые): область материала
        # замыкается ЧЕРЕЗ ОСЬ — торцы и ось достраивают полигон
        if abs(poly[-1][0]) > _EPS_AXIS:
            poly.append((0.0, poly[-1][1]))
        if abs(poly[0][0]) > _EPS_AXIS:
            poly.append((0.0, poly[0][1]))
    A2 = 0.0
    for i in range(len(poly)):
        r1_, h1_ = poly[i]; r2_, h2_ = poly[(i + 1) % len(poly)]
        A2 += r1_ * h2_ - r2_ * h1_
    ccw = A2 > 0
    for f, ra, rb in bands:
        (r0, h0), (r1, h1) = ra, rb
        dr, dh = r1 - r0, h1 - h0
        inr, inh = (-dh, dr) if ccw else (dh, -dr)      # «в материал» в (r,h)
        if abs(r1 - r0) < 1e-12:
            f.surface = CylinderSurface(origin=a_o + a_d * min(h0, h1), axis=a_d,
                                        radius=abs(r0))
            f.orientation = inr < 0                     # материал внутри радиуса → наружная нормаль +r
        elif abs(h1 - h0) < 1e-12:
            f.surface = PlaneSurface(origin=a_o + a_d * h0, normal=a_d)
            f.orientation = inh < 0                     # материал ниже плоскости → нормаль +a_d
        else:
            (rl, hl), (rh_, hh) = (ra, rb) if h0 < h1 else (rb, ra)
            f.surface = ConeSurface(origin=a_o + a_d * hl, axis=a_d,
                                    radius1=abs(rl), radius2=abs(rh_), height=(hh - hl))
            f.orientation = inr < 0
    for f, rh, sgn in caps:
        f.surface = PlaneSurface(origin=a_o + a_d * rh[1], normal=a_d * sgn)
    for e in brep.all_edges():
        if e.v_start is e.v_end and e.t0 is None:
            align_edge_curve(e)
    if _замкнуть_позже:
        _brep_sew_coincident(brep)
        _brep_weld_vertices(brep)
    brep_normalize(brep)
    return brep


def _set_circle(edge, a_o, a_d, perp, second, rh):
    """Замкнутое ребро-окружность у вершины профиля."""
    r, hgt = rh
    c = a_o + a_d * hgt
    edge.curve = Circle(c, abs(r), a_d, perp, second)
    edge.t0, edge.t1 = 0.0, 2.0 * math.pi


def _segment_between(chain, lo, hi, tol=1e-6):
    for i in range(len(chain) - 1):
        a, b = chain[i], chain[i + 1]
        l2, h2 = min(a[1], b[1]), max(a[1], b[1])
        if abs(l2 - lo) < tol and abs(h2 - hi) < tol:
            return (a, b)
    return None


@armed(size_of=lambda chain, pl, o, d, ang, seg=None, *a, **k: len(chain) * max(1, int(seg or 1)))
def revolve_sector(chain, plane, axis_o2, axis_d2, angle, seg=None):
    """§4.2 гейт 11 — вращение профиля на сектор 0 < angle < 360°.

    **Сектор — это ВРАЩАТЕЛЬНЫЙ SWEEP профильной грани** (Fable #18), а не «полный оборот минус
    клин». Буквально `Extrude NEW`, у которого вершины уезжают ПОВОРОТОМ:
      • профильная грань — стартовый торец, её повёрнутая копия — конечный: две НАСТОЯЩИЕ
        плоские грани;
      • каждое ребро профиля даёт боковую грань; поверхность по типу ребра — ∥ оси → цилиндр,
        ⊥ оси → плоскость, наклон → конус;
      • ни швов, ни замкнутых рёбер, ни булеанов.
    Путь «оборот минус клин» отброшен обоснованно: он требует четырёх образующих реза на каждой
    цилиндрической грани, трёх веток инструмента и управления положением шва — всё ради того,
    чтобы избежать топологии, которая ПРОЩЕ, чем у `revolve_360`. Класс, где мы горели трижды,
    это ЗАМЫКАНИЕ; здесь его нет.

    Дуга разбивается на `seg` шагов: каждый шаг — отдельный sweep, поэтому боковые грани
    получаются плоскими фасетами. Это осознанный компромисс первой версии: аналитические
    цилиндр/конус на боковинах — следующий шаг (назначение поверхностей по типу ребра).
    """
    if len(chain) < 2:
        raise UnsupportedError("Revolve: the profile is shorter than two vertices", code="PROFILE_EMPTY",
                               hint="needs at least one segment off the axis")
    a = float(angle)
    if not (0.0 < a < 2.0 * math.pi - 1e-9):
        raise UnsupportedError(
            "Revolve: sector out of range (0, 360)", code="ANGLE_OUT_OF_RANGE",
            hint="build a full turn with revolve_360 — otherwise the ends would coincide")
    # Профиль, касающийся оси (S2, Fable): допустим. Sweep даёт у вершин на оси вырожденные
    # шпильки нулевой длины, а у отрезка НА оси — вырожденную грань; после sweep они схлопываются
    # `lkev`/`lkef` (см. ниже), и торцы сходятся на оси общим ребром.

    # шаг по умолчанию — как у дуг в тесселяции (0.2 рад ≈ 32 сегмента на круг), а не 0.35:
    # на 120° это 11 фасет вместо 6, гранёность на рендере уже не читается. Настоящее
    # решение — гладкие цилиндры (см. выше), это временная мера с честным числом.
    n = int(seg) if seg else max(3, int(math.ceil(a / 0.2)))
    ox, oy = axis_o2
    dx, dy = axis_d2
    dl = math.hypot(dx, dy)
    dx, dy = dx / dl, dy / dl
    a_o = plane.to_world(ox, oy)
    a_d = plane.to_world(ox + dx, oy + dy) - a_o
    a_d = a_d * (1.0 / a_d.length())
    perp = plane.to_world(ox - dy, oy + dx) - a_o
    perp = perp * (1.0 / perp.length())
    second = a_d.cross(perp)

    # стартовый торец: профиль в плоскости, проходящей через ось.
    # Замкнутая цепочка (профиль не касается оси) приходит с повторённой первой точкой —
    # замыкающее ребро даёт lmef, повтор убираем (иначе нулевая прямая).
    chain = list(chain)
    if len(chain) > 2 and abs(chain[0][0] - chain[-1][0]) < 1e-9 and abs(chain[0][1] - chain[-1][1]) < 1e-9:
        chain = chain[:-1]
    else:
        # ОТКРЫТАЯ ЦЕПОЧКА (profile_points срезал отрезки на оси и торцы под cap-stepping): для
        # sweep нужен ПОЛНЫЙ замкнутый профиль — замыкаем через ось: торцы (r→0 на той же высоте)
        # и отрезок оси. Вершины на оси дадут вырожденные шпильки, отрезок оси — вырожденную
        # грань; их схлопывает lkev/lkef после sweep.
        if abs(chain[-1][0]) > _EPS_AXIS:
            chain.append((0.0, chain[-1][1]))
        if abs(chain[0][0]) > _EPS_AXIS:
            chain.append((0.0, chain[0][1]))
        # два подряд полюса на одной высоте — это одна точка
        cl = []
        for q in chain:
            if cl and abs(cl[-1][0] - q[0]) < 1e-9 and abs(cl[-1][1] - q[1]) < 1e-9:
                continue
            cl.append(q)
        if len(cl) > 1 and abs(cl[0][0] - cl[-1][0]) < 1e-9 and abs(cl[0][1] - cl[-1][1]) < 1e-9:
            cl = cl[:-1]
        chain = cl
    точки = []
    for r, hgt in chain:
        точки.append(a_o + a_d * hgt + perp * r)
    p0 = точки[0]
    solid, v0, face = mvfs((p0.x, p0.y, p0.z))
    brep = BRep([solid])
    he = face.loops[0].coedges[0]
    пред = v0
    for p in точки[1:]:
        e, пред = lmev(_ce_from(face.loops[0], пред), _ce_from(face.loops[0], пред),
                       (p.x, p.y, p.z))
    # замкнуть контур торца
    he_a = _ce_from(face.loops[0], v0)
    he_b = _ce_from(face.loops[0], пред)
    if he_a is None or he_b is None:
        raise UnsupportedError("Revolve sector: the end contour was not assembled",
                               code="REVOLVE_TOPOLOGY", hint="the profile must be a simple chain")
    торец, _e = lmef(he_b, he_a)

    вершины_торца = set(ce.start_vertex() for ce in торец.loops[0].coedges)

    def поворот(p, t):
        d3 = p - a_o
        h = d3.dot(a_d)
        rad = d3 - a_d * h
        return a_o + a_d * h + rad * math.cos(t) + a_d.cross(rad) * math.sin(t)

    # ⏸ ГЛАДКАЯ ВЕРСИЯ (один шаг + дуги + цилиндры/конусы) НАПИСАНА И ОТКАЧЕНА: структура
    # выходит правильной (2 цилиндра вместо 6 фасет, замкнутых рёбер 0, герметично), но
    # тесселяция берёт НЕ ТОТ ДИАПАЗОН дуги — объём +330 % на 90° и −52 % на 270°, гейт
    # 28 → 17. Похоже на ту же размотку периода, что чинилась в CAD-56: дуга t∈[0,a], а
    # параметризация цилиндра v∈[−π,π]. Чинить отдельным заходом, с замером uv-полигона
    # боковины. См. журнал CAD-65.
    нач_норм = a_d.cross(perp)
    торец.surface = PlaneSurface(origin=точки[0], normal=нач_норм)
    face.surface = PlaneSurface(origin=точки[0], normal=нач_норм * -1.0)
    # ГЛАДКАЯ ВЕРСИЯ (S2, Fable): ОДИН sweep на весь угол. Шпильки — ДУГИ окружностей (центр на
    # оси, окно [0, a]), верхние копии рёбер профиля — повёрнутые прямые, боковины —
    # цилиндр/плоскость/конус по типу ребра профиля. Откат прежней гладкой версии («тесселяция
    # берёт не тот диапазон дуги») закрыт инвариантом I8: окно дуги теперь от вершины ребра.
    боковины = sweep_face(торец, lambda p: поворот(p, a))
    # СХЛОПЫВАНИЕ ВЫРОЖДЕННОГО НА ОСИ (S2): (а) рёбра нулевой длины (шпильки вершин на оси) —
    # lkev: верхняя копия вершины вливается в исходную; (б) грань, выметенная отрезком НА оси, —
    # 2-угольник из двух совпадающих прямых → lkef одного ребра: торцы делят ребро оси напрямую.
    eps_len = 1e-9 * max(1.0, max(p.length() for p in точки))
    for e in list(brep.all_edges()):
        if e.v_start is not e.v_end and (e.v_end.point - e.v_start.point).length() < eps_len and e.coedges:
            he = e.coedges[0]
            # убить ту вершину, что НОВАЯ (не из стартового торца): mate.start остаётся
            lkev(he if he.start_vertex() not in вершины_торца else he.mate, brep)
    for f in list(brep.faces()):
        cs = [ce for lp in f.loops for ce in lp.coedges]
        if len(cs) == 2 and cs[0].edge is not cs[1].edge and \
                {cs[0].edge.v_start, cs[0].edge.v_end} == {cs[1].edge.v_start, cs[1].edge.v_end}:
            # убить именно 2-угольник: lkef удаляет грань mate.loop → передаём коэдж СОСЕДА
            lkef(cs[0].mate, brep)
            if f in боковины:
                боковины.remove(f)
    кон_норм = поворот(a_o + нач_норм, a) - a_o
    торец.surface = PlaneSurface(origin=поворот(точки[0], a), normal=кон_норм)

    def _rh(p):
        d3 = p - a_o
        h = d3.dot(a_d)
        return (d3 - a_d * h), h

    for e in brep.all_edges():
        if e.curve is not None:
            continue
        p1, p2 = e.v_start.point, e.v_end.point
        rad1, h1 = _rh(p1); rad2, h2 = _rh(p2)
        if abs(h1 - h2) < 1e-9 and abs(rad1.length() - rad2.length()) < 1e-9 and (p2 - p1).length() > 1e-12:
            # ЕДИНАЯ ПАРАМЕТРИЗАЦИЯ ВСЕХ ДУГ (S2): репер оси (perp, a_d×perp — CCW), окно по фазам
            # концов; какая из двух дуг — по фактической середине поворота. Разные реперы на
            # разных дугах ломали меридианный тест (_cyl_face_contains сравнивает фазы дуг).
            r = rad1.length()
            u_ref = perp; v_ref = a_d.cross(perp)
            c = Circle(a_o + a_d * h1, r, a_d, u_ref, v_ref)
            def ph(q):
                dq = q - (a_o + a_d * h1)
                return math.atan2(dq.dot(v_ref), dq.dot(u_ref))
            ta, tb = ph(p1), ph(p2)
            pm = поворот(p1, 0.5 * a) if (поворот(p1, a) - p2).length() < 1e-6 * max(1.0, r) else поворот(p2, 0.5 * a)
            tm = ph(pm)
            while tb <= ta + 1e-12: tb += 2.0 * math.pi
            while tm <= ta + 1e-12: tm += 2.0 * math.pi
            if tm > tb + 1e-9:                      # CCW от p1 не через середину → идём от p2
                ta, tb = ph(p2), ph(p1)
                while tb <= ta + 1e-12: tb += 2.0 * math.pi
            e.curve = c
            e.t0, e.t1 = ta, tb
        else:
            e.curve = Line(p1, p2 - p1)
            e.t0, e.t1 = 0.0, (p2 - p1).length()
    # ориентация профиля (r,h): знак площади → интерьер слева (CCW) или справа (CW) от ребра
    A2 = 0.0
    for i in range(len(chain)):
        r1, h1 = chain[i]; r2, h2 = chain[(i + 1) % len(chain)]
        A2 += r1 * h2 - r2 * h1
    ccw = A2 > 0
    for sf in боковины:
        if sf.surface is not None:
            continue
        sf.surface = _поверхность_сектора(sf, a_o, a_d)
        # ОРИЕНТАЦИЯ БОКОВИНЫ ИЗ ПРОФИЛЯ (S2): естественная нормаль поверхности (цилиндр/конус —
        # радиально наружу, плоскость — +a_d) против направления «в материал» = левая нормаль
        # ребра профиля для CCW-контура. Внутренний цилиндр трубы, нижнее кольцо — orientation=False.
        # Ребро профиля боковины — Line-ребро в стартовом торце: концы на разных (r,h).
        base = None
        for lp in sf.loops:
            for ce in lp.coedges:
                e = ce.edge
                if type(e.curve).__name__ == "Line":
                    q1, q2 = e.v_start.point, e.v_end.point
                    if (q2 - q1).length() < 1e-12:
                        continue
                    if base is None:
                        base = (q1, q2)
                    break
        if base is None:
            continue
        q1, q2 = base
        d1 = q1 - a_o; h1 = d1.dot(a_d); r1 = (d1 - a_d * h1).length()
        d2 = q2 - a_o; h2 = d2.dot(a_d); r2 = (d2 - a_d * h2).length()
        # направление ребра в (r,h) и «в материал» (левая нормаль для CCW)
        dr, dh = r2 - r1, h2 - h1
        # ребро могло прийти в любом направлении относительно обхода профиля — согласуем с цепочкой
        for i in range(len(chain)):
            a1, b1 = chain[i]; a2, b2 = chain[(i + 1) % len(chain)]
            if abs(a1 - r1) < 1e-9 and abs(b1 - h1) < 1e-9 and abs(a2 - r2) < 1e-9 and abs(b2 - h2) < 1e-9:
                break
            if abs(a1 - r2) < 1e-9 and abs(b1 - h2) < 1e-9 and abs(a2 - r1) < 1e-9 and abs(b2 - h1) < 1e-9:
                dr, dh = -dr, -dh
                break
        inr, inh = (-dh, dr) if ccw else (dh, -dr)      # в материал
        tname = type(sf.surface).__name__
        if tname == "PlaneSurface":
            nat = (0.0, 1.0)
        else:
            nat = (1.0, 0.0)                              # цилиндр/конус: радиально наружу
        sf.orientation = (nat[0] * inr + nat[1] * inh) < 0
    brep_normalize(brep)
    return brep


def _поверхность_боковины(sf, a_o, a_d):
    """Поверхность боковой грани сектора по типу породившего ребра профиля.

    Ребро ∥ оси → ЦИЛИНДР (радиус = расстояние до оси), ⊥ оси → ПЛОСКОСТЬ (сектор кольца),
    наклонное → КОНУС. Это таблица §4.2; здесь она применяется к фасете одного шага sweep,
    поэтому цилиндр/конус получаются точными, а плоскость сектора — приближением дуги хордой
    (осознанно: шаг задаётся `seg`).
    """
    точки = [ce.start_vertex().point for lp in sf.loops for ce in lp.coedges]
    if len(точки) < 3:
        return PlaneSurface(origin=точки[0] if точки else a_o, normal=a_d)
    # радиусы и высоты вершин относительно оси
    рад = []
    выс = []
    for p in точки:
        d3 = p - a_o
        h = d3.dot(a_d)
        выс.append(h)
        рад.append((d3 - a_d * h).length())
    dr = max(рад) - min(рад)
    dh = max(выс) - min(выс)
    центр = точки[0]
    for p in точки[1:]:
        центр = центр + p
    центр = центр * (1.0 / len(точки))
    # ФАСЕТА ОДНОГО ШАГА — ПЛОСКАЯ, и поверхность обязана быть плоскостью. Назначать здесь
    # цилиндр нельзя: тесселяция построила бы по нему ДУГУ, а вершины фасеты лежат на ХОРДЕ —
    # тело раздувается (замер: объём +42 % на всех углах, 600 промахов CSG из 2500).
    # Аналитические цилиндр/конус на боковинах возможны только при sweep ОДНИМ шагом на весь
    # угол, и это следующая версия: тогда рёбра станут дугами, а не прямыми.
    # ФАСЕТА ОДНОГО ШАГА — ПЛОСКАЯ (см. выше про откаченную гладкую версию)
    if dh < 1e-9 and dr > 1e-9:
        return PlaneSurface(origin=центр, normal=a_d)
    # общий случай: плоская фасета — нормаль по трём точкам
    n = (точки[1] - точки[0]).cross(точки[2] - точки[0])
    if n.length() < 1e-12:
        n = a_d
    return PlaneSurface(origin=центр, normal=n)


def _поверхность_сектора(sf, a_o, a_d):
    """Поверхность боковины ГЛАДКОГО сектора по типу породившего ребра профиля (§4.2):
    ∥ оси → цилиндр; ⊥ оси → плоскость (сектор кольца); наклонное → конус. Ребро профиля —
    единственное Line-ребро петли, у которого концы на РАЗНЫХ дугах (r или h различаются)."""
    точки = [ce.start_vertex().point for lp in sf.loops for ce in lp.coedges]
    рад = []; выс = []
    for p in точки:
        d3 = p - a_o; h = d3.dot(a_d)
        выс.append(h); рад.append((d3 - a_d * h).length())
    r_lo, r_hi = min(рад), max(рад); h_lo, h_hi = min(выс), max(выс)
    if r_hi - r_lo < 1e-9:                         # ∥ оси → цилиндр
        return CylinderSurface(origin=a_o, axis=a_d, radius=r_lo)
    if h_hi - h_lo < 1e-9:                         # ⊥ оси → плоскость
        return PlaneSurface(origin=a_o + a_d * h_lo, normal=a_d)
    # наклонное → конус: r линейно по h между (h_lo, r(h_lo)) и (h_hi, r(h_hi))
    r_at_lo = [r for r, h in zip(рад, выс) if abs(h - h_lo) < 1e-9][0]
    r_at_hi = [r for r, h in zip(рад, выс) if abs(h - h_hi) < 1e-9][0]
    return ConeSurface(origin=a_o + a_d * h_lo, axis=a_d, radius1=r_at_lo, radius2=r_at_hi,
                       height=h_hi - h_lo)


