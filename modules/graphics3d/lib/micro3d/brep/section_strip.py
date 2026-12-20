# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Conforming refinement of transverse rows on implicit surface patches."""
from .section_samples import check
from .section_edges import midpoint


def _triangle(face, p, q, r):
    seq = (p,q,r) if face.orientation else (r,q,p)
    a,b,c = points = tuple(v[0] for v in seq)
    ns = tuple(v[1] for v in seq)
    if None in ns:
        # A cone vertex has a different limit in each sector.
        regular = [v for v in ns if v is not None]
        check(regular, "no regular sector at a singular vertex")
        n = regular[0] if len(regular)==1 else (regular[0]+regular[1]).normalized()
        ns = tuple(v or n for v in ns)
    normal = (b-a).cross(c-a)
    return all(normal.dot(v)>0 for v in ns), (face,points,ns)


def _route(h, face, a, b, moves):
    """Minimise inward triangles, then deviation from the initial path.

    Paths interleave two polylines. At each depth keep only the original
    cut and its two immediate neighbours. This allows adjacent diagonal
    exchanges with linear work and storage, even for long thin rows.
    """
    h.stress_amount(16*len(moves))
    h.charge(896*len(moves)+4096)
    cost = {0:(0,0)}
    previous = []
    goal = 0
    for depth, advance in enumerate(moves):
        goal += advance
        choices = {}
        for i,score in cost.items():
            j = depth-i
            for move in (True,False):
                k = i+move
                if k>=len(a) or depth+1-k>=len(b) or abs(k-goal)>1:
                    continue
                ok,_ = _triangle(face,a[i],b[j],a[i+1] if move else b[j+1])
                item = (score[0]+(not ok),score[1]+abs(k-goal)),move
                if k not in choices or item < choices[k]:
                    choices[k] = item
        cost = {i:x for i,(x,_) in choices.items()}
        previous.append({i:x for i,(_,x) in choices.items()})
    i = len(a)-1
    for k in range(len(moves)-1,-1,-1):
        moves[k] = previous[k][i]
        i -= moves[k]


class Row:
    """One ordered part of a transverse section, possibly shared in pieces."""
    __slots__ = ("column","placed","key","samples","tips","spans","goal","interior")

    def __init__(self, column, sheet, placed, samples, spans, goal=None, interior=None):
        self.column = column
        self.key = column.x, sheet
        self.placed = placed
        self.samples = samples
        self.spans = spans
        self.goal = goal
        self.interior = interior
        self.tips = []

    def split(self, grid, embedding, marks):
        old = self.samples
        h = grid.h
        h.stress_amount(1+len(old))
        h.charge(256+32*len(old))
        row = [old[0]]
        for p,q in zip(old,old[1:]):
            if (p[2],q[2]) in marks:
                h.stress_amount(6)
                h.charge(960)
                check(p[2]<q[2], "disordered transverse refinement")
                t = midpoint(h,p[2],q[2])
                col = self.column
                z,_ = col.lift(t)
                v = embedding.place(grid.world(col.x,t,z),col.x,self.placed)
                check((v-p[0]).length()>0 and (v-q[0]).length()>0,
                      "transverse refinement exhausted spatial precision")
                row.append((v,col.normal(t,z),t))
            row.append(q)
        if len(row)==len(old):
            return False
        self.samples = row
        return True


def _zip(h, face, first, last, out, refine):
    a,b = first.samples,last.samples
    h.stress_amount(3*(len(a)+len(b)))
    h.charge(720*(len(a)+len(b)))
    moves = []
    i = j = 0
    bad = False
    while i+1<len(a) or j+1<len(b):
        p,q = a[i],b[j]
        go = j+1==len(b)
        if i+1<len(a) and not go:
            # For curved patches connect nearby directions of the
            # normal field. On flat or singular sectors use the
            # shorter spatial diagonal. Neither decision overrides
            # the signed tests against the three analytic normals.
            x,y = a[i+1],b[j+1]
            if first.column.f[2] and None not in (p[1],q[1],x[1],y[1]):
                go = x[1].dot(q[1]) >= y[1].dot(p[1])
            else:
                go = (x[0]-q[0]).length() <= (p[0]-y[0]).length()
        ok,t = _triangle(face,p,q,a[i+1] if go else b[j+1])
        bad |= not ok
        moves.append(go)
        out.append(t)
        i += go
        j += not go
    if not bad:
        return
    with h.scope():
        _route(h,face,a,b,moves)
    out.clear()

    def mark(row, k):
        samples = row.samples
        if 0<=k<len(samples)-1:
            h.charge(400)
            refine.setdefault(row.key,set()).add((samples[k][2],samples[k+1][2]))

    i = j = 0
    for go in moves:
        ok,t = _triangle(face,a[i],b[j],a[i+1] if go else b[j+1])
        if not ok:
            # Bisect both sides. Refining only the base leaves the long
            # diagonal to a fixed opposite vertex in every descendant.
            mark(first if go else last, i if go else j)
            row,k = (last,j) if go else (first,i)
            mark(row,k-1)
            mark(row,k)
        out.append(t)
        i += go
        j += not go


