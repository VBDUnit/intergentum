# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Rebuild closed solid predicates from their original postfix programs.

A proper subtree may describe an open sheet, all space or no material.
Classify it on open cells only. A reduced lookup is never a replacement
for the original predicate at a point, nor a body to commit to history.
"""
from dataclasses import dataclass

from ..core.errors import MalformedError
from ..geom._exact import require, width
from ..geom._projection import Ring
from .quadric_regions import _prepare, partition
from .region_signs import Working, project
from .trim_domain import evaluate_signs


@dataclass(frozen=True, slots=True)
class _Range:
    start: int
    end: int
    first: int
    stop: int


def validate_program(h, ops, n, *, plan=False):
    """Check all references before the first sweep. Each side consumes one row."""
    def expect(ok, detail):
        if not ok:
            raise MalformedError("implicit solid: "+detail)

    expect(type(ops) is tuple and n > 0, "missing boundary equations or material program")
    h.stress_amount(1+len(ops))
    used = depth = 0
    if plan:
        h.charge(1024+640*len(ops))
        stack, cuts = [], []
    for pc, item in enumerate(ops):
        expect(type(item) is tuple and len(item) == 2 and type(item[0]) is str
               and type(item[1]) is int, "invalid material instruction")
        op, k = item
        if op == "side":
            expect(k in (-1, 1), "side must be +1 or -1")
            if plan:
                stack.append((pc, used))
            used += 1
            depth += 1
        else:
            expect((op in ("all", "any", "parity") or (op == "difference" and k == 2))
                   and 0 < k <= depth, "unknown or incomplete material operation")
            if plan:
                # The first argument already starts the result. Record binary
                # joins in postorder. Leave flat n-ary groups intact.
                if k > 1:
                    del stack[1-k:]
                if k == 2 and pc+1 < len(ops):
                    start, first = stack[-1]
                    cuts.append(_Range(start, pc+1, first, used))
            depth += 1-k
    expect(used == n and depth == 1, "boundary equation and side counts do not match")
    if plan:
        return cuts


@dataclass(frozen=True, slots=True)
class _Fold(Working):
    program: tuple
    blocks: tuple

    def locate(self, signs, h):
        """Substitute one nonzero sign per subtree, in exact operand order."""
        h.stress_amount(1+len(signs)+len(self.blocks))
        with h.scope():
            h.charge(512+64*len(signs))
            row = []
            at = 0
            for index, table in self.blocks:
                row.extend(signs[at:index])
                at = index+len(table.forms)
                row.append(table.locate(signs[index:at], h))
            row.extend(signs[at:])
            return evaluate_signs(self.program, row, h)


def _fold(h, domain, span, parts):
    """Replace disjoint contiguous instruction and occurrence ranges together."""
    pc, pos = span.start, span.first
    program, positions, blocks = [], [], []

    def copy(end, stop):
        h.stress_amount(1+end-pc+stop-pos)
        h.charge(384+64*(end-pc+stop-pos))
        program.extend(domain.program[pc:end])
        positions.extend(range(pos, stop))

    for sub, table in parts:
        require(pc <= sub.start < sub.end <= span.end and pos <= sub.first < sub.stop <= span.stop,
                "overlapping material subprograms")
        copy(sub.start, sub.first)
        h.stress_amount(1+len(table.positions))
        h.charge(384+64*len(table.positions))
        blocks.append((len(positions), table))
        positions.extend(table.positions)
        program.append(("side", 1))
        pc, pos = sub.end, sub.stop
    copy(span.end, span.stop)
    forms = tuple(domain.forms[i] for i in positions)
    return _Fold(domain, tuple(positions), forms, tuple(program), tuple(blocks))


def _working(h, domain):
    cuts = validate_program(h, domain.program, len(domain.forms), plan=True)
    parts, growth = [], []
    for span in cuts:
        # A chain of unproductive cuts must not resweep every growing
        # prefix. Retry after the number of uncondensed occurrences doubles.
        # Progress in one branch imposes no delay on a disjoint sibling.
        width = span.stop-span.first
        covered = threshold = 0
        while growth and growth[-1][0] >= span.start:
            h.stress()
            _, saved, wait = growth.pop()
            covered += saved
            threshold = max(threshold, wait)
        pending = width-covered
        if pending < threshold:
            growth.append((span.start, covered, threshold))
            continue
        # Only live, maximal subtrees are needed. Siblings outside this
        # span must survive until their own parent is visited.
        at = len(parts)
        while at and parts[at-1][0].start >= span.start:
            h.stress()
            at -= 1
        with h.scope():
            h.charge(256+32*(len(parts)-at))
            term = _fold(h, domain, span, parts[at:])
            table = partition(h, domain, term, term.positions)
            del term
        if table is None:
            growth.append((span.start, covered, 2*pending))
        else:
            growth.append((span.start, width, 0))
            h.charge(table.size)
            h.stress_amount(1+len(parts)-at)
            released = sum(parts[i][1].size for i in range(at, len(parts)))
            parts[at:] = [(span, table)]
            h.release(released)
    if not parts:
        return domain
    whole = _Range(0, len(domain.program), 0, len(domain.forms))
    return _fold(h, domain, whole, parts)


def _implies(ar, form, sense, plane, half):
    """Prove strict containment of a signed quadric in an open half-space.

    Complete squares by fraction-free symmetric elimination. Write the
    feasible set as x'Ax - 2b'x <= c and the plane as u'x + v > 0.
    After eliminating a coordinate, m is the projected centre and
    c*s the squared support radius in the plane direction. A null
    direction may affect neither expression. No decision at equality.
    """
    row = plane.in_frame(form.origin, form.scale, h=ar.h)
    f = ar.integers(form.coefficients)
    g = ar.integers(row.coefficients[6:])
    ar.batch(48, max(width(f),width(g))+4)
    a, d, e, r, t, w, *linear, k = tuple(-sense*z for z in f)
    matrix = ((2*a,r,t), (r,2*d,w), (t,w,2*e))
    b, c = tuple(-z for z in linear), -2*k
    *u, m = tuple(half*z for z in g)
    s = 0
    while b:
        n = len(b)
        ar.batch(6*n*n+32, 2*width(sum(matrix,())+b+tuple(u)+(c,m,s))+4)
        pivot, *tail = matrix[0]
        if pivot < 0:
            return False
        if not pivot:
            if any(tail) or b[0] or u[0]:
                return False
            matrix = tuple(row[1:] for row in matrix[1:])
            b, u = b[1:], u[1:]
            continue
        c, m, s = pivot*c+b[0]**2, pivot*m+b[0]*u[0], pivot*s+u[0]**2
        matrix = tuple(tuple(pivot*x-y*z for x,z in zip(row[1:],tail))
                       for row,y in zip(matrix[1:],tail))
        b = tuple(pivot*x-b[0]*y for x,y in zip(b[1:],tail))
        u = tuple(pivot*x-u[0]*y for x,y in zip(u[1:],tail))
    ar.batch(4, 2*width((c,m,s))+2)
    return c > 0 and m > 0 and m*m > c*s


def _direct(h, domain):
    """Remove only proved redundant literals inside the same conjunction.

    Work is linear in program size, including a bounded number of
    three-dimensional tests per literal. No intermediate arrangement.
    """
    count = len(domain.forms)
    ops = domain.program
    validate_program(h, ops, count)
    if count < 3:
        return domain
    with h.scope():
        h.stress_amount(1+len(ops)+count)
        h.charge(2048+640*len(ops))
        # Iterative descent of a postfix tree. Any non-conjunction
        # separates its children, including both sides of difference.
        stack = [None]
        groups = {}
        index = count
        for pc in reversed(range(len(ops))):
            op,k = ops[pc]
            group = stack.pop()
            if op == "side":
                index -= 1
                if group is not None:
                    planes, curved = groups.setdefault(group, ([],[]))
                    target = curved if any(domain.forms[index].coefficients[:6]) else planes
                    target.append((index,k))
            elif op == "all":
                stack.extend([pc if group is None else group]*k)
            else:
                stack.extend([None]*k)
        removed = set()
        for planes, curved in groups.values():
            if not curved or not planes:
                continue
            remaining = 2*(len(planes)+len(curved))
            for i,half in planes:
                if not remaining:
                    break
                for j,sense in curved:
                    if not remaining:
                        break
                    remaining -= 1
                    with h.scope():
                        if _implies(Ring(h),domain.forms[j],sense,domain.forms[i],half):
                            removed.add(i)
                            break
        if not removed or count-len(removed) < 2:
            return domain
        # Reduce arities bottom-up. Every changed conjunction still
        # contains at least one retained witness. Each other node stays.
        stack, result = [], []
        pos = 0
        for op,k in ops:
            if op == "side":
                keep = pos not in removed
                pos += 1
            else:
                k0 = k
                k = sum(stack[-k0:])
                del stack[-k0:]
                require(k == k0 or op == "all", "dropped side outside conjunction")
                keep = k > 0
            stack.append(keep)
            if keep:
                result.append((op,k))
        require(stack == [True], "lost the material root")
        positions = tuple(i for i in range(count) if i not in removed)
    h.charge(1024+64*count+128*len(result))
    return _Fold(domain,positions,tuple(domain.forms[i] for i in positions),tuple(result),())


def _owners(h, sweep, domain, mapping):
    """A dropped occurrence can reappear, possibly reversed, on another branch."""
    if not isinstance(domain, Working):
        return mapping
    n = len(sweep.equations)
    h.stress_amount(1+n+len(mapping))
    h.charge(1024+384*n+128*len(mapping))
    index = {row:i for i,row in enumerate(sweep.equations)}
    full = list(mapping)
    for pos, entry in enumerate(mapping):
        if entry is None:
            with h.scope():
                ar = Ring(h)
                f = domain.domain.forms[pos].in_frame(sweep.origin, sweep.scale, h=h)
                row = ar.integers(f.coefficients)
                if row in index:
                    full[pos] = (index[row], 1)
                else:
                    opposite = ar.scale(row, -1)
                    if opposite in index:
                        full[pos] = (index[opposite], -1)
    return tuple(full)


def rebuild(h, domain, previous=None, *, factor=False):
    """Prepare one durable arrangement. Factoring is an internal policy,
    never a field of an untrusted file or a persisted option on a feature.
    """
    if not factor:
        return _prepare(h, (domain if previous is None else previous.domain, domain))
    with h.scope():
        if factor == "direct":
            right = _direct(h, domain)
            left = right if previous is None else _direct(h, previous.domain)
        else:
            right = _working(h, domain)
            left = right if previous is None else (project(h, previous) or previous.domain)
        start = h.live_bytes
        plan = _prepare(h, (left, right))
        size = h.live_bytes-start
        a = _owners(h, plan.sweep, left, plan.columns[0])
        b = a if left is right else _owners(h, plan.sweep, right, plan.columns[1])
        plan.columns = a, b
    return plan._reserve(h, size)
