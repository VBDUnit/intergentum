# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Coordinate the presentation of close, ordered sweep events."""
import math
from fractions import Fraction as Q

from ..core.linalg import Vec3
from ..geom._projection import Ring
from ..geom._exact import width
from ..geom.section_curve import _numeric
from ..geom.quadric_graph import point_box
from ..geom.section_sweep import Site
from .section_samples import Column, check


def narrow_site(grid,item,errors):
    """Project the enclosure before rounding its world position to binary64.

    The B-rep vertex is accurate to model tolerance. On a column separated
    from its neighbour by less than that, reusing the rounded vertex may
    reverse the order or the orientation of a whole row of triangles.
    """
    if not isinstance(item,Site) or item in errors:
        return
    h = grid.h
    sw = grid.sw
    with h.scope():
        ar = Ring(h)
        radius = min(sw.scale,grid.data.tol)/(1<<64)
        box = point_box(item.graph,item.key,tolerance=radius,h=h)
        p = _numeric(box,grid.data.tol)
        size = sum(width((v.numerator,v.denominator)) for v in
                   (*box[1],*box[2],*sw.origin,sw.scale))
        ar.batch(24,size+width((sw.k,))+4)
        y,z = ((a+b-2*o)/(2*sw.scale) for (a,b),o in zip(box[1:],sw.origin[1:]))
        t = y+sw.k*z
    h.charge(1536+size*2)
    grid.sites[item] = t,z,p
    errors[item] = radius


def transverse(grid,endpoints,alias,step,cuts):
    """Make room for adjacent cuts on a single transverse section.

    Work on the event order, not a bucket of rounded positions. A positive
    displacement along the local section tangent has unit t component and
    zero sweep component. Every owner of that event sees the same offset.
    """
    h = grid.h
    a,b,k = grid.frame
    axis = Vec3(1,-a,-b)
    h.stress_amount(1+len(endpoints))
    for level,cache in endpoints.items():
        x = grid.level(level)
        if level in alias or type(x) is not Q:
            continue
        spacing = step/8
        edges = {}
        for j in (level,level+1):
            for f,c in grid.slabs.get(j,()):
                items = cuts(grid,c,level)
                h.stress_amount(1+len(items))
                for u,v in zip(items,items[1:]):
                    t,z,p = grid.endpoint(u,x,cache)
                    s,_,q = grid.endpoint(v,x,cache)
                    check(t<s,"insufficient transverse event precision")
                    if math.dist(p,q)>=spacing:
                        continue
                    h.stress_amount(12)
                    h.charge(1024)
                    normal = Column(grid,c.sheet,x,f.orientation).normal(t,z)
                    check(normal is not None, "singular event in a narrow transverse interval")
                    direction = axis.cross(normal)
                    den = direction.y+k*direction.z
                    check(den,"unresolved transverse tangent at a tight event")
                    edges[u,v] = t,direction*(1/den)
        h.stress_amount(1+len(edges)*(1+len(edges).bit_length()))
        h.charge(512+512*len(edges))
        for (u,v),(_,direction) in sorted(edges.items(),key=lambda entry:entry[1][0]):
            prior = grid.offsets.get((x,u))
            shift = spacing+(prior.y+k*prior.z if prior else 0.)
            previous = grid.offsets.get((x,v))
            if previous is not None and previous.y+k*previous.z>=shift:
                continue
            delta = direction*shift
            check(delta.length()<grid.resolution/4,"transverse spacing exceeds model tolerance")
            grid.offsets[x,v] = delta
