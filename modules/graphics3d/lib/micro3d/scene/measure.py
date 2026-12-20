# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""scene.measure — меры тела и отношения тел сцены: `Scene.measure`, `Scene.gap`, `Scene.contacts`
(АРХ_МЕРЫ_И_СМЫСЛ §5, ТЗ С3). Геометрия — `scene.proximity`, ссылки на участников — `scene.names`
(`body_ref`, `site_ref`: те же имя и цвет, что на картинке разметки), текст — конвертер
(`messages.Wording.measures_text` / `contact_text`, по-английски). Здесь — только ДАННЫЕ.
"""
import array as _array
import math

from ..brep.validate import require_brep
from ..core.errors import MalformedError, StackError, UnsupportedError
from ..mesh.geometry import Mesh
from .entity import histories, is_geometry
from .factory import boolean_intersection
from .messages import Wording
from .names import body_ref, frame_names, site_ref
from .proximity import (band_width, candidates, digest, relate, scene_size, world_part, world_parts, zero_area_faces)


class Measures:
    """Меры тела в МИРЕ: `body` — ссылка на тело; замкнутость, граничные и не-многообразные рёбра, объём
    (None — открыто), площадь, габарит (min, max), треугольников, граней; вырожденные грани (ссылки);
    вывернутость; `by_mesh` — меры по сетке (у CAD — с погрешностью хорды); `unit` — метров в единице."""
    __slots__ = ("body", "closed", "open_edges", "nonmanifold_edges", "volume", "area", "box", "triangles",
                 "faces", "zero_area", "inside_out", "by_mesh", "method", "integration_delta", "unit", "topology", "construction_ok")

    def __str__(self):
        return Wording().measures_text(self)

    __repr__ = __str__


class Contact:
    """Отношение двух тел: `a`, `b` — ссылки на тела; `kind` — separate | touching | intersecting | inside;
    `touch` — point | edge | face; `inner` — какое тело внутри ("a" | "b"); `distance` (0 — поверхности
    встречаются), `points` — ближайшие точки (на a, на b), `sites` — ссылки на места этих точек (грань /
    ребро / вершина); `depth`, `volume` (оценка выборкой, `volume_exact` — точным булеаном); `band` —
    ширина полосы касания пары; `unit` — метров в единице сцены."""
    __slots__ = ("a", "b", "kind", "touch", "inner", "distance", "points", "sites", "depth", "volume",
                 "volume_exact", "band", "unit")

    def __str__(self):
        return Wording().contact_text(self)

    __repr__ = __str__


def _node_of(scene, node):
    nd = node
    if isinstance(node, str):                          # по имени узла — единственного с таким именем
        hits = [n for n in scene.iter_nodes() if n.name == node]
        if len(hits) != 1:
            raise MalformedError("measure: %r nodes named — %d (exactly one is needed)" % (node, len(hits)))
        nd = hits[0]
    if getattr(nd, "_scene", None) is not scene or (nd is not scene.root and nd.parent is None):
        raise MalformedError("measure: node %r is not in this scene. Select it again in the current scene."
                             % (getattr(nd, "name", node),))
    if nd.payload is None or not is_geometry(nd.payload):
        raise MalformedError("measure: node %r has no geometry" % (getattr(nd, "name", node),))
    return nd


def _complete(payload, h):
    """Force each current history, including nested groups, before mesh validation."""
    h.stress()
    for owner in histories(payload, h):
        if any(d.status in ("skipped", "failed") for d in owner.stack_report(h=h)):
            return False
        body = getattr(owner, "_cad_body", None)
        if body is not None and not body.is_empty():
            require_brep(body.brep, h, "is_solid")
    return True


def is_solid(scene, node, h):
    """Test construction and world-space topology without requesting integrals."""
    h.stress()
    nd = _node_of(scene, node)
    try:
        if not _complete(nd.payload, h):
            return False
        part = world_part(nd, h)
        return bool(part and part.dg.solid)
    except (MalformedError, StackError, UnsupportedError):
        return False


def measure(scene, node, h):
    """Меры тела узла (АРХ §4: один обход треугольников, мировые координаты)."""
    nd = _node_of(scene, node)
    h.stress()
    reg = scene.names
    frames = frame_names(scene)
    fr = frames.get(nd.id, nd.name)
    p = world_part(nd, h)
    m = Measures()
    m.unit = getattr(scene, "unit", 1.0) or 1.0
    m.method = "mesh"
    m.by_mesh = True
    m.integration_delta = None
    m.topology = p.dg if p is not None else None
    m.construction_ok = not any(d.status in ("skipped", "failed")
                                for owner in histories(nd.payload, h) for d in getattr(owner, "_diags", ()))
    if p is None:
        m.body = body_ref(nd, fr, False)
        m.closed = False
        m.open_edges = m.nonmanifold_edges = m.triangles = m.faces = 0
        m.volume = None
        m.area = 0.0
        m.box = None
        m.zero_area = []
        m.inside_out = False
        return m
    dg = p.dg
    m.body = body_ref(nd, fr, dg.watertight)
    m.closed = dg.watertight
    m.open_edges = dg.unpaired
    m.nonmanifold_edges = dg.multiple
    m.volume = dg.volume if m.construction_ok and dg.solid else None
    m.area = dg.area
    m.box = (dg.box[:3], dg.box[3:])
    m.triangles = dg.tris
    m.faces = len(p.faces) if p.faces is not None else dg.tris
    m.zero_area = [site_ref(reg, p, ("face", (f,)), fr) for f in zero_area_faces(dg)]
    m.inside_out = dg.closed and dg.volume < 0.0
    ex = _exact(nd, p, dg, h) if m.volume is not None else None
    if ex is not None and m.volume is not None:
        m.volume, m.area = ex
        m.method = "formula"
        m.by_mesh = False
    elif m.volume is not None and dg.closed:
        fn = getattr(nd.payload, "integrated_measures", None)
        s = _uniform_scale(nd.world_matrix()) if fn is not None else None
        if s is not None:
            result = fn(h)
            if result is not None:
                m.volume = result["volume"] * s**3
                m.area = result["area"] * s**2
                m.method = result["method"]
                if m.method == "integration":
                    m.integration_delta = result["volume_delta"] * s**3, result["area_delta"] * s**2
                m.by_mesh = False
    return m


def _uniform_scale(W):
    """Мировая матрица — подобие (поворот × равный масштаб)? → масштаб или None."""
    cols = [W.transform_dir(1.0, 0.0, 0.0), W.transform_dir(0.0, 1.0, 0.0), W.transform_dir(0.0, 0.0, 1.0)]
    ls = [math.sqrt(sum(c[i] ** 2 for i in range(3))) for c in cols]
    s = ls[0]
    if s <= 0.0 or any(abs(x - s) > 1e-9 * s for x in ls):
        return None
    for i in range(3):
        for j in range(i + 1, 3):
            if abs(sum(cols[i][k] * cols[j][k] for k in range(3))) > 1e-9 * s * s:
                return None
    return s


def _exact(nd, part, dg, h):
    """Точные меры начинки (`exact_measures`, CAD — ТЗ С7) в мире, если поза — подобие и точное сходится
    с сеточным в пределах погрешности хорды (самоконтроль: расхождение — значит, тело знает не всё)."""
    fn = getattr(nd.payload, "exact_measures", None)
    if fn is None or not dg.closed:
        return None
    ex = fn(h)
    if ex is None:
        return None
    s = _uniform_scale(nd.world_matrix())
    if s is None:
        return None
    v = ex["volume"] * s ** 3
    a = ex["area"] * s * s
    tol = 4.0 * (part.error or 0.0) * max(a, dg.area) + 1e-9 * abs(v) + 1e-12
    if abs(abs(dg.volume) - v) > tol:
        return None
    return v, a


def _band(scene, parts):
    return band_width(scene_size(parts), getattr(scene, "unit", 1.0) or 1.0, scene.check.rule("TOUCHING"))


def _world_mesh(part):
    """Мировые треугольники части → Mesh (операнд точного булеана)."""
    pos = _array.array("d", [c for t in part.tris for p in t for c in p])
    n = len(part.tris)
    return Mesh(pos, 3 * n, _array.array("I", range(3 * n)), n)


def _exact_volume(h):
    """Объём пересечения точным булеаном мешей (оба замкнуты; иначе None) — `volume="exact"`."""
    def fn(A, B):
        if not (A.closed_ok and B.closed_ok):
            return None
        res = boolean_intersection(_world_mesh(A), _world_mesh(B), h).to_mesh(h)
        return abs(digest(res.positions, res.indices, None, 0, h, per_face=False).volume)
    return fn


def _contact(scene, A, B, band, frames, h, volume, *, include_separate=True):
    r = relate(A, B, band, h, volume=volume, exact_volume=_exact_volume(h),
               sites=True if include_separate else "contact")
    if not include_separate and r.kind == "separate":
        return None
    reg = scene.names
    c = Contact()
    c.unit = getattr(scene, "unit", 1.0) or 1.0
    fa = frames.get(A.node.id, A.name)
    fb = frames.get(B.node.id, B.name)
    c.a = body_ref(A.node, fa, A.dg.closed)
    c.b = body_ref(B.node, fb, B.dg.closed)
    c.kind, c.touch, c.inner = r.kind, r.touch, r.inner
    c.distance = r.near.distance
    c.points = (r.near.pa, r.near.pb)
    eps = max(A.diag, B.diag) * 1e-6 + r.near.distance * 1e-6
    c.sites = (site_ref(reg, A, A.site(r.near.ta, r.near.pa, eps), fa) if r.near.ta is not None else None,
               site_ref(reg, B, B.site(r.near.tb, r.near.pb, eps), fb) if r.near.tb is not None else None)
    c.depth = r.depth
    c.volume = r.volume
    c.volume_exact = r.volume_exact
    c.band = r.band
    return c


def gap(scene, a, b, h, volume="sample"):
    """Отношение двух тел: расстояние, ближайшие точки и места (грань / ребро / вершина), вид — по полосе
    касания (`scene.check.rule("TOUCHING")`: rel, min_abs, max_abs), глубина и объём пересечения."""
    na, nb = _node_of(scene, a), _node_of(scene, b)
    if na is nb:
        raise MalformedError("gap: the same body")
    h.stress()
    parts = world_parts(scene, h)
    by_id = {p.node.id: p for p in parts}
    A, B = by_id.get(na.id), by_id.get(nb.id)
    if A is None or B is None:
        raise MalformedError("gap: the body has no triangles")
    return _contact(scene, A, B, _band(scene, parts), frame_names(scene), h, volume)


def contacts(scene, h, volume="sample", nodes=None):
    """Все касания, пересечения и вложения тел сцены (пары, сблизившиеся не дальше полосы касания)."""
    h.stress()
    parts = world_parts(scene, h)
    band = _band(scene, parts)
    frames = frame_names(scene)
    only = None
    if nodes is not None:
        only = set()
        for node in nodes:
            h.stress()
            h.charge(96)
            only.add(_node_of(scene, node).id)
    out = []
    for i, j in candidates(parts, band, h, errors=True, only=only):
        h.stress()
        c = _contact(scene, parts[i], parts[j], band, frames, h, volume, include_separate=False)
        if c is not None:
            h.charge(2048)
            out.append((i, j, c))
    h.stress_amount(len(out) * len(out).bit_length() / 32)
    return [c for i, j, c in sorted(out)]
