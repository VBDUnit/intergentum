# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Boolean side decisions, manifold links and oriented solid containment."""
import math

from ..brep.align import reverse_loop
from ..brep.analytic import AnalyticBoundaryError, _check_fans, _signed_volume
from ..brep.query import _face_normal_at, _point_in_trimmed_face
from ..brep.topology import BRep, BShell, BSolid, BVertex
from ..core.constants import _PMC_IN, _PMC_OUT, _PMC_ON
from ..core.errors import CoreGapError, UnsupportedError
from ..geom.surface import PlaneSurface, CylinderSurface, ConeSurface, _same_surface
from .classify import _classify_face_vs_body, _face_witness


def _manifold(ok, message):
    if not ok:
        raise CoreGapError("non-manifold Boolean boundary: "+message,
                           code="BOOLEAN_NONMANIFOLD",
                           hint="Check point or edge contact and walls of zero thickness.")


def _require(ok, reason):
    if not ok:
        raise CoreGapError("Boolean boundary: " + reason,
                           hint="check tangency, overlapping trims and local material at the cut")


def _material(op, a, b):
    if op == "union":
        return a or b
    if op == "intersection":
        return a and b
    return a and not b


def boundary_sense(op, first, inside):
    """The source bounds material on its minus side, including at a cavity.

    A regular patch is strictly inside or outside the other solid. Its two
    infinitesimal sides have the same other state, even in a very thin wall.
    """
    if first:
        minus, plus = _material(op, True, inside), _material(op, False, inside)
    else:
        minus, plus = _material(op, inside, True), _material(op, inside, False)
    return int(minus) - int(plus)


def reverse_face(face):
    face.orientation = not face.orientation
    for loop in face.loops:
        reverse_loop(loop)


def _local_sides(graph, h):
    """Independently verify both adjacent sectors along every cut interval.

    On an outward-oriented face, normal cross directed tangent points into
    the patch. Its projection on the other normal gives the other state.
    Evaluate in the open interval, away from branch vertices and seams.
    """
    evidence = {}
    for span in graph.intervals:
        h.stress()
        if span.source is not None:
            continue
        mid = (span.lo + span.hi) * .5
        p = span.curve.point(mid)
        tangent = span.curve.tangent(mid)
        uses = {use.face for use in span.uses}
        _require(len(uses)==2, "incomplete cut incidence")
        h.charge(512)
        for source in uses:
            other = next(f for f in uses if f is not source)
            normal = _face_normal_at(source, p)
            across = _face_normal_at(other, p)
            sense = normal.cross(tangent).dot(across)
            sector = graph.sectors.get(id(span.curve))
            if sector is None:
                _require(abs(sense) > 1e-10*tangent.length(), "unresolved tangent along a section")
            edge = graph.edges[id(span),source.shell]
            for ce in edge.coedges:
                patch = ce.loop.face
                inside = (sense < 0) == ce.orientation if sector is None else sector[source]
                _require(evidence.setdefault(patch,inside) == inside,
                         "conflicting material sides in one patch")
    return evidence


def _common_sense(face,other,first,op,p,tol,h):
    """Classify both infinitesimal sides of an overlapping patch.

    Coincident regions have two boundary representatives. Use the first
    operand to avoid multiplying the same oriented area by two.
    """
    normal = _face_normal_at(face,p)
    aligned = None
    for mate in other.faces():
        h.stress()
        if _same_surface(face.surface,mate.surface,tol) is None:
            continue
        h.stress_amount(1+sum(len(lp.coedges) for lp in mate.loops))
        if not _point_in_trimmed_face(p,mate,tol):
            continue
        dot = normal.dot(_face_normal_at(mate,p))
        _require(abs(dot)>1-1.e-10,"inconsistent normals on a shared carrier")
        _require(aligned is None or aligned==(dot>0),"ambiguous material at a shared trim")
        aligned = dot>0
    _require(aligned is not None,"unresolved contact in patch interior")
    if not first:
        return 0
    return int(_material(op,True,aligned))-int(_material(op,False,not aligned))


