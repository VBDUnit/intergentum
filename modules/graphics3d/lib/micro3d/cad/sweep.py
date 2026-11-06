# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""cad.sweep — выдавливание грани с НАЗНАЧЕНИЕМ поверхностей (ТЗ v2.1 §4.1).

`brep.euler.sweep_face` даёт топологию; здесь на боковые грани навешивается аналитика:
- ребро `Line`   → `PlaneSurface`
- ребро `Circle` (дуга) → `CylinderSurface` (центр дуги, ось = вектор выдавливания)
- замкнутая окружность → ОДНА цилиндрическая грань со швом (как `make_cylinder_brep`)

Без этого боковина цилиндра осталась бы без поверхности, и всё, что читает `face.surface`
(классификация, тесселяция, нормали, булеан), сломалось бы.
"""
from ..core.limits import armed
import math

from ..brep.align import brep_normalize, brep_align_geometry
from ..core.errors import UnsupportedError
from ..core.linalg import Vec3
from ..geom.curve import Line, Circle
from ..geom.surface import PlaneSurface, CylinderSurface, ConeSurface
from ..brep.query import _face_representative_point, _point_in_brep_solid
from ..core.constants import _PMC_IN
from ..brep.euler import sweep_face


def _v(p):
    return p if isinstance(p, Vec3) else Vec3(*p)


@armed(size_of=lambda br, f, *a, **k: sum(len(l.coedges) for l in f.loops))
def extrude_face(brep, face, d, tag_prefix=None, tags=None):
    """Выдавить грань на вектор d и назначить поверхности боковым граням.

    Возвращает список созданных боковых граней. `face` становится верхней (её поверхность
    переносит сам `sweep_face`), нижняя остаётся на месте.

    `tags` — словарь `id(face) → set(имён)`, живущий ОДИН ПРОХОД вычисления стека (§6,
    решение Fable #5: теги — provenance, а не состояние тела; в `BFace` их класть нельзя,
    у него `__slots__`, да и хранить их там запрещено регламентом).
    """
    dv = _v(d)
    if dv.length() < 1e-12:
        raise UnsupportedError("выдавливание на нулевую длину",
                               code="EXTRUDE_ZERO_DEPTH",
                               hint="задайте depth ≠ 0")
    # нормаль F ДО sweep: петля F обходит материал слева относительно неё; _fix_top_bottom
    # потом может переставить нормаль крышки, а правило для боковин опирается на исходную
    n_F0 = None
    if face.surface is not None and hasattr(face.surface, "normal"):
        n_F0 = _v(face.surface.normal) * (1.0 if face.orientation else -1.0)
    # тыльная грань ламины (NEW): все её рёбра — рёбра F; у ADD/CUT mate-грань — host с внешней
    # петлёй, её не трогаем
    F_edges = set(id(ce.edge) for lp in face.loops for ce in lp.coedges)
    back_faces = set()
    for lp in face.loops:
        for ce in lp.coedges:
            for c2 in ce.edge.coedges:
                if c2 is not ce and c2.loop is not None and c2.loop.face is not face:
                    bf = c2.loop.face
                    if all(id(x.edge) in F_edges for l2 in bf.loops for x in l2.coedges):
                        back_faces.add(bf)
    # NEW из ламины: выметается та грань, чья нормаль (материал слева) сонаправлена с d — тогда
    # после sweep она верх с обходом по определению, а тыльная — низ. Иначе верх обходил бы
    # материал справа, и это чинил бы только репар (REPAIR_COUNT).
    if n_F0 is not None and n_F0.dot(dv) < 0 and len(back_faces) == 1:
        bf = next(iter(back_faces))
        if bf.surface is not None and hasattr(bf.surface, "normal"):
            face, bf = bf, face
            back_faces = {bf}
            n_F0 = _v(face.surface.normal) * (1.0 if face.orientation else -1.0)
    sides = sweep_face(face, (dv.x, dv.y, dv.z))
    # ПЕТЛЯ ИЗ ОДНОГО ЗАМКНУТОГО РЕБРА (цилиндр из Circle2): lmef(scan.prev, scan.next.next)
    # отдаёт роли наоборот — «новая грань» = верхний диск (1 коэдж), а лента остаётся в `face`.
    # Приводим к контракту: face — верх, sides — боковины (по СТРУКТУРЕ, не по объекту).
    if len(sides) == 1 and sum(len(lp.coedges) for lp in sides[0].loops) == 1 \
            and sum(len(lp.coedges) for lp in face.loops) > 1:
        band = face
        face = sides[0]
        sides = [band]
        # поверхность верхнего диска — копия исходной плоскости, лента получит цилиндр ниже
        if band.surface is not None and hasattr(band.surface, "normal"):
            face.surface = PlaneSurface(origin=_v(band.surface.origin) + dv,
                                        normal=_v(band.surface.normal))
            face.orientation = band.orientation
            band.surface = None
    center = _body_center(brep, dv)
    # НЕ доверяем тому, какую поверхность грань унаследовала от ламины: у замкнутой окружности
    # sweep_face отдаёт боковину с PlaneSurface профиля, а верхнюю крышку — вовсе без
    # поверхности. Тип грани определяем ПО ГЕОМЕТРИИ: боковина — та, чьи вершины разнесены
    # вдоль направления выдавливания.
    du = dv * (1.0 / dv.length())
    # Рёбра ВЕРХНЕЙ копии профиля sweep создаёт без геометрии. Достраиваем ОТДЕЛЬНЫМ проходом
    # по всему телу: если делать это внутри цикла по граням, верхняя крышка не попадает
    # (у неё нет `spans`), и её дуги остаются пустыми — грань не триммится, CSG врёт.
    _rebuild_top_curves(brep, dv, du, sides)
    # ВАЖНО для ADD/CUT на грани: трогаем ТОЛЬКО грани выдавленной части. Обход всего тела
    # ломает уже существующие грани хозяина — верх плиты принимался за «верх» новой призмы,
    # его origin уезжал наверх, а поверхности переназначались задвоенно.
    # В touched входят и грани-ПРООБРАЗЫ (нижние торцы): при NEW нижняя грань ламины
    # остаётся на месте, но её нормаль тоже надо развернуть наружу. При ADD/CUT прообраз —
    # это host, он уже верен и в touched не попадёт (у него другая петля).
    touched = set(id(x) for x in (sides or ())) | {id(face)}
    for f in brep.faces():
        if id(f) in touched or not isinstance(f.surface, PlaneSurface):
            continue
        lp = f.outer_loop()
        if lp is None or not lp.coedges:
            continue
        vs = [_v(ce.start_vertex().point) for ce in lp.coedges]
        pc = Vec3(sum(v.x for v in vs) / len(vs), sum(v.y for v in vs) / len(vs),
                  sum(v.z for v in vs) / len(vs))
        # прообраз выдавленной грани: лежит на нижнем конце и имеет ту же проекцию
        if abs((pc - center).dot(du) + (dv.length() * 0.5)) < 1e-6:
            touched.add(id(f))
    for f in list(brep.faces()):
        if id(f) not in touched:
            continue
        lp = f.outer_loop()
        if lp is None or not lp.coedges:
            continue
        us = [(_v(ce.start_vertex().point) - center).dot(du) for ce in lp.coedges]
        spans = (max(us) - min(us)) > 1e-7
        if spans:
            f.surface = None                # переназначим как боковину
            _assign_side_surface(f, dv, brep, center)
        elif f.surface is None or not isinstance(f.surface, PlaneSurface):
            o = _v(lp.coedges[0].start_vertex().point)
            f.surface = PlaneSurface(origin=o, normal=du)
    for i, sf in enumerate(sides or ()):
        if tag_prefix and tags is not None:
            tags.setdefault(id(sf), set()).add("%s.side_%d" % (tag_prefix, i))
    _fix_top_bottom(brep, face, dv, tag_prefix, tags, center, touched)
    # ОРИЕНТАЦИЯ БОКОВИН — ПО ОПРЕДЕЛЕНИЮ (S3, Fable), не пробой точки: наружная нормаль
    # боковины = t × n_F, где t — обход базового ребра коэджем боковины, n_F — нормаль
    # выметаемой грани (её петля обходит материал слева). Не зависит от направления d: у
    # бобышки и у кармана материал стенки — по одну сторону базовой петли. Проба точки
    # (_orient_normals_outward) на арочных стенках паза давала стенки «наружу от оси».
    n_F = n_F0 if n_F0 is not None else du
    brep_align_geometry(brep)       # I8 ДО правила: касательные рёбер должны идти v_start→v_end
    # КРЫШКИ — ПО ОПРЕДЕЛЕНИЮ: F после sweep смотрит по n_F0 (у бобышки/NEW — верх, у кармана —
    # дно; в обоих случаях материал за ней), тыльная грань ламины — по −n_F0
    def _set_plane_dir(f, want):
        srf = f.surface
        if srf is None or not hasattr(srf, "normal"):
            return
        nn = _v(srf.normal)
        if nn.length() < 1e-15:
            return
        f.orientation = nn.dot(want) > 0
    _set_plane_dir(face, n_F)
    for bf in back_faces:
        _set_plane_dir(bf, n_F * -1.0)
    for sf in sides or []:
        if sf.surface is None:
            continue
        # ребро боковины, общее с ВЫМЕТАЕМОЙ гранью (она уехала наверх): обход берём коэджем
        # самой F — это её петля обходит материал слева; коэдж боковины на нижнем ребре шёл бы
        # так же, на верхнем — наоборот, поэтому ссылаться на «базовое ребро» ненадёжно
        ceF = None
        for lp in sf.loops:
            for c in lp.coedges:
                e = c.edge
                if e is None:
                    continue
                for c2 in e.coedges:
                    if c2 is not c and c2.loop is not None and c2.loop.face is face:
                        ceF = c2
                        break
                if ceF is not None:
                    break
            if ceF is not None:
                break
        if ceF is None or ceF.edge.curve is None or ceF.edge.t0 is None:
            continue
        e = ceF.edge
        tm = 0.5 * (float(e.t0) + float(e.t1))
        pm = e.curve.point(tm)
        t = _v(e.curve.tangent(tm)) * (1.0 if ceF.orientation else -1.0)
        if t.length() < 1e-15:
            continue
        # из материала в воздух: у добавляемой призмы (d·n>0) материал ВНУТРИ области → наружу =
        # t×n; у вырезаемой (карман, d·n<0) материал СНАРУЖИ области → наружу = −(t×n)
        outward = t.cross(n_F) * (1.0 if dv.dot(n_F) > 0 else -1.0)
        srf = sf.surface
        tn = type(srf).__name__
        if tn == "PlaneSurface":
            nat = _v(srf.normal)
        elif tn in ("CylinderSurface", "ConeSurface"):
            o = _v(srf.origin); ax = _v(srf.axis); ax = ax * (1.0 / ax.length())
            rad = pm - o - ax * ((pm - o).dot(ax))
            if rad.length() < 1e-12:
                continue
            nat = rad
        else:
            continue
        sf.orientation = nat.dot(outward) > 0
    brep_normalize(brep)
    return sides or []


def _orient_normals_outward(brep, probe=0.02):
    """Развернуть нормали граней НАРУЖУ — по факту, а не по центроиду тела.

    Ориентация «от центроида» верна только для ВЫПУКЛЫХ тел. У Г-, П-, Т-профиля (то есть у
    большинства кронштейнов) центроид лежит не там, и часть нормалей смотрит внутрь: замер —
    прямоугольный профиль 0 неверных, Г-профиль 2 из 8. Дальше это отравляет всё, что читает
    нормаль: сверление уходит в материал, классификация врёт.

    Проба: точка чуть снаружи вдоль нормали обязана быть ВНЕ тела. Чётность ray-cast от
    ориентации граней не зависит, поэтому проверка корректна и на ещё не выправленном теле.
    """
    for f in brep.faces():
        s = f.surface
        if not isinstance(s, PlaneSurface):
            continue                       # у квадрик нормаль вычисляется радиально, не хранится
        try:
            p = _face_representative_point(f)
        except Exception:
            p = None
        if p is None:
            continue
        n = _v(s.normal if hasattr(s.normal, "x") else tuple(s.normal))
        nl = n.length()
        if nl < 1e-12:
            continue
        n = n * (1.0 / nl)
        scale = max(1.0, (p - _v(s.origin)).length())
        if _point_in_brep_solid(p + n * (probe * scale), brep, 1e-9) == _PMC_IN:
            n = n * -1.0
            s.normal = n if hasattr(s.normal, "x") else (n.x, n.y, n.z)


def _base_edge_of_side(sf, brep=None):
    """Ребро исходного профиля у боковой грани: то, что несёт Line/Circle из эскиза.

    Частный случай замкнутой окружности: у боковины цилиндра ОДНО ребро — шов, созданный
    sweep'ом (без кривой). Сама окружность осталась на торце, поэтому её ищем по телу:
    у профиля-круга она единственная sketch-кривая типа Circle."""
    best = None
    for lp in sf.loops:
        for ce in lp.coedges:
            e = ce.edge
            if e is None:
                continue
            if e.curve is not None and "sketch" in getattr(e, "flags", ()):
                return e                     # ребро исходного профиля — приоритет
            if best is None and e.curve is not None:
                best = e
    if best is None and brep is not None:
        for e in brep.all_edges():
            if e.curve is not None and "sketch" in getattr(e, "flags", ()) \
                    and isinstance(e.curve, Circle):
                return e
    return best


def _assign_side_surface(sf, dv, brep=None, ref_center=None):
    """Боковой грани — поверхность по типу породившего ребра (§4.1)."""
    if sf.surface is not None:
        return
    e = _base_edge_of_side(sf, brep)
    c = getattr(e, "curve", None) if e is not None else None
    if isinstance(c, Circle):
        # origin цилиндра — центр дуги; axis — направление выдавливания. Vec3, не кортежи:
        # ядро (query/tess/классификация) работает с Vec3-арифметикой.
        # origin сдвигаем к СЕРЕДИНЕ выдавленной боковины: у плоскостей та же история —
        # origin, оставшийся в плоскости профиля, уводит _face_representative_point
        # на чужую высоту, и классификация врёт при верной геометрии
        # ось ОБЯЗАНА быть единичной: dv несёт ещё и длину выдавливания, а параметризация
        # CylinderSurface от ненормированной оси ломается (rep-точка не находится вовсе)
        du = dv * (1.0 / dv.length())
        sf.surface = CylinderSurface(origin=_v(c.center), axis=du, radius=c.radius)
        return
    if isinstance(c, Line):
        a = _v(e.v_start.point)
        b = _v(e.v_end.point)
        n = (b - a).cross(dv)
        if n.length() < 1e-12:
            raise UnsupportedError(
                "ребро профиля параллельно направлению выдавливания — грань вырождена",
                code="OBLIQUE_UNSUPPORTED",
                hint="выдавливание идёт только по ±нормали плоскости эскиза")
        n = n * (1.0 / n.length())
        # знак (b−a)×dv зависит от направления обхода контура → ориентируем ПО ФАКТУ:
        # нормаль должна смотреть от центроида тела наружу
        if ref_center is not None:
            mid = (a + b) * 0.5 + dv * 0.5
            if n.dot(mid - ref_center) < 0:
                n = n * -1.0
        sf.surface = PlaneSurface(origin=a, normal=n)
        return
    raise UnsupportedError(
        "боковая грань: не определено, какой поверхностью её накрыть",
        code="EXTRUDE_NO_SURFACE",
        hint="ребро профиля должно нести Line или Circle")


def _rebuild_top_curves(brep, dv, du, sides=None):
    """Верхним рёбрам — геометрия прообраза снизу, ПО ПОСТРОЕНИЮ (S3, Fable): в каждой
    боковине sweep'а базовое и верхнее рёбра лежат вместе, верхнее = базовое, сдвинутое на dv.
    Поиск «двойника по концам» ненадёжен: у линзы из двух дуг оба ребра соединяют ОДНУ пару
    вершин, и верхняя копия получала не ту дугу. Замкнутое базовое ребро (обод) наверху
    получает ОБРАТНЫЙ смысл: боковина держит оба коэджа обода одним флагом (как у примитива
    цилиндра), а обход с материалом слева требует противоположных направлений."""
    done = set()
    for sf in list(sides or []) + [f for f in brep.faces() if f not in (sides or [])]:
        es = [ce.edge for lp in sf.loops for ce in lp.coedges]
        base = None
        for e in es:
            if e.curve is not None:
                base = e
                break
        if base is None:
            continue
        a, b = _v(base.v_start.point) + dv, _v(base.v_end.point) + dv
        closed = base.v_start is base.v_end
        for e in es:
            if e is base or e.curve is not None or id(e) in done:
                continue
            if closed:
                if e.v_start is not e.v_end:
                    continue
                if (_v(e.v_start.point) - a).length() > 1e-7:
                    continue
            else:
                p0, p1 = _v(e.v_start.point), _v(e.v_end.point)
                if not ((p0 - a).length() < 1e-7 and (p1 - b).length() < 1e-7) and \
                        not ((p0 - b).length() < 1e-7 and (p1 - a).length() < 1e-7):
                    continue
            c = _shift_curve(base.curve, dv)
            if c is None:
                continue
            if closed and isinstance(c, Circle):
                # смысл верхнего обода — по ФЛАГАМ ленты: обход с материалом слева требует, чтобы
                # ободы шли в противоположные стороны; при ОДИНАКОВЫХ флагах коэджей ленты —
                # обратный смысл, при разных (роли lmef наоборот у петли из одного ребра) — тот же
                fb = ft = None
                for ce in [c_ for lp in sf.loops for c_ in lp.coedges]:
                    if ce.edge is base:
                        fb = ce.orientation
                    elif ce.edge is e:
                        ft = ce.orientation
                if fb is not None and ft is not None and fb == ft:
                    c = Circle(c.center, c.radius, _v(c.axis) * -1.0, c.u_dir, _v(c.v_dir) * -1.0)
                e.curve = c
                e.t0 = e.t1 = None            # окно выставит align (полный период от вершины)
            else:
                e.curve = c
                e.t0, e.t1 = base.t0, base.t1
            done.add(id(e))
            break
    # вертикальные рёбра (шпильки sweep'а) — прямые вдоль выдавливания; у цилиндра такое
    # ребро ЕСТЬ ШОВ и в эталоне ядра несёт Line с флагом seam
    for e in brep.all_edges():
        if e.curve is not None:
            continue
        a, b = _v(e.v_start.point), _v(e.v_end.point)
        d = b - a
        L = d.length()
        if L < 1e-12 or (d - du * d.dot(du)).length() > 1e-7:
            continue                       # не вдоль оси выдавливания — не шпилька
        e.curve = Line(a, d * (1.0 / L))
        e.t0, e.t1 = 0.0, L
        if _is_seam_edge(brep, e):
            e.flags.add("seam")


def _is_seam_edge(brep, edge):
    """Шов: ребро, ОБА коэджа которого лежат в одной петле (как у боковины цилиндра)."""
    ces = list(edge.coedges)
    return len(ces) == 2 and ces[0].loop is ces[1].loop


def _twin_edge_below(brep, edge, du, exclude=None, used=None):
    """Ребро-прообраз: та же пара вершин, сдвинутая против направления выдавливания."""
    a, b = _v(edge.v_start.point), _v(edge.v_end.point)
    for o in brep.all_edges():
        if o is edge or o.curve is None or o is exclude:
            continue
        if used is not None and id(o) in used:
            continue
        oa, ob = _v(o.v_start.point), _v(o.v_end.point)
        # верхняя копия может идти в ОБРАТНОМ направлении (sweep не сохраняет порядок вершин),
        # поэтому проверяем обе ориентации; совпадение — по поперечной проекции и общему
        # положительному сдвигу вдоль оси выдавливания
        for p1, p2 in ((oa, ob), (ob, oa)):
            d1, d2 = a - p1, b - p2
            h1, h2 = d1.dot(du), d2.dot(du)
            if abs(h1 - h2) > 1e-7 or h1 < 1e-9:
                continue
            if (d1 - du * h1).length() < 1e-7 and (d2 - du * h2).length() < 1e-7:
                return o
    return None


def _shift_curve(curve, dv):
    """Копия кривой, сдвинутая на вектор выдавливания."""
    if isinstance(curve, Circle):
        return Circle(_v(curve.center) + dv, curve.radius,
                      curve.axis, curve.u_dir, curve.v_dir)
    if isinstance(curve, Line):
        # Line ядра — это (origin, direction), а не пара точек: сдвигаем только origin
        return Line(_v(curve.origin) + dv, curve.direction)
    return None


def _body_center(brep, dv):
    """Центроид вершин тела — опора для ориентации нормалей «наружу»."""
    pts = [v.point for v in brep.all_vertices()]
    if not pts:
        return Vec3(0, 0, 0)
    n = float(len(pts))
    return Vec3(sum(p.x for p in pts) / n, sum(p.y for p in pts) / n, sum(p.z for p in pts) / n)


def _fix_top_bottom(brep, top_face, dv, tag_prefix=None, tags=None, center=None,
                    touched=None):
    """Верх/низ: плоскости с ПРАВИЛЬНЫМИ нормалями (наружу тела) и теги start/end."""
    if center is None:
        center = _body_center(brep, dv)
    for f in brep.faces():
        if touched is not None and id(f) not in touched:
            continue
        s = f.surface
        if not isinstance(s, PlaneSurface):
            continue
        lp = f.outer_loop()
        if lp is None or not lp.coedges:
            continue
        # плоскость профиля: её нормаль коллинеарна dv
        n = _v(s.normal if hasattr(s.normal, "x") else tuple(s.normal))
        nl = n.length()
        if nl < 1e-12:
            continue
        n = n * (1.0 / nl)
        du = dv * (1.0 / dv.length())
        if abs(abs(n.dot(du)) - 1.0) > 1e-6:
            continue                          # это боковина, не торец
        # верх/низ — по среднему положению ВСЕХ вершин грани вдоль направления
        # выдавливания (одна вершина ненадёжна: у нижней грани и у верхней стартовый
        # коэдж может указывать на общую вершину шва)
        vs = [_v(ce.start_vertex().point) for ce in lp.coedges]
        pc = Vec3(sum(v.x for v in vs) / len(vs), sum(v.y for v in vs) / len(vs),
                  sum(v.z for v in vs) / len(vs))
        is_top = (pc - center).dot(du) > 0
        want = du if is_top else du * -1.0
        # origin поверхности обязан лежать НА грани: sweep уносит верхнюю грань, а origin
        # остаётся в плоскости профиля → _face_representative_point возвращает точку не с
        # той грани, и классификация/CSG врут при верной геометрии
        # origin ОБЯЗАН лежать на грани И быть её «внутренней» точкой. У КРУГЛОЙ грани
        # центроид вершин — это точка на ОБОДЕ (вершина одна, замкнутое ребро), и origin
        # уезжал туда: (2,0,4) вместо (0,0,4). Для операций это яд — координаты эскизов и
        # инструментов отсчитываются от origin (то же чинилось в Hole).
        ctr_face = pc
        if len(lp.coedges) == 1:
            e0 = lp.coedges[0].edge
            cc = getattr(getattr(e0, "curve", None), "center", None)
            if cc is not None:
                ctr_face = _v(cc)
        if abs((ctr_face - _v(s.origin)).dot(du)) > 1e-9 or \
                (ctr_face - _v(s.origin)).length() > 1e-9:
            s.origin = ctr_face if hasattr(s.origin, "x") else (ctr_face.x, ctr_face.y,
                                                                ctr_face.z)
        if n.dot(want) < 0:
            # нормаль хранится тем же типом, что положила поверхность (Vec3 либо кортеж) —
            # иначе _point_in_brep_solid и шейдинг спотыкаются о смену типа
            s.normal = want if hasattr(s.normal, "x") else (want.x, want.y, want.z)
        if tag_prefix and tags is not None:
            tags.setdefault(id(f), set()).add(
                "%s.%s" % (tag_prefix, "end" if is_top else "start"))
