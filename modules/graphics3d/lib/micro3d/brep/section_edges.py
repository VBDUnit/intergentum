# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""A common geometric stopping rule for knots on analytic trim curves.

The sweep fixes incidence and supplies mandatory stations. An interval is
only a proposal, whatever the density of the auxiliary cuts. Test the
physical curve in object units, independently of the face-normal tests.
"""
from fractions import Fraction as Q
import math

from ..core.linalg import Vec3
from ..geom.implicit import _gradient, _value
from ..geom._projection import Ring


def _unit_form(f):
    m = max(map(abs,f))
    return tuple(c/m for c in f)


def _tangent(forms, xyz, noise):
    a,b = (Vec3(*_gradient(f,xyz)) for f in forms)
    d = a.cross(b)
    length = d.length()
    # Do not normalise an unresolved cross product at a contact.
    if length <= noise*(a.length()+b.length()+noise):
        return None
    return d*(1/length)


def _conic_strip(grid,forms,p,q,chord,goal):
    """Bound a regular conic arc between parallels to its chord.

    Along P+s*D+y*N, with N in the plane and perpendicular to D, the
    quadratic is the interpolation of the endpoint residuals minus
    s*(1-s)*Q(D) plus y*B(s)+y*y*Q(N). B is linear. Opposite signs on
    both sides of the strip bracket the same branch for all 0<=s<=1.
    This also covers a maximum far from the sweep parameter midpoint.
    """
    grid.h.stress_amount(10)
    plane,f = forms
    n = Vec3(*plane[6:9]).cross(chord).normalized()
    pure = f[:6]+(0.,)*4
    a,b = [tuple((w-o)/grid.scale for w,o in zip(v,grid.origin)) for v in (p,q)]
    u = Vec3(*_gradient(f,a)).dot(n)
    v = Vec3(*_gradient(f,b)).dot(n)
    if u*v<=0:
        return False
    h = goal/grid.scale
    d = tuple(w/grid.scale for w in chord)
    residual = max(abs(_value(f,a)),abs(_value(f,b)))
    return residual+abs(_value(pure,d))/4+h*h*abs(_value(pure,n)) < h*min(abs(u),abs(v))


def _acceptable(grid,tr,forms,goal,limit,p,q,mid,cache):
    # The two quadrics are the owners of the *branch*. For a fold they
    # are the surface and its polar plane, not two copies of one normal.
    chord = q-p
    length = chord.length()
    threshold = min(4*goal,limit*length)
    short = length<=grid.resolution

    def tangent(v):
        xyz = tuple((w-o)/grid.scale for w,o in zip(v,grid.origin))
        return _tangent(forms,xyz,grid.noise)

    if not short:
        u,v = tangent(p),tangent(q)
        for t in (u,v):
            if t is not None and t.cross(chord).length()>threshold:
                return False
        # A regular monotone conic arc is convex. If the two tangents
        # point the same way along the chord, its height is at most the
        # height of their wedge, bounded by L/2 times the larger slope.
        # This filter does not apply to a spatial quartic or a contact.
        if (not any(forms[0][:6]) and u is not None and v is not None
                and u.dot(chord)*v.dot(chord)>0):
            if all(length*t.cross(chord).length()<=2*goal*abs(t.dot(chord)) for t in (u,v)):
                return True
            return _conic_strip(grid,forms,p,q,chord,goal)
    # Check the ordered lift as well. Two endpoint tangents alone can
    # agree across a change of curvature. At a singular end the secants
    # supply the missing one-sided direction.
    t,z = grid.track(tr,mid,cache)
    r = grid.world(mid,t,z)
    if short:
        return max((r-p).length(),(q-r).length())<=grid.resolution
    for d in (r-p,q-r):
        if d.dot(chord)<0 or d.cross(chord).length()>length*min(goal,limit*d.length()):
            return False
    t = tangent(r)
    return t is None or t.cross(chord).length()<=threshold


def boundary(grid,cells):
    """Include trims and chart seams. Same-sheet cuts are internal."""
    h = grid.h
    h.stress_amount(1+len(cells)*2)
    h.charge(512+768*len(cells))
    branches = {}
    for face,c in cells:
        for tr in (c.low,c.high):
            if tr not in branches:
                branches[tr] = [c.sheet,grid.goals[face.shell],False]
            else:
                row = branches[tr]
                row[1] = min(row[1],grid.goals[face.shell])
                row[2] |= row[0]!=c.sheet
    result = []
    for tr,(_,goal,shared) in branches.items():
        if not shared:
            continue
        key = id(tr.graph)
        if key not in grid.carriers:
            h.stress_amount(24)
            h.charge(1536)
            pair = tr.graph.carriers
            grid.carriers[key] = (tuple(map(_unit_form,pair))
                                  if any(any(f[:6]) for f in pair) else None)
        if grid.carriers[key]:
            result.append((tr,grid.carriers[key],goal))
    return result


def fits(grid,branches,first,last,limit):
    if not branches:
        return True
    h = grid.h
    with h.scope():
        h.stress_amount(1+18*len(branches))
        h.charge(4096+128*len(branches))
        a,b = first[0],last[0]
        mid = midpoint(h,a,b)
        cache = {}
        for tr,forms,goal in branches:
            p = grid.endpoint(tr.at(first[1]),first[0],first[2])[2]
            q = grid.endpoint(tr.at(last[1]),last[0],last[2])[2]
            if not _acceptable(grid,tr,forms,goal,limit,p,q,mid,cache):
                return False
    return True


def midpoint(h,a,b):
    if type(a) is not Q and type(b) is not Q:
        x = (a+b)/2
        if a<x<b:
            return x
    # Request a narrow lift before rounding the new parameter.
    with h.scope():
        ar = Ring(h)
        bits = sum(max(v.numerator.bit_length(),v.denominator.bit_length())
                   if type(v) is Q else 1075 for v in (a,b))
        ar.batch(8,bits+3)
        x = (Q(a)+Q(b))/2
    h.charge(256+bits)
    return x


def forward_fan(grid,delta,orientation,p,q,y,z,n,m,g,f):
    """At a turning point zero projected speed need not reverse a fan.

    The tangent test is a subdivision predictor, not the orientation
    predicate. Inside the uncertainty of a single event require a strict
    outward sign at every corner of the fan. Every actual triangle is
    still checked against its own oriented normals during strip assembly.
    """
    if (p is q)==(y is z):
        return False
    a,b,_ = grid.frame
    if delta>getattr(grid,"resolution",0.)*math.hypot(1,a,b):
        return False
    grid.h.stress_amount(8)
    cross = (y-p).cross((z if p is q else q)-p)
    signs = [cross.dot(w) for w in (n,m,g,f) if w is not None]
    return bool(signs) and (min(signs)>0 if orientation else max(signs)<0)