def _aligned(grid,a,b):
    """Two nearly coincident rows already have a knot correspondence.

    Keep both geometric evaluations. A unilateral refit or split of these
    rows creates a longitudinal mismatch far wider than the whole strip.
    """
    if (len(a.samples)<2 or len(a.samples)!=len(b.samples) or a.tips or b.tips or
            abs(b.placed-a.placed)>grid.resolution):
        return False
    grid.h.stress_amount(2*len(a.samples))
    return all((p[0]-q[0]).length()<=grid.resolution for p,q in zip(a.samples,b.samples))


def _sync_splits(h,pairs,refine):
    """Propagate a requested bisection through aligned rows, once per interval."""
    links = {}
    for a,b in pairs:
        check(len(a.samples)==len(b.samples), "inconsistent refinement on a narrow strip")
        h.stress_amount(2+4*len(a.samples))
        h.charge(1024*len(a.samples))
        for i in range(len(a.samples)-1):
            u,v = ((r.key,(r.samples[i][2],r.samples[i+1][2])) for r in (a,b))
            links.setdefault(u,[]).append(v)
            links.setdefault(v,[]).append(u)
    stack = [(k,t) for k,t in links if t in refine.get(k,())]
    added = 0
    while stack:
        for key,span in links[stack.pop()]:
            h.stress()
            if span not in refine.get(key,()):
                h.charge(512)
                refine.setdefault(key,set()).add(span)
                stack.append((key,span))
                added += 1
    return added


def triangulate(grid, strips, embedding, out, refit):
    """Propagate splits to both incident strips, including event rows."""
    if not strips:
        return
    h = grid.h
    h.charge(2368+384*len(strips))
    h.stress_amount(1+len(strips))
    parts = [[] for _ in strips]
    active = range(len(strips))
    owners = None
    # Different rows can first encounter a propagated obstruction on
    # different passes. Each owns one chance to redistribute its knots.
    fixed = set()
    # Bound propagation even if the remaining obstruction lies along
    # a trim that cannot be sampled at this working precision.
    depth = 0
    while active:
        depth += 1
        check(depth<=32, "transverse subdivision did not converge")
        refine = {}
        for i in active:
            parts[i].clear()
            _zip(h,*strips[i],parts[i],refine)
        if not refine:
            break
        if owners is None:
            h.charge(1664*len(strips))
            h.stress_amount(2*len(strips))
            owners = {}
            pairs = []
            for i,(_,a,b) in enumerate(strips):
                if _aligned(grid,a,b):
                    pairs.append((a,b))
                    fixed.update((a.key,b.key))
                for row in (a,b):
                    owners.setdefault(row.key,{}).setdefault(row,[]).append(i)
        if pairs:
            with h.scope():
                added = _sync_splits(h,pairs,refine)
            h.charge(512*added)
        pending = set()
        # If two rounds of bisection did not resolve the obstruction,
        # the grid may be forcing a narrow fan against a steep trim.
        # Redistribute once, keeping the endpoints of every original
        # interval, including cuts shared by several partial rows.
        for key,marks in refine.items():
            group = owners[key]
            h.stress_amount(1+len(group))
            redistribute = (depth>=3 and key not in fixed and not any(row.tips for row in group)
                            and any(row.spans and row.column.curve<0 for row in group))
            if redistribute:
                h.charge(96)
                fixed.add(key)
            for row,indices in group.items():
                if redistribute:
                    if row.spans:
                        refit(row)
                        pending.update(indices)
                elif row.split(grid,embedding,marks):
                    pending.update(indices)
        check(pending, "could not identify shared transverse subdivisions")
        h.stress_amount(1+len(pending)*len(pending).bit_length())
        active = sorted(pending)
    for (face,row,_),part in zip(strips,parts):
        for i,origin in row.tips:
            h.stress_amount(4)
            h.charge(1024)
            cap = (origin,row.samples[0],row.samples[1]) if not i else (origin,row.samples[-2],row.samples[-1])
            ok,t = _triangle(face,*cap)
            check(ok, "a short trim edge is unresolved in the presentation mesh")
            out.append(t)
        out.extend(part)