def select(graph, a, b, originals, op, tol, h):
    """Decide every patch before detaching its neighbours."""
    sides = _local_sides(graph,h)
    retained = []
    removed = []
    changed = False
    for first, source, other in ((True,a,originals[1]),(False,b,originals[0])):
        for face in source.faces():
            h.stress()
            h.charge(128)
            state,p = _face_witness(face,other,tol,h)
            if state == _PMC_ON:
                sense = _common_sense(face,other,first,op,p,tol,h)
            else:
                _require(state in (_PMC_IN,_PMC_OUT), "patch has no strict interior witness")
                inside = state == _PMC_IN
                _require(face not in sides or sides[face] == inside,
                         "interior witness contradicts local material at a cut")
                sense = boundary_sense(op,first,inside)
            if sense!=int(first):
                changed = True
            if sense:
                retained.append((face,sense))
            else:
                removed.append(face)
    if not retained:
        raise UnsupportedError("Boolean %s: the result contains no material" % op,
                               code="BOOLEAN_EMPTY",hint="check overlap and operand order")
    if not changed:
        return False
    for face in removed:
        for loop in face.loops:
            h.stress_amount(1+len(loop.coedges))
            for ce in loop.coedges:
                ce.edge.coedges.remove(ce)
                if ce.mate is not None:
                    ce.mate.mate = None
    for face,sense in retained:
        if sense < 0:
            reverse_face(face)
    # Temporary working set for join. Shell ownership is rebuilt from mates.
    a.solids = [BSolid([BShell([f for f,sense in retained])])]
    return True


def _connected(faces, h):
    members = set(faces)
    remaining = members.copy()
    _require(len(remaining)==len(faces), "repeated face")
    for face in faces:
        if face not in remaining:
            continue
        group = [face]
        remaining.remove(face)
        for f in group:
            h.stress()
            for loop in f.loops:
                h.stress_amount(1+len(loop.coedges)/4)
                for ce in loop.coedges:
                    other = ce.mate
                    _require(other is not None and other.mate is ce and
                             other.edge is ce.edge and ce.orientation != other.orientation,
                             "unpaired or equally oriented edge uses")
                    adjacent = other.loop.face
                    _require(adjacent in members, "neighbour outside the selected boundary")
                    if adjacent in remaining:
                        remaining.remove(adjacent)
                        group.append(adjacent)
        yield group


def _shell(group, owned, tol, h):
    """A point shared by independent shells gets separate topological vertices.

    Within an edge-connected shell the entire outgoing link must be one
    cycle. Do not repair a pinched surface by silently duplicating the point.
    """
    stars = {}
    edges = set()
    cells = 0
    for face in group:
        h.stress()
        cells += 2 - len(face.loops)
        for loop in face.loops:
            h.stress_amount(1+len(loop.coedges))
            h.charge(320*len(loop.coedges))
            for ce in loop.coedges:
                e = ce.edge
                _require(ce in e.coedges and ce.mate in e.coedges and ce.next is not None
                         and ce.next.start_vertex() is ce.mate.start_vertex(),
                         "inconsistent edge endpoints")
                edges.add(e)
                stars.setdefault(ce.start_vertex(),[]).append(ce)
    try:
        _check_fans(stars, lambda use: use.next, h)
    except h.interruption_errors:
        raise
    except AnalyticBoundaryError as exc:
        _manifold(False, str(exc))
    chi = len(stars)-len(edges)+cells
    _require(chi <= 2 and chi % 2 == 0, "impossible Euler characteristic of a closed shell")
    for vertex,fan in stars.items():
        h.stress()
        target = vertex
        if vertex in owned:
            h.charge(256)
            target = BVertex(vertex.point,vertex.tol)
        owned.add(target)
        target.coedges = fan
        for ce in fan:
            ce.vertex = target
            if ce.orientation:
                ce.edge.v_start = target
            else:
                ce.edge.v_end = target
    return BShell(group)


