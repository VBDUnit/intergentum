# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Sample oriented faces once. Keep geometry, face identity and corner attributes distinct."""
import math

from ..brep.convert import _brep_to_mesh
from ..brep.validate import require_brep
from ..core.errors import MalformedError, UnsupportedError
from ..geom.curve import Circle, Line
from ..geom.surface import PlaneSurface, CylinderSurface
from ..core.limits import _builder_h
from ..mesh.topology import require_solid


def body_geometry(body, h, *, poly=False, ang_step=0.2):
    """CadBody carries tags and requires a solid. A bare B-rep may describe a sheet."""
    h = _builder_h(h)
    if hasattr(body, "face_identities") and not body.is_empty():
        require_brep(body.brep, h, "CAD conversion")
    ids = body.face_identities() if hasattr(body, "face_identities") else None
    result = _brep_to_mesh(getattr(body, "brep", body), ang_step, h, ids, poly=poly)
    if ids is not None and not body.is_empty():
        require_solid(result, h, "CAD to " + type(result).__name__,
                      indexed_shells=sum(len(s.shells) for s in body.brep.solids))
    return result

def _precision_error(reason):
    return UnsupportedError(reason, code="TESSELLATION_TOLERANCE",
                            hint="use positive scene units and radians on analytic CAD, or omit both tolerances")


def sample_for_export(body, h, world, tolerance, angular_tolerance):
    """World-space chord error in scene units. Angle is the local surface sweep in radians.

    A triangle on a circular cylinder projects into the convex hull of an arc.
    Its maximum inward radial error is bounded by the sagitta of that arc.
    Planes have zero interior error and the same bound applies at circular trims.
    """
    h.stress()
    for name, value in (("tolerance", tolerance), ("angularTolerance", angular_tolerance)):
        if value is not None and (not isinstance(value, (float, int)) or isinstance(value, bool)
                                  or not math.isfinite(value) or value <= 0):
            raise _precision_error("%s must be a positive finite number" % name)
    if angular_tolerance is not None and angular_tolerance > math.pi:
        raise _precision_error("angularTolerance is in radians, in (0, pi]")
    if body is None or body.is_empty():
        raise _precision_error("STL tolerance requires an analytic CAD body. Omit it for a finished mesh.")
    brep = body.brep
    radius = 0.0
    for face in brep.faces():
        h.stress()
        if not isinstance(face.surface, (PlaneSurface, CylinderSurface)):
            raise _precision_error("STL tolerances: no verified error bound for %s" % type(face.surface).__name__)
        radius = max(radius, getattr(face.surface, "radius", 0.0))
        if getattr(face, "tess_ang_step", None) is not None:
            raise _precision_error("STL tolerances conflict with a face-specific angular step")
    for e in brep.all_edges():
        h.stress()
        if not isinstance(e.curve, (Line, Circle)):
            raise _precision_error("STL tolerances: unsupported trim %s" % type(e.curve).__name__)
        radius = max(radius, getattr(e.curve, "radius", 0.0))
    a = world.m
    # sqrt(||A^T A||_inf) bounds the maximum stretch, including shear and nonuniform scale.
    scale = math.sqrt(max(sum(abs(sum(a[4*k+i]*a[4*k+j] for k in range(3)))
                              for j in range(3)) for i in range(3)))
    step = min(angular_tolerance or 0.2, math.pi/2)
    if tolerance is not None and radius*scale:
        # Reserve half the error budget for coordinate storage in two float32 frames.
        step = min(step, 4*math.asin(math.sqrt(min(1.0, tolerance/(4*radius*scale)))))
    if radius and step < 1e-3:
        raise _precision_error("STL tolerance requires an angular step below the 0.001 rad tessellator limit")
    mesh = body_geometry(body, h, ang_step=max(1e-3, step) if radius else 0.2)
    h.stress_amount((len(mesh.positions)+len(mesh.indices))/16)
    if tolerance is not None:
        local = max(map(abs, mesh.positions), default=0.0)
        extent = max(abs(a[i+3])+sum(abs(a[i+j])*local for j in range(3)) for i in (0,4,8))
        if math.sqrt(3)*(local*scale+extent)*2**-24 > tolerance/2:
            raise _precision_error("STL tolerance is below the available float32 precision at this placement")
    normals = mesh.corners.column("normal")[1]
    limit = (2*math.sin(0.5*step) + 3e-7)**2
    for i in range(0, len(normals), 9):
        for j,k in ((0,3),(3,6),(6,0)):
            if sum((normals[i+j+t]-normals[i+k+t])**2 for t in range(3)) > limit:
                raise _precision_error("STL triangle %d exceeds the requested angular step" % (i//9))
    return mesh
