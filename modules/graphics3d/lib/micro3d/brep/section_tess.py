# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Conforming triangle strips from exact sweep cells, including holes and rims."""
import math
from fractions import Fraction as Q

from ..core.errors import MalformedError
from .section_samples import Column, Samples, check
from .section_integral import Span
from .section_quality import chord, length_targets, improve
from .section_strip import Row, triangulate
from .section_edges import boundary, fits, forward_fan, midpoint
from .section_spacing import narrow_site, transverse


def _cosine(i, n):
    return math.sin(math.pi*i/(2*n))**2


def _prepare_levels(grid):
    """Keep distinct event IDs even when two x values round to the same float.

    Use the integration isolators in narrow slabs. Both neighbours of an
    event must subsequently use the very same rational representative.
    """
    h = grid.h
    h.stress_amount(1+len(grid.slabs))
    h.charge(1024+160*len(grid.slabs))
    resolved = {}
    for j in grid.slabs:
        a,b = grid.level(j-1),grid.level(j)
        if b-a <= 32*max(math.ulp(a),math.ulp(b)):
            span = Span(grid,j)
            span._resolve(54)
            for i,v in ((j-1,span.left),(j,span.right)):
                if i not in resolved or span.bits>resolved[i][0]:
                    resolved[i] = span.bits,v
    grid.levels.update((i,v) for i,(_,v) in resolved.items())


class _Embedding:
    """One bounded, order-preserving placement of narrow mesh columns.

    All decisions and lifts use the original x. For an unresolved cluster
    move along the gradient of the sweep coordinate. Its projection on
    any tangent plane has nonnegative sweep component. Never move
    a CAD vertex or an integration sample.
    """
    def __init__(self, grid, lo, hi):
        self.grid = grid
        self.last = self.placed = None
        grid.h.stress_amount(1+len(grid.data.points))
        a,b,_ = grid.frame
        world = max((max(abs(p.x),abs(p.y),abs(p.z)) for p in grid.data.points.values()),default=0.)
        scale = max(world,*map(abs,grid.origin),abs(float(lo))*grid.scale,abs(float(hi))*grid.scale)
        # Leave space for rounding the three shifted coordinates and
        # for the transverse order on a tightly spaced event row.
        self.step = 16*math.ulp(scale)*(1+abs(a)+abs(b))

    def advance(self, x):
        if self.last == x:
            return
        self.grid.h.stress()
        actual = float(x)*self.grid.scale
        placed = actual if self.placed is None else max(actual,self.placed+self.step)
        check(abs(placed-actual)<=self.grid.data.tol/4,
              "mesh column spacing exceeds the model tolerance")
        self.last,self.placed = x,placed

    def position(self, p):
        return self.place(p,self.last,self.placed)

    def place(self, p, source, placed):
        delta = placed-float(source)*self.grid.scale
        if not delta:
            return p
        a,b,_ = self.grid.frame
        dx = delta/(1+a*a+b*b)
        q = type(p)(p.x+dx,p.y-a*dx,p.z-b*dx)
        check(math.dist(q,p)<=self.grid.data.tol/2, "mesh vertex displacement exceeds model tolerance")
        return q


def _cuts(grid, cell, level):
    if level is None:
        return cell.low, cell.high
    order = grid.sw.orders[level][cell.sheet]
    grid.h.stress_amount(1+len(order))
    grid.h.charge(96+16*len(order))
    i = order.index(cell.low.at(level))
    j = order.index(cell.high.at(level))
    check(i <= j, "disordered strip limits")
    return order[i:j+1]


def _prepare_sites(grid, endpoints):
    """Settle all shared sites before either incident strip emits a vertex."""
    h = grid.h
    errors = {}
    for j,cells in grid.slabs.items():
        h.stress_amount(1+len(cells))
        for level in (j-1,j):
            x = grid.level(level)
            cache = endpoints.setdefault(level,{})
            for _,cell in cells:
                cuts = _cuts(grid,cell,level)
                if type(x) is Q:
                    h.stress_amount(1+len(cuts))
                    for item in cuts:
                        narrow_site(grid,item,errors)
                for i in range(1,len(cuts)):
                    grid.separate(cuts[i-1],cuts[i],x,cache,errors)