def _inside(shell, other, tol, h):
    # The partition has separated intersecting faces. A connected shell
    # therefore has one state relative to every other closed shell.
    for face in shell.faces:
        status = _classify_face_vs_body(face,other,tol,h=h)
        if status in (_PMC_IN,_PMC_OUT):
            return status == _PMC_IN
    raise CoreGapError("cannot separate two shell boundaries")


def _nest(shells, volumes, tol, h):
    count = len(shells)
    h.bits_cost(count,16)
    h.stress_amount(1+count*count/16)
    h.charge(1024*count)
    enclosing = [set() for _ in shells]
    single = [BRep([BSolid([sh])]) for sh in shells]
    # Determine containment independently of volume quadrature.
    for i, shell in enumerate(shells):
        h.stress()
        for j, other in enumerate(single):
            if i != j and _inside(shell,other,tol,h):
                h.charge(96)
                enclosing[i].add(j)
    voids = [[] for _ in shells]
    for i, containers in enumerate(enclosing):
        h.stress_amount(1+len(containers))
        outward = volumes[i] > 0
        _require(outward == (len(containers)%2 == 0), "shell orientation disagrees with nesting")
        if containers:
            parent = max(containers,key=lambda j: len(enclosing[j]))
            _require(enclosing[parent] == containers-{parent}, "ambiguous shell containment")
            if not outward:
                voids[parent].append(shells[i])
    return [BSolid([sh,*voids[i]]) for i,sh in enumerate(shells) if volumes[i]>0]


def _separate(contacts, parts, size, h):
    """Two retained sectors may only touch as independent solid boundaries."""
    h.stress_amount(1+size+len(contacts))
    h.charge(192*size+1024)
    owner = {face:key for key,group in parts for face in group}
    for contact in contacts:
        first,second = contact.faces
        if owner[first] is owner[second]:
            h.stress()
            h.charge(2048)
            p = contact.curve.point((contact.lo+contact.hi)*.5)
            raise CoreGapError(
                "non-manifold Boolean boundary: zero-thickness wall within one solid "
                "between %s and %s at (%.12g, %.12g, %.12g)" %
                (type(first.surface).__name__, type(second.surface).__name__, p.x, p.y, p.z),
                code="BOOLEAN_NONMANIFOLD",
                hint="Move the contacting surfaces to leave a positive gap or a finite overlap.")


def components(result,tol,h,*,separate=()):
    """Partition by adjacency, then attach inward walls to the immediate exterior."""
    h.stress()
    faces = result.faces()
    h.charge(1024+768*len(faces))
    owned = set()
    try:
        groups = _connected(faces,h)
        if separate:
            # A path around the cut already proves a pinch. Report its
            # interior witness before the vertex links at either end.
            h.charge(128*len(faces))
            groups = list(groups)
            _separate(separate, ((g,g) for g in groups),len(faces),h)
        shells = [_shell(group,owned,tol,h) for group in groups]
        _require(shells, "no boundary left after selection")
        volumes = []
        for sh in shells:
            if not all(isinstance(f.surface,(PlaneSurface,CylinderSurface,ConeSurface)) for f in sh.faces):
                _require(len(shells)==1, "unsupported orientation of a disjoint shell")
                result.solids = [BSolid([sh])]
                return
            volume = _signed_volume(sh,tol,h)
            _require(math.isfinite(volume) and abs(volume)>tol**3, "degenerate shell")
            volumes.append(volume)
        result.solids = _nest(shells,volumes,tol,h)
        if separate:
            # A cavity and its outer wall can also belong to one solid.
            _separate(separate, ((solid,sh.faces) for solid in result.solids
                                 for sh in solid.shells),len(faces),h)
    except AnalyticBoundaryError as exc:
        raise CoreGapError("cannot verify Boolean shell: "+str(exc)) from exc
