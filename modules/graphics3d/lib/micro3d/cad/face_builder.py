# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Planar subdivisions use the same analytic wires as Extrude."""
from ..core.errors import UnsupportedError
from ..core.limits import _builder_h
from ..geom.surface import PlaneSurface
from ..brep.topology import BRep
from .boundary import append_faces, cap
from .placement import inside_face
from .prism import _ring


def _wires(contour, plane, h):
    h.stress()
    if not contour.entities or contour.is_hole:
        raise UnsupportedError("expected an outer material boundary", code="CONTOURS_EMPTY")
    size = len(contour.entities) + sum(len(c.entities) for c in contour.holes)
    h.bits_cost(size, 30)
    h.stress_amount(size)
    h.charge(size*3072)
    return [_ring(c, plane, plane.origin*0.) for c in (contour,*contour.holes)]


def build_face(contour, plane, *, h=None):
    """Return a two-sided lamina, with paired edges on every trim."""
    rings = _wires(contour, plane, _builder_h(h))
    front = back = None
    for ring in rings:
        front = cap(PlaneSurface(origin=plane.origin, normal=plane.normal), ring, True, front)
        back = cap(PlaneSurface(origin=plane.origin, normal=plane.normal*(-1)), ring, False, back)
    brep = BRep()
    append_faces(brep, [front, back])
    return brep, front


def build_profile(contours, plane, *, h=None):
    """One lamina per material region, including independent nested islands."""
    h = _builder_h(h)
    h.stress()
    return [build_face(c, plane, h=h) for c in contours]


def imprint_contour_ring(brep, host, contour, plane, *, h=None):
    """Split an interior region off a coplanar face, retaining its islands."""
    h = _builder_h(h)
    rings = _wires(contour, plane, h)
    surface = host.surface
    tol = max(contour.tol,1e-7)
    if (not isinstance(surface, PlaneSurface)
            or surface.normal.cross(plane.normal).length() > 1e-10
            or abs((surface.origin-plane.origin).dot(plane.normal)) > tol
            or not host.loops or not inside_face(host,contour,plane,tol,h)):
        raise UnsupportedError("the profile needs clearance inside the host plane",
                               code="IMPRINT_UNSUPPORTED_CONTOUR")
    normal = surface.normal if host.orientation else surface.normal*(-1)
    forward = normal.dot(plane.normal) > 0
    face = None
    added = []
    for i,ring in enumerate(rings):
        face = cap(PlaneSurface(origin=surface.origin,normal=normal),ring,forward,face)
        if i:
            added.append(cap(PlaneSurface(origin=surface.origin,normal=normal),ring,not forward))
        else:
            cap(surface,ring,not forward,host)
    append_faces(brep, [face,*added],host)
    return face
