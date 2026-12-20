# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Local approximation of a trimmed quadric. All decisions are in object units."""
import math

from ..core.errors import CoreGapError
from ..core.linalg import Vec3
from .section_samples import Column


def length_targets(grid, step):
    """Choose one chord indicator per connected shell, independent of placement.

    Use the diameter of the box of mandatory sites, with the projected
    sweep width as a lower bound. A shell may have very few distinct sites.
    One sixth of that size is the reference radius for the ordinary
    angular sagitta. This is a sampling policy, not an STL error bound.
    """
    h = grid.h
    cells = grid.data.cells
    h.charge(2048+768*len(cells))
    h.stress_amount(1+len(cells))
    boxes = {}
    a,b,_ = grid.frame
    for face,group in cells.items():
        box = boxes.setdefault(face.shell,[math.inf]*4+[-math.inf]*4)
        h.stress_amount(1+len(group)+len(face.loops))
        for c in group:
            box[3] = min(box[3],c.slab-1)
            box[7] = max(box[7],c.slab)
        for loop in face.loops:
            h.stress_amount(1+len(loop.coedges))
            for ce in loop.coedges:
                for i,t in enumerate(ce.vertex.point):
                    box[i] = min(box[i],t)
                    box[i+4] = max(box[i+4],t)
    result = {}
    factor = math.sin(min(step,math.pi)/4)**2/3
    for shell,box in boxes.items():
        span = float(grid.level(box[7])-grid.level(box[3]))*grid.scale/math.hypot(1,a,b)
        size = math.hypot(*(box[i+4]-box[i] for i in range(3)))
        result[shell] = max(float(grid.data.tol),max(span,size)*factor)
    return result


def chord(a, b, u, v):
    """Endpoint tangent indicator, shared with the CAD face attributes.

    For a quadratic with endpoints on F=0, grad F(a) dot (b-a)
    equals minus the quadratic part evaluated on b-a. Its quarter
    gives the midpoint residual. The unit normals normalise it by
    the two endpoint gradient lengths. Keep the larger estimate.
    """
    d = b-a
    return max(abs(d.dot(u)),abs(d.dot(v)))/4


def deviation(points, normals):
    a,b,c = points
    i,j,k = normals
    return max(chord(a,b,i,j),chord(b,c,j,k),chord(c,a,k,i))


def _key(p):
    return p.x,p.y,p.z


def _quality(triangle,axis):
    """A positive turn in the source chart and a positive lift at every corner."""
    face,(p,q,r),(i,j,k) = triangle
    x,y = q-p,r-p
    n = x.cross(y)
    turn = n.dot(axis) if face.orientation else -n.dot(axis)
    # Reject nearly collinear projections in optional edits. The original
    # triangles must pass this test too, so both triangulations cover
    # exactly the same polygon with the same winding in the chart.
    if not (turn > 128*math.ulp(1.)*x.length()*y.length()*axis.length()):
        return None
    d = min(n.dot(i),n.dot(j),n.dot(k))
    if d<=0:
        return None
    length = n.length()
    if not length:
        return None
    z = r-q
    return d/length,length,max(x.dot(x),y.dot(y),z.dot(z))/length


def _score(items):
    return (min(r[0] for r in items),max(r[2] for r in items),
            sum((1-r[0])*r[1] for r in items))


def _improvement(old, new):
    # Improve the worst direction without buying a thinner sliver or
    # increasing the area-weighted squared difference of unit normals.
    return new[0]>old[0] and new[1]<=old[1] and new[2]<=old[2]


def _exchange(grid, triangles, axis, cosine, todo, sides):
    h = grid.h
    h.stress_amount(len(todo)*(1+len(todo).bit_length()))
    h.charge(1024+352*len(todo))
    used = set()
    for _,i in sorted(todo):
        if i in used:
            continue
        face,vs,ns = triangles[i]
        h.stress_amount(4)
        first = _quality(triangles[i],axis)
        if first is None:
            continue
        best = None
        for j in range(3):
            a,b,c = vs[j-1],vs[j],vs[j-2]
            u,v,w = ns[j-1],ns[j],ns[j-2]
            reverse = sides.get((_key(b),_key(a)))
            if reverse is None:
                continue
            other,k = reverse
            second,ps,ms = triangles[other]
            if other in used or face is not second:
                continue
            if _key(ms[k-1])!=_key(v) or _key(ms[k])!=_key(u):
                continue
            d,z = ps[k-2],ms[k-2]
            edge = _key(c),_key(d)
            if edge in sides or edge[::-1] in sides:
                continue
            h.stress_amount(12)
            if w.dot(z)<min(cosine,u.dot(v)):
                continue
            if chord(c,d,w,z)>max(grid.goals[face.shell],chord(a,b,u,v)):
                continue
            left = face,(c,d,b),(w,z,v)
            right = face,(d,c,a),(z,w,u)
            old = _quality(triangles[other],axis)
            x,y = _quality(left,axis),_quality(right,axis)
            if not (old and x and y):
                continue
            score = _score((x,y))
            previous = _score((first,old))
            if _improvement(previous,score) and (not best or score[0]>best[0]):
                best = score[0],other,left,right,edge
        if best:
            _,other,left,right,edge = best
            h.charge(512)
            triangles[i],triangles[other] = left,right
            used.update((i,other))
            # The two faces are frozen for this pass. Keep even the
            # old keys occupied, so no opposite pair is introduced.
            sides[edge] = i,1