def _continuation(grid, tr):
    def incident(j, item):
        cells = grid.slabs.get(j,())
        grid.h.stress_amount(1+len(cells))
        grid.h.charge(192*len(cells))
        return {(f,c.sheet,i) for f,c in cells for i,t in enumerate((c.low,c.high))
                if t is item or t.start is item or t.end is item}

    owners = incident(tr.low+1,tr)
    return (len(owners)==2 and incident(tr.low,tr.start)==owners
            and incident(tr.high+1,tr.end)==owners)


def _mesh_levels(grid, endpoints):
    """Elide redundant transverse samples, never a B-rep feature.

    When two unrelated events project to adjacent floating-point numbers,
    a column between them can be thinner than its own roundoff. Continue
    each track to its own incident site or to its previous sample. Both
    rims must then have identical ordered cuts on every sheet.
    """
    h = grid.h
    h.stress_amount(1+len(grid.slabs))
    alias, tips = {}, {}
    for j,cells in sorted(grid.slabs.items()):
        a,b = grid.bounds(j)
        if j-1 in tips or b-a > 32*max(math.ulp(a),math.ulp(b)):
            continue
        h.stress_amount(1+len(cells)*8)
        h.charge(2048+2048*len(cells))
        left,items = alias.get(j-1,(j-1,{}))
        x = grid.level(left)
        if (b-x)*grid.scale>grid.data.tol/8:
            continue
        limits, extra = {}, {}
        tracks = {tr for _,c in cells for tr in (c.low,c.high)}
        for tr in tracks:
            u = items.get(tr,tr.at(j-1))
            v = tr.at(j)
            if u is not tr and v is not tr:
                # A regular trim may itself have a short edge between
                # successive events. Preserve both vertices and this edge
                # as the end of the next row. Branches may not be folded.
                if (u.marks!=v.marks or tr.marks!=u.marks or u in limits or
                        v in extra or not _continuation(grid,tr)):
                    break
                width = math.ulp(float(b))*grid.scale/128
                if width<=0:
                    break
                for item in (u,v):
                    grid.sites[item] = grid._project_site(grid._site(item,width))
                extra[v] = u
                limits[v] = u
            target = v if u is tr else u
            p = grid.endpoint(u,x,endpoints[left])[2]
            q = grid.endpoint(v,b,endpoints[j])[2]
            if (p-q).length()>grid.data.tol/4:
                break
            limits[tr] = target
        else:
            def rim(c, level):
                result = []
                for item in _cuts(grid,c,level):
                    token = limits.get(item,item)
                    if not result or token is not result[-1]:
                        result.append(token)
                return result
            if all(rim(c,j-1)==rim(c,j) for _,c in cells):
                if extra:
                    tips[j] = extra
                items.update(limits)
                alias[j] = alias[j-1] = left,items
    return alias,tips


def _rim(grid, cell, level, alias):
    cuts = _cuts(grid,cell,level)
    if level not in alias:
        return cuts
    items = alias[level][1]
    result = []
    for item in cuts:
        token = items.get(item,item)
        if not result or token is not result[-1]:
            result.append(token)
    return result


class _Grid(Samples):
    def __init__(self,body,h,step):
        super().__init__(body,h)
        _prepare_levels(self)
        self.goals = length_targets(self,step)
        self.carriers = {}
        self.resolution = float(self.data.tol)
        self.noise = 16*self.resolution/self.scale
        self.offsets = {}

    def endpoint(self,item,x,cache):
        t,z,p = super().endpoint(item,x,cache)
        delta = self.offsets.get((x,item))
        return t,z,p+delta if delta is not None else p


def _within(a,b,u,v,limit):
    return u is None or v is None or chord(a,b,u,v)<=limit


def _span(col, a, b):
    """Parameters of the containing arch, before clipping by the two trims.

    On a sheet, F_z² = D(t) is a quadratic. When concave, D(t) is
    proportional to R² - (t-centre)². Knots on the same angular grid
    then correspond across parallel sections even as either trim slides.
    For an open or ill-conditioned arch use the local interval instead.
    The parameter only proposes t. The height is always lifted from F.
    """
    if col.curve >= 0:
        return None
    centre = col.axis
    f = col.f
    slope = col.b + centre*f[5]
    value = col.c + centre*(col.d+centre*f[1])
    square = (slope*slope-4*f[2]*value)/(-col.curve)
    if not math.isfinite(square) or square <= 0:
        return None
    radius = math.sqrt(square)
    if radius <= 128*math.ulp(1+abs(centre)):
        return None

    def phase(t):
        return math.asin(max(-1.,min(1.,(t-centre)/radius)))/math.pi + .5

    low, high = phase(a), phase(b)
    if low < high:
        return centre, radius, low, high
    return None


