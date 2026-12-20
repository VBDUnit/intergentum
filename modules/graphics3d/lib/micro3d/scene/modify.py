# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""scene.modify — дверь операций моделирования по КОРОТКИМ ИМЕНАМ (АРХ_ДИАГНОСТИКА §11.2, ТЗ_MVP М4).

Poly-операции — не модификаторы (так в 3ds Max: Edit Poly — правка самой начинки). Дверь лишь
переводит имена из разметки и отчёта в номера и ставит результат в узел:

    sc.modify(узел, ExtrudeFaces(0.3), faces=["K", "L"])          # грани — по именам
    sc.modify(узел, BevelEdges(0.05), edges=[("K", "M")])         # ребро — общее у пары граней
    sc.modify(узел, MoveVertices(Vec3(0, .1, 0)), vertices=[("K", "M", "N")])   # вершина — общая у трёх
    sc.boolean(a, b, "difference")                                # булеан узлов в МИРЕ

Начинка: PolyMesh — как есть; генератор — схлопывается в PolyMesh (как Edit Poly на примитиве),
в журнал — событие `collapsed`; Mesh — грани собираются из треугольников (`mesh_to_poly`), тоже
`collapsed`; CAD-тело — отказ с подсказкой. Имя не этого узла, неизвестное или ушедшее — отказ с
перечнем имён узла. Дельта, предупреждения, находки — как у любого действия (`Scene.track`).
"""
import array as _array
import math

from ..cad.features import Boolean
from ..core.errors import MalformedError, UnsupportedError
from ..core.linalg import Mat4, normal_matrix
from ..mesh.faceid import face_ids
from ..mesh.shading import current_surface, record_surface
from ..mesh.geometry import Mesh, PolyMesh, mesh_to_poly
from ..mesh.selection import Selection
from .entity import is_geometry
from .cad_object import CADBody
from .factory import _contains_cad, _corner_source, _op_replace, boolean_difference, boolean_intersection, boolean_union
from .modifiers import ModifiedObject
from .sense import operation as _operation

_OPS = ("union", "difference", "intersection")


def _poly_of(scene, node, h):
    """Начинка узла как PolyMesh (копия — исходный объект не страдает) и что было до (имя типа)."""
    pl = node.payload
    if type(pl).__name__ == "CADBody" or (hasattr(pl, "stack") and hasattr(pl, "base")):
        raise UnsupportedError("modify: node %r has a stack (a CAD body or modifiers)" % node.name,
                               code="MODIFY_STACK",
                               hint="CAD — edit with features (Hole, Chamfer, Extrude…) or ToPoly in the stack and convert_to_mesh; a "
                                    "modifier stack — convert_to_mesh first")
    if isinstance(pl, PolyMesh):
        return pl.copy(h), None
    if isinstance(pl, Mesh):
        return mesh_to_poly(h, pl), "Mesh"
    g = getattr(pl, "mesh", None)
    if isinstance(g, PolyMesh):
        return g.copy(h), type(pl).__name__
    if isinstance(g, Mesh):
        return mesh_to_poly(h, g), type(pl).__name__
    raise UnsupportedError("modify: node %r: the payload %s cannot be edited with polygons" % (node.name, type(pl).__name__),
                           code="MODIFY_UNSUPPORTED")


def _rows(scene, node, pm, names):
    """Короткие имена граней → строки граней `pm` (через реестр сцены: имя → (узел, локальный id))."""
    reg = scene.names
    where = {fid: i for i, fid in enumerate(face_ids(pm))}
    out = []
    for nm in names:
        hit = reg.lookup(nm)
        if hit is None or hit[0] != node.id or hit[1] not in where:
            have = ", ".join(sorted(reg.node_names(node).values()))
            raise MalformedError("modify: node %r has no face %r (its face names: %s)" % (nm, node.name, have))
        out.append(where[hit[1]])
    return out


def _edge_of(pm, f, g):
    """Полуребро общего ребра граней-строк f и g (одно на ребро)."""
    for he in pm.face_halfedges(f):
        tw = pm.he_twin[he]
        if tw >= 0 and pm.he_face[tw] == g:
            return he
    return None


def _vertex_of(pm, fs):
    """Вершина, общая у всех граней-строк fs."""
    common = None
    for f in fs:
        vs = set(pm.face_vertices(f))
        common = vs if common is None else common & vs
    return sorted(common) if common else []


def modify(scene, node, op, faces=None, edges=None, vertices=None):
    """Применить poly-операцию к узлу по коротким именам граней (см. модуль). → узел."""
    picks = [x for x in (faces, edges, vertices) if x]
    if len(picks) != 1:
        raise MalformedError("modify: exactly one of faces= / edges= / vertices=")
    with scene._process() as h:
        h.stress()
        pm, was = _poly_of(scene, node, h)
        if faces:
            sel = Selection.faces(pm, _rows(scene, node, pm, faces))
        elif edges:
            idx = []
            for pair in edges:
                if not (isinstance(pair, (tuple, list)) and len(pair) == 2):
                    raise MalformedError("modify: an edge is a pair of face names (K, M)")
                f, g = _rows(scene, node, pm, pair)
                he = _edge_of(pm, f, g)
                if he is None:
                    raise MalformedError("modify: faces %r and %r have no common edge" % tuple(pair))
                idx.append(he)
            sel = Selection.edges(pm, idx)
        else:
            idx = []
            for v in vertices:
                if isinstance(v, int):
                    idx.append(v)
                    continue
                vs = _vertex_of(pm, _rows(scene, node, pm, v))
                if len(vs) != 1:
                    raise MalformedError("modify: faces %r have %d common vertices (one is needed)" % (tuple(v), len(vs)))
                idx.append(vs[0])
            sel = Selection.vertices(pm, idx)
        with _operation(scene, "scene.scene.Scene.modify", node, None, h, op=type(op).__name__):
            new, _sel = op.apply(h, pm, sel)
            node.payload = new
        if was is not None:
            scene._names.note({"kind": "collapsed", "node": node.name, "node_id": node.id, "source": was})
    return node


def _inverse_affine(W):
    """Обратная к аффинной 4×4 (поворот·масштаб + перенос): 3×3 через присоединённую."""
    a = W.m
    m00, m01, m02, m10, m11, m12, m20, m21, m22 = a[0], a[1], a[2], a[4], a[5], a[6], a[8], a[9], a[10]
    det = m00 * (m11 * m22 - m12 * m21) - m01 * (m10 * m22 - m12 * m20) + m02 * (m10 * m21 - m11 * m20)
    if abs(det) < 1e-300:
        raise MalformedError("boolean: degenerate node pose (zero scale)")
    i = 1.0 / det
    r = ((m11 * m22 - m12 * m21) * i, (m02 * m21 - m01 * m22) * i, (m01 * m12 - m02 * m11) * i,
         (m12 * m20 - m10 * m22) * i, (m00 * m22 - m02 * m20) * i, (m02 * m10 - m00 * m12) * i,
         (m10 * m21 - m11 * m20) * i, (m01 * m20 - m00 * m21) * i, (m00 * m11 - m01 * m10) * i)
    tx, ty, tz = a[3], a[7], a[11]
    return Mat4((r[0], r[1], r[2], -(r[0] * tx + r[1] * ty + r[2] * tz),
                 r[3], r[4], r[5], -(r[3] * tx + r[4] * ty + r[5] * tz),
                 r[6], r[7], r[8], -(r[6] * tx + r[7] * ty + r[8] * tz),
                 0.0, 0.0, 0.0, 1.0))


def _affine_surface(geometry, transform, moved, h):
    """Transform directions by the inverse transpose. Generic deformation discards them."""
    result = geometry.with_positions(moved, h)
    inv = normal_matrix(transform.m)
    for corners, col in ((False, geometry.channels.get("normal")), (True, geometry.corners.column("normal"))):
        if not col:
            continue
        _, data = col
        h.stress_amount(len(data)/32)
        normals = h.alloc_array("f", len(data))
        for i in range(0, len(data), 3):
            values = [sum(inv[3*k+j]*data[i+j] for j in range(3)) for k in range(3)]
            size = math.hypot(*values) or 1.0
            for k in range(3):
                normals[i+k] = values[k]/size
        if corners:
            result.corners.add("normal", normals, 3)
        else:
            result.channels["normal"] = (3, normals)
    cad = geometry.faces.column("cad_smoothing")
    if cad:
        result.faces.add("cad_smoothing", cad[1][:])
        if current_surface(h,geometry):
            record_surface(h,result)
    return result


def mesh_boolean_result(nodes, op, h, *, relative_to=None):
    """Build and check a mesh candidate without changing any input node."""
    h.stress()
    fn = {"union": boolean_union, "difference": boolean_difference, "intersection": boolean_intersection}[op]
    inverse = _inverse_affine(relative_to.world_matrix()) if relative_to is not None else None
    result = None
    for node in nodes:
        h.stress()
        # Reconstruction through mesh_to_poly can lose the inner loops of a face.
        geometry = _corner_source(node.payload, h)
        if node is not relative_to:
            transform = node.world_matrix()
            if inverse is not None:
                transform = inverse @ transform
            pos = geometry.positions
            h.stress_amount(len(pos) / 96.0)
            h.charge(len(pos) * 8)
            moved = _array.array("f", (c for i in range(0, len(pos), 3)
                                       for c in transform.transform_point(pos[i], pos[i + 1], pos[i + 2])))
            geometry = _affine_surface(geometry, transform, moved, h)
        result = geometry if result is None else fn(result, geometry, h)
        if isinstance(result, PolyMesh) and not result.face_count:
            raise UnsupportedError("Boolean %s: empty result, operands retained" % op,
                                   code="BOOLEAN_EMPTY", hint="check overlap and operand order")
    return result


def boolean(scene, a, b, op="union", *, as_mesh=False):
    """Булеан узлов в МИРЕ: результат — в узел `a` (в его локальных координатах), узел `b` убран.
    CAD-тела сохраняют историю. Для явного перехода к сетке передать as_mesh=True."""
    with scene._process() as h:
        h.stress()
        if op not in _OPS:
            raise MalformedError("boolean: op — %s" % "|".join(_OPS))
        if type(as_mesh) is not bool:
            raise MalformedError("boolean: as_mesh must be True or False")
        if a is b:
            raise MalformedError("boolean: a second node is needed")
        for nd in (a, b):
            if nd._scene is not scene or nd.parent is None:
                raise MalformedError("boolean: both operands must belong to this scene")
            if isinstance(nd.payload, ModifiedObject):
                nd.payload._mesh_in(h)
                for diag in nd.payload._diags:
                    if diag.status in ("skipped", "failed"):
                        raise UnsupportedError("boolean: %s has an incomplete history: %s" % (nd.name, diag),
                                               code="BOOLEAN_INCOMPLETE_INPUT", hint=diag.hint)
            if nd.payload is None or not is_geometry(nd.payload):
                raise MalformedError("boolean: node %r has no geometry" % nd.name)
        cad_pair = isinstance(a.payload, CADBody) and isinstance(b.payload, CADBody)
        if not as_mesh and not cad_pair and (_contains_cad(a.payload, h) or _contains_cad(b.payload, h)):
            raise UnsupportedError("Boolean %s: %s and %s require an explicit conversion" %
                                   (op, type(a.payload).__name__, type(b.payload).__name__),
                                   code="BOOLEAN_MIXED", hint="use as_mesh=True to discard CAD history and get a PolyMesh")
        with scene._prepare_node_removal(b) as removed:
            if a in removed or a.payload is b.payload:
                raise UnsupportedError("boolean needs independent operands outside the tool subtree",
                                       code="BOOLEAN_DEPENDENCY", hint="detach the part or copy the shared body")
            if not as_mesh and cad_pair and a.world_matrix().m != b.world_matrix().m:
                raise UnsupportedError("boolean: CAD bodies in different poses", code="BOOLEAN_POSE",
                                       hint="use a common pose or as_mesh=True to discard CAD history")
            with _operation(scene, "scene.scene.Scene.boolean", a, b, h, op=op):
                if not as_mesh and cad_pair:
                    a.payload.apply_feature(Boolean(b.payload, op=op, name="%s_%s" % (op, b.name)), h=h)
                else:
                    result = mesh_boolean_result((a, b), op, h, relative_to=a)
                    h.stress()
                    _op_replace(scene, a, result)
                scene._remove_prepared_nodes(removed)
    return a
