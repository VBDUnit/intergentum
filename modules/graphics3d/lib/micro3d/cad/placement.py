# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Certify a normal sweep between existing faces without cutting any other boundary."""
import math

from ..brep.query import _trim_enclosure
from ..core.errors import UnsupportedError
from ..geom.curve import Circle, Line
from ..geom.surface import PlaneSurface, CylinderSurface, ConeSurface
from .planar import bounds, locate, contact
from .sketch2d import Seg2, Circle2, Arc2


def _project(edge, plane):
    c = edge.curve
    a = plane.to_local(edge.v_start.point)
    if c is None or isinstance(c, Line):
        return Seg2(a,plane.to_local(edge.v_end.point))
    if not isinstance(c,Circle):
        return None
    center = plane.to_local(c.center)
    if edge.v_start is edge.v_end:
        return Circle2(center,c.radius)
    start = math.atan2(a[1]-center[1],a[0]-center[0])
    sign = c.u_dir.cross(c.v_dir).dot(plane.normal)
    return Arc2(center,c.radius,start,start+math.copysign(edge.t1-edge.t0,sign))


def inside_face(face, contour, plane, tol, h):
    # Disjoint boundaries and strict containment of the entire outer disk
    # suffice. An existing trim inside the disk also forbids this shortcut.
    if not face.loops:
        return False
    for loop in face.loops:
        h.stress()
        h.stress_amount((len(contour.entities)+1)*(1+len(loop.coedges)))
        curves = [_project(c.edge,plane) for c in loop.coedges]
        if not curves or None in curves:
            return False
        for a in curves:
            if any(contact(a,b,tol) is not None for b in contour.entities):
                return False
        if locate(curves, contour.entities[0].ends()[0],tol) != (1 if loop.is_outer else -1):
            return False
        if not loop.is_outer and locate(contour.entities,curves[0].ends()[0],tol) >= 0:
            return False
    return True


def _extent(face,plane,axes,h):
    # A linear functional on a plane attains its extrema on the trim.
    # Along each cylinder or cone generator it is affine, so the two
    # ends of the retained segment suffice. This does not hold on spheres.
    if not isinstance(face.surface,(PlaneSurface,CylinderSurface,ConeSurface)):
        return None
    return _trim_enclosure(face,h,frame=(plane.origin,axes))


def through_depth(h,brep,plane,direction):
    """Cover the full forward extent, including extrema between trim vertices."""
    h.stress()
    depth = 0.
    with h.scope():
        h.charge(2048)
        for solid in brep.solids:
            for shell in solid.shells:
                for face in shell.faces:
                    box = _extent(face,plane,(direction,),h)
                    if box is None:
                        raise UnsupportedError("through depth is uncertain for this trimming curve",
                                               code="THROUGH_BOUNDS",hint="specify a finite depth")
                    depth = max(depth,box[1][0])
    return depth


def placement(h,brep,plane,contour,direction,length,cut):
    """Return (entry, exit or None, depth) only for a clear, unambiguous span.

    For a through cut examine the whole forward ray, including other solids
    beyond the first exit. A missing certificate calls for actual intersections.
    """
    h.stress()
    h.stress_amount(len(contour.entities))
    with h.scope():
        h.charge(2048+len(contour.entities)*320)
        boxes = [bounds(e) for e in contour.entities]
        x0,y0 = min(b[0] for b in boxes),min(b[1] for b in boxes)
        x1,y1 = max(b[2] for b in boxes),max(b[3] for b in boxes)
        axes = (plane.xdir,plane.ydir(),direction)
        scale = max(x1-x0,y1-y0,length or 0)
        tol = max(1e-7*scale,1e-7,64*math.ulp(plane.origin.length()))
        start = end = depth = None
        for solid in brep.solids:
            for shell in solid.shells:
                for f in shell.faces:
                    n = sum(len(l.coedges) for l in f.loops)
                    h.stress()
                    h.stress_amount(n)
                    with h.scope():
                        h.charge(2048+n*384)
                        box = _extent(f,plane,axes,h)
                        if box is None:
                            return None
                        lo,hi = box
                        if (hi[0] < x0-tol or lo[0] > x1+tol or hi[1] < y0-tol
                                or lo[1] > y1+tol or hi[2] < -tol
                                or (length is not None and lo[2] > length+tol)):
                            continue
                        surf = f.surface
                        if (not isinstance(surf,PlaneSurface) or
                                surf.normal.cross(direction).length() > 1e-10 or hi[2]-lo[2] > tol):
                            return None
                        dot = surf.normal.dot(direction)*(1 if f.orientation else -1)
                        if not inside_face(f,contour,plane,tol,h):
                            return None
                        z = (surf.origin-plane.origin).dot(direction)
                        if abs(z) <= tol and (dot < 0)==cut and start is None:
                            start = f
                        elif length is None and z > tol and dot > 0 and end is None:
                            end,depth = f,z
                        else:
                            return None
        if start is None or (length is None and (end is None or start.shell is not end.shell)):
            return None
        return start,end,length if length is not None else depth