def _knot(span, a, b, u, v, lo, hi):
    mid = (u+v)/2
    if span is not None:
        centre, radius, _, _ = span
        # Nearest knot at the coarsest power-of-two spacing fitting
        # this interval. Bound the split ratio so a knot almost on a
        # trim cannot introduce an arbitrarily short extra edge.
        spacing = math.ldexp(1., math.frexp(v-u)[1]-1)
        phase = round(mid/spacing)*spacing
        if u < phase < v:
            t = centre-radius*math.cos(math.pi*phase)
            margin = (hi-lo)*.02
            if lo+margin < t < hi-margin:
                return t, phase
        t = centre-radius*math.cos(math.pi*mid)
    else:
        t = a+(b-a)*math.sin(mid*math.pi/2)**2
    if not lo < t < hi:
        t = (lo+hi)/2
    return t, mid


def _segment(grid, col, start, end, step, *, aligned=True, goal=math.inf):
    """Conforming sample of one mandatory interval of a transverse section."""
    h = grid.h
    a, z0, _ = start
    b, z1, _ = end
    check(a < b, "a chart interval collapsed at an event level")
    h.stress()
    h.charge(896)
    if not col.f[2]:
        return [start, end]
    h.stress_amount(4)
    span = _span(col,a,b) if aligned else None
    lo, hi = span[2:] if span is not None else (0.,1.)
    limit = 2*math.sin(min(step, math.pi)/2)
    result = [start]
    first = start,col.normal(a,z0),lo
    last = end,col.normal(b,z1),hi
    # Two distinct lifts can have the same endpoints only if both
    # are folds. On a regular microscopic arc the endpoints themselves
    # may already be consecutive representable coordinates.
    if math.dist(start[2],end[2])<=getattr(grid,"resolution",0.) and (
            first[1] is not None and last[1] is not None and
            (first[1]-last[1]).length()<=limit and
            _within(start[2],end[2],first[1],last[1],goal) and
            any(abs(2*col.f[2]*z+col.b+col.f[5]*t)>128*math.ulp(1+abs(t)+abs(z))
                for t,z,_ in (start,end))):
        return [start,end]
    stack = [(first,last)]
    while stack:
        h.stress_amount(4)
        h.charge(768)
        left,right = stack.pop()
        p,n0,u = left
        q,n1,v = right
        # Always distinguish the two lifts with the same pair of rims.
        if (left is not first or right is not last) and (
                n0 is None or n1 is None or (
                    (n0-n1).length() <= limit and _within(p[2],q[2],n0,n1,goal))):
            result.append(q)
            continue
        t,mid = _knot(span,a,b,u,v,p[0],q[0])
        if not p[0] < t < q[0]:
            t = midpoint(h,p[0],q[0])
        z,_ = col.lift(t)
        v = grid.world(col.x,t,z)
        check(math.dist(v,p[2]) and math.dist(v,q[2]),
              "transverse refinement exhausted spatial precision")
        sample = (t,z,v), col.normal(t,z), mid
        stack.extend(((sample,right),(left,sample)))
    return result


def _samples(grid, col, points, embedding, placed):
    grid.h.charge(832+448*len(points))
    grid.h.stress_amount(1+len(points))
    return [(embedding.place(p,col.x,placed),col.normal(t,z),t) for t,z,p in points]


def _refit(grid, embedding, row, step):
    """Redistribute movable knots relative to each pair of fixed cuts."""
    grid.h.charge(256+64*len(row.spans))
    points = []
    for a,b in row.spans:
        segment = _segment(grid,row.column,a,b,step,aligned=False,goal=row.goal)
        grid.h.charge(32*len(segment))
        points.extend(segment[:-1])
    points.append(row.spans[-1][1])
    row.samples = _samples(grid,row.column,points,embedding,row.placed)


