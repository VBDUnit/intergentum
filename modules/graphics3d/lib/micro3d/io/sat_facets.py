# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Lift evaluated polygonal geometry to the planar subset of SAT."""
import math

from ..brep.analytic import AnalyticBoundaryError, _require, _shell_loops, _signed_volume
from ..brep.convert import _pair_coedges, _planar_face
from ..brep.topology import BRep, BShell, BSolid, BVertex
from ..core.errors import MalformedError, UnsupportedError
from ..core.linalg import Vec3, _seg_seg_closest
from ..geom.surface import PlaneSurface
from ..mesh.geometry import Mesh
from ..ops.boolean import brep_relation


def _source_faces(mesh):
    if not isinstance(mesh, Mesh):
        return [mesh.face_vertices(i) for i in range(mesh.face_count)]
    # An STL or a split normal can give the very same position several indices.
    # Connect those occurrences without moving vertices or changing triangles.
    pos = mesh.positions
    first = {}
    canonical = [first.setdefault(tuple(pos[i:i + 3]), i // 3)
                 for i in range(0, len(pos), 3)]
    idx = mesh.indices
    return [[canonical[idx[i + j]] for j in range(3)] for i in range(0, len(idx), 3)]


def _components(faces, h):
    owner = {}
    neighbors = [[] for _ in faces]
    for i, face in enumerate(faces):
        h.stress()
        for j, v in enumerate(face):
            w = face[j - 1]
            key = (min(v, w), max(v, w))
            prev = owner.setdefault(key, i)
            if prev != i:
                neighbors[prev].append(i)
                neighbors[i].append(prev)
    seen = set()
    for first in range(len(faces)):
        if first in seen:
            continue
        seen.add(first)
        component = [first]
        for i in component:
            for j in neighbors[i]:
                if j not in seen:
                    seen.add(j)
                    component.append(j)
        yield sorted(component)


def _polygon_plane(points, tol, h):
    origin = points[0]
    radial = [p - origin for p in points]
    area = Vec3(0, 0, 0)
    for i, p in enumerate(radial):
        q = radial[i - 1]
        _require((p - q).length() > tol, "polygon has a degenerate edge")
        area = area + q.cross(p)
    size = area.length()
    _require(math.isfinite(size) and size > tol * tol, "polygon contour has zero area")
    normal = area * (1 / size)
    offsets = [p.dot(normal) for p in radial]
    _require(all(abs(d) <= tol for d in offsets), "polygon is not planar")
    if len(points) > 3:
        h.bits_cost(len(points), 16)
        h.stress_amount(len(points) ** 2 / 32)
        # Use the contour in the supporting plane. A permitted out-of-plane
        # fluctuation must not hide intersecting segments in the trim.
        projected = [tuple(p - normal * d) for p, d in zip(radial, offsets)]
        for i, p in enumerate(projected):
            h.stress()
            previous = radial[i - 1] - radial[i]
            following = radial[(i + 1) % len(points)] - radial[i]
            _require(previous.dot(following) <= 0 or
                     previous.cross(following).length() > tol * max(previous.length(), following.length()),
                     "polygon contour doubles back")
            for j in range(i + 2, len(points)):
                if i == 0 and j == len(points) - 1:
                    continue
                a, b = _seg_seg_closest(projected[i - 1], p, projected[j - 1], projected[j])
                _require(math.dist(a, b) > tol, "polygon contour intersects itself")
    return PlaneSurface(origin=origin, normal=normal)


def _component_shell(faces, points, reflected, tol, h):
    vertices = {i: BVertex(point) for i, point in points.items()}
    edges = {}
    rendered = []
    for face_number, ids in faces:
        h.stress()
        try:
            _require(len(ids) >= 3 and len(set(ids)) == len(ids), "polygon repeats vertices or has too few")
            if reflected:
                ids = ids[::-1]
            plane = _polygon_plane([points[i] for i in ids], tol, h)
        except AnalyticBoundaryError as exc:
            raise AnalyticBoundaryError("source face %d: %s" % (face_number + 1, exc)) from None
        rendered.append(_planar_face(vertices, ids, plane, edges))
    _pair_coedges(edges)
    shell = BShell(rendered, closed=True)
    with h.scope():
        _shell_loops(shell, tol, h)
        volume = _signed_volume(shell, tol, h)
    _require(math.isfinite(volume) and abs(volume) > tol ** 3, "shell has no finite enclosed volume")
    return shell, volume > 0


def _bounds(points):
    x, y, z = zip(*points)
    return (min(x), min(y), min(z), max(x), max(y), max(z))


def _strictly_inside(inner, outer, tol):
    return all(inner[i] > outer[i] + tol and inner[i + 3] < outer[i + 3] - tol for i in range(3))


def _shell_groups(components, rejected, tol, h):
    """Group inward shells with their immediate exterior, or flag the ambiguous group."""
    count = len(components)
    containers = [set() for _ in components]
    bodies = [BRep([BSolid([shell])]) if shell is not None else None for _, shell, _ in components]
    h.bits_cost(count, 16)
    h.stress_amount(count * (count - 1) / 64)
    for i, (box_i, _, _) in enumerate(components):
        h.stress()
        for j in range(i):
            box_j = components[j][0]
            if any(box_i[k + 3] + tol < box_j[k] or box_j[k + 3] + tol < box_i[k]
                   for k in range(3)):
                continue
            if bodies[i] is None or bodies[j] is None:
                # An invalid bounded shell can still be the boundary of a void.
                rejected.setdefault(i, "bounds overlap an invalid component")
                rejected.setdefault(j, "bounds overlap an invalid component")
                continue
            try:
                relation = brep_relation(bodies[i], bodies[j], tol=tol, h=h)
                _require(not relation["crossing"], "shell boundaries intersect")
                if relation["a_in_b"]:
                    _require(_strictly_inside(box_i, box_j, tol), "insufficient clearance for a nested shell")
                    h.charge(64)
                    containers[i].add(j)
                if relation["b_in_a"]:
                    _require(_strictly_inside(box_j, box_i, tol), "insufficient clearance for a nested shell")
                    h.charge(64)
                    containers[j].add(i)
            except UnsupportedError as exc:
                reason = "cannot verify relation between components %d and %d: %s" % (j + 1, i + 1, exc)
                rejected.setdefault(i, reason)
                rejected.setdefault(j, reason)

    parents = [None] * count
    for i, enclosing in enumerate(containers):
        h.stress()
        if enclosing:
            parent = max(enclosing, key=lambda j: (len(containers[j]), -j))
            if containers[parent] == enclosing - {parent}:
                parents[i] = parent
            else:
                rejected.setdefault(i, "ambiguous nesting")
                for j in enclosing:
                    rejected.setdefault(j, "ambiguous nested component %d" % (i + 1))
        outward = components[i][2]
        if parents[i] is None:
            if not outward:
                rejected.setdefault(i, "inward shell has no enclosing exterior")
        elif outward == components[parents[i]][2]:
            rejected.setdefault(i, "nested shells have inconsistent orientation")

    # A single bad cavity invalidates its exterior. Components outside that
    # containment tree are still independent results.
    roots = list(range(count))
    for i in sorted(roots, key=lambda j: len(containers[j])):
        parent = parents[i]
        if parent is not None:
            roots[i] = roots[parent]
        if i in rejected:
            rejected.setdefault(roots[i], "contains unsupported component %d" % (i + 1))
    voids = [[] for _ in components]
    for i, parent in enumerate(parents):
        if roots[i] in rejected:
            rejected.setdefault(i, "exterior component %d was skipped" % (roots[i] + 1))
        elif parent is not None and not components[i][2]:
            voids[parent].append(components[i][1])
    return [(i + 1, BSolid([shell, *voids[i]]))
            for i, (_, shell, outward) in enumerate(components) if outward and i not in rejected]


def faceted_solids(mesh, place, reflected, tol, h):
    """Return numbered solids and skipped component reasons, without modifying the mesh."""
    try:
        mesh.validate(h)
    except MalformedError as exc:
        raise AnalyticBoundaryError("invalid mesh: %s" % exc) from None
    corners = len(mesh.indices) if isinstance(mesh, Mesh) else len(mesh.he_vertex)
    h.bits_cost(mesh.vertex_count, 30)
    h.bits_cost(corners, 30)
    h.charge(320 * mesh.vertex_count + 1900 * corners)
    h.stress_amount(corners / 16)
    faces = _source_faces(mesh)
    _require(bool(faces), "empty polygonal geometry")
    components = []
    rejected = {}
    pos = mesh.positions
    for group in _components(faces, h):
        ids = {v for face in group for v in faces[face]}
        points = {v: Vec3(*place(pos[3 * v:3 * v + 3])) for v in ids}
        box = _bounds(points.values())
        try:
            shell, outward = _component_shell(((i, faces[i]) for i in group), points, reflected, tol, h)
        except AnalyticBoundaryError as exc:
            rejected[len(components)] = str(exc)
            shell, outward = None, False
        components.append((box, shell, outward))
    solids = _shell_groups(components, rejected, tol, h)
    return solids, [(i + 1, reason) for i, reason in sorted(rejected.items())]