def _shift(grid, triangles, axis, candidates, stars, cosine, allowed):
    h = grid.h
    h.charge(1024+128*len(candidates))
    h.stress_amount(len(candidates)*(1+len(candidates).bit_length()))
    used = set()
    for _,key in sorted(candidates):
        star = stars[key]
        if len(star)>16 or any(i in used for i,j in star):
            continue
        face = triangles[star[0][0]][0]
        if any(triangles[i][0] is not face for i,j in star):
            continue
        with h.scope():
            h.stress_amount(4*len(star))
            h.charge(4096+2048*len(star))
            # A candidate can project onto a singular fibre of a trim.
            # Only the optional trial may be declined. Never catch a
            # limit exhaustion or a failure of the initial tessellation.
            try:
                change = _relocate(grid, triangles, face, star, key, axis, cosine, allowed[key])
            except CoreGapError as exc:
                if exc.code!="SECTION_PRECISION":
                    raise
                continue
        if change:
            h.charge(768*len(star))
            for i,t in change.items():
                used.add(i)
                triangles[i] = t


def _relocate(grid, triangles, face, star, key, axis, cosine, cell):
    """An interior sample can move within its open sweep cell, on its own lift."""
    h = grid.h
    ring = [triangles[i][1][j-1] for i,j in star]
    ends = {_key(v) for v in ring}
    if len(ends)!=len(star) or ends!={_key(triangles[i][1][j-2]) for i,j in star}:
        return
    old = [_quality(triangles[i],axis) for i,j in star]
    if not all(old):
        return
    score = _score(old)
    original = Vec3(*key)
    a,b,k = grid.frame

    def chart(p):
        x,y,z = ((q-o)/grid.scale for q,o in zip(p,grid.origin))
        return x-a*y-b*z,y+k*z

    lo,hi = grid.bounds(cell.slab)
    margin = (1+abs(a)+abs(b)+abs(k))*float(grid.data.tol)/grid.scale
    if not lo+margin<hi-margin:
        return
    delta = Vec3(*(math.fsum(t)/len(t) for t in zip(*ring)))-original
    sag = max(deviation(*triangles[i][1:]) for i,j in star)
    dot = min(cosine,min(triangles[i][2][j].dot(triangles[i][2][j-1]) for i,j in star))
    options = []
    for amount in (1.,.5,.25):
        h.stress_amount(7+5*len(star))
        x,t = chart(original+delta*amount)
        if not lo+margin<x<hi-margin:
            continue
        col = Column(grid,cell.sheet,x,face.orientation)
        try:
            z,_ = col.lift(t)
        except CoreGapError:
            continue
        n = col.normal(t,z)
        if n is None or any(n.dot(triangles[i][2][j-1])<dot for i,j in star):
            continue
        v = grid.world(x,t,z)
        edits = {}
        tests = []
        for i,j in star:
            pts,ns = list(triangles[i][1]),list(triangles[i][2])
            pts[j],ns[j] = v,n
            item = face,tuple(pts),tuple(ns)
            q = _quality(item,axis)
            if not q or deviation(item[1],item[2])>sag:
                break
            tests.append(q)
            edits[i] = item
        else:
            new = _score(tests)
            if _improvement(score,new):
                options.append((new,x,t,edits))
    # Confirm actual curved trims at the proposed abscissa. A straight
    # polygon boundary in the chart is insufficient near a concave trim.
    for _,x,t,edits in sorted(options,key=lambda item:-item[0][0]):
        cache = {}
        if grid.track(cell.low,x,cache)[0]+margin<t<grid.track(cell.high,x,cache)[0]-margin:
            return edits


def improve(grid, triangles, step, strips):
    """Two bounded independent sets of edits. No changes to the boundary."""
    h = grid.h
    a,b,k = grid.frame
    axis = Vec3(b-a*k,-k,1.)
    limit = math.cos(min(step,math.pi/4))
    cosine = math.cos(min(step,math.pi))
    h.charge(4096)
    h.stress_amount(1+4*len(triangles))
    todo = []
    nearby = set()
    for i,(face,pts,ns) in enumerate(triangles):
        p,q,r = pts
        n = (q-p).cross(r-p)
        val = min(n.dot(ns[0]),n.dot(ns[1]),n.dot(ns[2]))
        size = n.length()
        if size and (val<limit*size or deviation(pts,ns)>grid.goals[face.shell]):
            h.charge(832)
            nearby.update(map(_key,pts))
            todo.append((val/size,i))
    if not todo:
        return
    h.stress_amount(1+len(triangles))
    sides = {}
    local = []
    for i,(_,pts,ns) in enumerate(triangles):
        keys = tuple(map(_key,pts))
        if any(v in nearby for v in keys):
            h.charge(1024)
            local.append(i)
            for j in range(3):
                sides[keys[j-1],keys[j]] = i,j
    _exchange(grid,triangles,axis,cosine,todo,sides)
    h.stress_amount(1+3*len(local))
    h.charge(512*len(nearby))
    stars = {}
    candidates = {}
    # Both sides of any flip touch an original candidate, hence all
    # incident triangles of each candidate remain in the local list.
    for i in local:
        t = triangles[i]
        q = _quality(t,axis)
        for j,p in enumerate(t[1]):
            key = _key(p)
            if key in nearby:
                h.charge(144)
                stars.setdefault(key,[]).append((i,j))
                if q and q[0]<limit:
                    candidates[key] = min(q[0],candidates.get(key,1.))
    # Only open columns have movable vertices. Visit each once as
    # the left column. Endpoints of cuts and entire event rows stay fixed.
    if not candidates:
        return
    h.stress_amount(1+len(strips))
    h.charge(1024+288*len(candidates))
    allowed = {}
    for _,row,_ in strips:
        if row.interior is None:
            continue
        h.stress_amount(len(row.samples))
        for index in range(1,len(row.samples)-1):
            p = row.samples[index][0]
            key = _key(p)
            if key in candidates:
                allowed[key] = row.interior
    _shift(grid,triangles,axis,[(candidates[k],k) for k in allowed],stars,cosine,allowed)