def _row(grid, cell, x, level, cache, shared, step, face, embedding, alias, tips):
    h = grid.h
    col = Column(grid, cell.sheet, x, face.orientation)
    cuts = _rim(grid,cell,level,alias)
    event = level
    level = alias.get(level,(level,None))[0]
    h.charge(192+112*len(cuts))
    points,spans = [],[]
    for lo,hi in zip(cuts,cuts[1:]):
        key = level,cell.sheet,lo,hi
        if key not in shared:
            shared[key] = _segment(grid,col,grid.endpoint(lo,x,cache),
                                   grid.endpoint(hi,x,cache),step,goal=grid.goals[face.shell])
        spans.append((shared[key][0],shared[key][-1]))
        points.extend(shared[key][:-1])
    points.append(grid.endpoint(cuts[-1],x,cache))
    row = _samples(grid,col,points,embedding,embedding.placed)
    result = Row(col,cell.sheet,embedding.placed,row,spans,grid.goals[face.shell],
                 cell if level is None else None)
    if event in tips:
        for i,tr in ((0,cell.low),(-1,cell.high)):
            site = tr.at(event)
            if site in tips[event]:
                check(len(row)>1, "an event edge needs a regular transverse sector")
                t,z,v = grid.sites[site]
                u = grid.sites[tips[event][site]][2]
                p,_,param = row[i]
                result.tips.append((i,row[i]))
                row[i] = p+(v-u),col.normal(t,z),param
    return result


def _columns(grid, cells, j, count, step, endpoints, *, edges=()):
    """Refine the same x-interval for every incident patch, at any scale.

    The initial schedule follows extent. Small, highly curved pieces in a
    much larger assembly also need angular refinement in this direction.
    """
    h = grid.h
    # Both neighbours must lift, place and later refit a shared event
    # using the identical representative. Converting a float endpoint
    # to Q for only one slab can change world coordinates by one ulp.
    start,end = grid.bounds(j)
    local = type(start) is Q or type(end) is Q
    a,b = (Q(start),Q(end)) if local else (start,end)
    limit = 2*math.sin(min(step, math.pi)/2)

    def sample(x, level):
        check(level is not None or a < x < b, "insufficient sweep resolution")
        h.stress_amount(1+len(cells)*4)
        h.charge(1024+1600*len(cells))
        cache = {} if level is None else endpoints.setdefault(level,{})
        normals,ends = [],[]
        for f,c in cells:
            if not grid.local[c.sheet[0]][2]:
                continue
            col = Column(grid,c.sheet,x,f.orientation)
            t0,z0,p = grid.endpoint(c.low.at(level),x,cache)
            t1,z1,q = grid.endpoint(c.high.at(level),x,cache)
            n0,n1 = col.normal(t0,z0),col.normal(t1,z1)
            if t0 < t1:
                t = (t0+t1)/2
                z,_ = col.lift(t)
                mid = col.normal(t,z)
            else:
                mid = n0
            normals.extend((n0,mid,n1))
            ends.append((t0,t1,p,q,n0,n1,grid.goals[f.shell],f.orientation))
        return x,level,cache,normals,ends

    def forward(first, last):
        # A disjoint pair of transverse ranges may force all triangle
        # fans across a reversing trim. Test the chord in the tangent
        # planes at both ends before committing either incident strip.
        narrow = local or type(first[0]) is Q or type(last[0]) is Q
        dx = float(Q(last[0])-Q(first[0]) if narrow else last[0]-first[0])*grid.scale
        a1,a2,_ = grid.frame
        # The placement may add distance along the sweep gradient.
        # Its tangential component is lift * (1 - cos(angle)**2).
        lift = max(0.,getattr(grid,"spacing",0.)-dx)
        for (u,v,p,q,n,m,goal,orient),(r,s,y,z,g,f,_,_) in zip(first[4],last[4]):
            if not (_within(p,y,n,g,goal) and _within(q,z,m,f,goal)):
                return False
            if u==v or r==s:
                # A fan has no choice of diagonal at its tip. Reserve
                # half the angular budget for each direction there.
                if first[1] is not None and last[1] is not None:
                    if u==v and r==s:
                        return False
                    if any(i is not None and j is not None and (i-j).length()>limit/2
                           for i,j in ((n,g),(m,f))):
                        return False
            # A tip can itself be outside the opposite interval.
            # Splitting its base cannot fix a reversed tangent chord.
            if s<u or v<r:
                for d,ends in ((y-p,(n,g)),(z-q,(m,f))):
                    for w in ends:
                        if w is None:
                            continue
                        projection = w.x-a1*w.y-a2*w.z
                        delta = d.dot(w)*projection-dx
                        if lift:
                            delta -= lift*(1-projection**2/(1+a1*a1+a2*a2))
                        if delta>=0 and not forward_fan(grid,delta,orient,p,q,y,z,n,m,g,f):
                            return False
        return True

    first = sample(start,j-1)
    yield first[:3]
    for i in range(1,count+1):
        fraction = _cosine(i,count)
        if i==count:
            right = sample(end,j)
        else:
            x = a+(b-a)*(Q(fraction) if local else fraction)
            if not first[0]<x<b:
                x = midpoint(h,first[0],b)
            right = sample(x,None)
        stack = [right]
        while stack:
            last = stack.pop()
            h.stress_amount(1+len(first[3])+3*len(first[4]))
            check(first[0]<last[0], "insufficient sweep resolution")
            if all(p is None or q is None or (p-q).length() <= limit
                   for p,q in zip(first[3], last[3])) and forward(first,last) and fits(
                       grid,edges,first,last,limit/2):
                yield last[:3]
                first = last
            else:
                check(float(last[0]-first[0])*grid.scale>0, "unresolved curve at a sweep level")
                x = midpoint(h,first[0],last[0])
                stack.extend((last,sample(x,None)))


def _build(body, step, h, wire):
    grid = _Grid(body,h,step)
    out = []
    if not grid.slabs:
        return out
    lo = min(grid.bounds(j)[0] for j in grid.slabs)
    hi = max(grid.bounds(j)[1] for j in grid.slabs)
    strips = []
    end_rows = {}
    endpoints = {}
    _prepare_sites(grid,endpoints)
    alias,tips = _mesh_levels(grid,endpoints)
    embedding = _Embedding(grid,lo,hi)
    grid.spacing = embedding.step
    transverse(grid,endpoints,alias,embedding.step,_cuts)
    for j,cells in sorted(grid.slabs.items()):
        if j in alias and alias[j][0]<j:
            continue
        h.stress_amount(1+2*len(cells))
        h.charge(1024+416*len(cells))
        a,b = grid.bounds(j)
        curved = any(grid.local[c.sheet[0]][2] for f,c in cells)
        # Shared abscissae, including on adjacent faces of different degrees.
        # Shrink the step near critical levels, where slopes may be infinite.
        count = max(1,math.ceil(math.pi*math.sqrt((b-a)/(hi-lo))/step)) if curved else 1
        tracks = {t for _,c in cells for t in (c.low,c.high)}
        if count == 1:
            # One chord spans a narrow slab unless two distinct paths
            # would become the same edge. Flat cells may be bounded by
            # curved trims with no usable normal variation.
            h.stress_amount(1+len(tracks))
            h.charge(256+192*len(tracks))
            paths = {(t.at(j-1),t.at(j)) for t in tracks}
            if len(paths) < len(tracks) or (not curved and any(
                    any(r[:6]) for t in tracks for r in t.graph.carriers)):
                count = 2
        h.stress_amount(1+count*len(cells))
        prev = {}
        edges = boundary(grid,cells)
        for x,level,cache in _columns(grid,cells,j,count,step,endpoints,edges=edges):
            if level in alias:
                first,items = alias[level]
                x,cache = grid.level(first),endpoints[first]
            embedding.advance(x)
            if wire:
                h.stress_amount(1+len(tracks))
                h.charge(512*len(tracks))
                for tr in tracks:
                    item = tr.at(level) if level is not None else tr
                    if level in alias:
                        item = items.get(item,item)
                    p = embedding.position(grid.endpoint(item,x,cache)[2])
                    if level in tips and tr.at(level) in tips[level]:
                        v = grid.sites[tr.at(level)][2]
                        u = grid.sites[item][2]
                        out.append((p,p+(v-u)))
                        p = out[-1][1]
                    if tr in prev:
                        out.append((prev[tr],p))
                    prev[tr] = p
            else:
                h.charge(256*len(cells))
                shared = {} if level is None else end_rows
                for f,c in cells:
                    row = _row(grid,c,x,level,cache,shared,step,f,embedding,alias,tips)
                    if c in prev:
                        strips.append((f,prev[c],row))
                    prev[c] = row
    if wire:
        return out
    triangulate(grid,strips,embedding,out,lambda row: _refit(grid,embedding,row,step))
    if out:
        improve(grid,out,step,strips)
    return out


def sample_regions(body, step, h, *, wire=False):
    h.stress()
    if not math.isfinite(step) or step<=0 or not math.isfinite(math.pi/step):
        raise MalformedError("finite positive representable step required for implicit sheets")
    with h.scope():
        result = _build(body,float(step),h,wire)
    h.charge(512+len(result)*(384 if wire else 1248))
    return result
