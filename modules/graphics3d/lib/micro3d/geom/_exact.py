# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Exact predicates for the isolated implicit intersection solver.

Univariate integer polynomials in ascending degree. Empty tuple means zero.
Keep signs through content removal. One arithmetic context per enclosing
operation, no module state. All unbounded work is interruptible.
"""
from fractions import Fraction
from functools import cmp_to_key
from itertools import combinations
from math import gcd, lcm

from ..core.errors import CoreGapError
from ._modular import recover
from ._filtered import pivots

ONE = (1,)


def require(condition, reason):
    if not condition:
        raise CoreGapError("incomplete implicit section: " + reason, code="SECTION_INCOMPLETE",
                           hint="Check input precision, supports and the indicated projection.")


def trim(seq):
    n = len(seq)
    while n and not seq[n - 1]:
        n -= 1
    return tuple(seq[:n])


def width(p):
    return max((n.bit_length() for n in p), default=0)


def variations(values):
    changes = last = 0
    for value in values:
        if value:
            changes += last * value < 0
            last = value
    return changes


class Arithmetic:
    """Prepay bounded coefficient blocks. Caller owns the surrounding h.scope().

    Reserve reusable scratch at the high water mark, plus retained blocks
    (views, chains and isolators) separately. Width is charged even when
    the operand count is small. Never construct an integer of a predicted
    width just to test the budget.
    """
    __slots__ = ("h", "scratch")

    def __init__(self, h):
        self.h = h
        self.scratch = 0
        self.batch(64, 128)

    def batch(self, count, bits, *, slots=0):
        self._block(count, bits, slots, (bits // 256)**2)

    def horner_block(self, count, bits, lo, hi):
        """Only for integer bisection. Every multiplier lies in [lo, hi].

        Charge the full accumulator width for storage. For work keep at
        least half of the two-wide-operand term, even for mid == 0.
        """
        q = bits // 256
        k = min(q, (max(lo.bit_length(), hi.bit_length()) + 255) // 256)
        self._block(count, bits, 24, max(q*k, (q*q + 1)//2))

    def _block(self, count, bits, slots, product):
        self.h.stress()
        self.h.stress_amount((count * (1 + product) + 15) // 16)
        need = 8192 + (slots or 32 + 3*count)*(48 + (bits + 6)//7)
        if need > self.scratch:
            self.h.charge(need - self.scratch)
            self.scratch = need

    def primitive(self, p):
        if not p:
            return ()
        self.batch(len(p), width(p))
        g = gcd(*p)
        # Give tuple() a known length here, in scale() and in derivative().
        # Resizing short tuples from generators fills interpreter free lists
        # during long chains of exact arithmetic.
        return tuple([v//g for v in p]) if g > 1 else tuple(p)

    def integers(self, values):
        """Clear denominators by a positive common factor, preserving zeros."""
        bits = max(v.numerator.bit_length() for v in values)
        size = sum(v.denominator.bit_length() for v in values)
        self.batch(len(values)*2, bits+size)
        d = lcm(*(v.denominator for v in values))
        return self.primitive(tuple(v.numerator*(d//v.denominator) for v in values))

    def add(self, a, b):
        if len(a) < len(b):
            a, b = b, a
        if not b:
            return a
        self.batch(len(a), max(width(a), width(b))+1)
        return trim([a[i]+v for i, v in enumerate(b)] + list(a[len(b):]))

    def scale(self, a, k):
        if not k or not a:
            return ()
        if k == 1:
            return a
        self.batch(len(a), width(a)+k.bit_length())
        return tuple([c*k for c in a])

    def mul(self, a, b):
        if not a or not b:
            return ()
        if len(a) == 1:
            return self.scale(b, a[0])
        if len(b) == 1:
            return self.scale(a, b[0])
        size = len(a)+len(b)
        self.batch(len(a)*len(b), width(a)+width(b)+size.bit_length(), slots=4*size)
        out = [0]*(size-1)
        for i, c in enumerate(a):
            if c:
                for j, d in enumerate(b):
                    out[i+j] += c*d
        return tuple(out)

    def derivative(self, p):
        self.batch(len(p), width(p)+len(p).bit_length())
        return tuple([i*p[i] for i in range(1, len(p))])

    def remainder(self, a, b):
        """Positive pseudo-division. Sign matters for a Sturm chain."""
        require(b, "zero divisor in remainder")
        while len(a) >= len(b):
            self.batch(4*len(a), width(a)+width(b)+1)
            g = gcd(a[-1], b[-1])
            k = abs(b[-1])//g
            t = a[-1]//g if b[-1] > 0 else -(a[-1]//g)
            offset = len(a)-len(b)
            r = [k*c for c in a]
            for j, c in enumerate(b):
                r[offset+j] -= t*c
            a = self.primitive(trim(r))
        return a

    def common(self, a, b):
        """Primitive gcd up to a unit. Sign-sensitive remainders stay separate."""
        if min(len(a), len(b)) > 1:
            self.h.stress_amount(1+(len(a)+len(b))//16)
            bits = max(width(a), width(b))
            # Height times degree predicts expensive pseudo-remainders.
            # The crossover affects only which proof we try first.
            if (max(len(a), len(b))-1)*bits >= 768:
                a, b = self.primitive(a), self.primitive(b)
                certified = recover(self, a, b, bits, self._quotient)
                if certified is not None:
                    return certified
        while b:
            a, b = b, self.remainder(a, b)
        return self.primitive(a)

    def divide(self, a, b):
        require(b and len(a) >= len(b), "invalid exact division")
        out = self._quotient(a, b)
        require(out is not None, "inexact polynomial quotient")
        return out

    def _quotient(self, a, b):
        self.batch(len(a), width(a)+width(b))
        out = [0]*(len(a)-len(b)+1)
        while len(a) >= len(b):
            self.batch(len(a)*2, width(a)+width(b)+1)
            j = len(a)-len(b)
            out[j], rem = divmod(a[-1], b[-1])
            if rem:
                return None
            r = list(a)
            for i, c in enumerate(b):
                r[j+i] -= out[j]*c
            a = trim(r)
        return None if a else tuple(out)

    def squarefree(self, p):
        require(p, "identically zero isolating polynomial")
        p = self.primitive(p)
        if len(p) <= 2:
            return p
        d = self.common(p, self.derivative(p))
        return p if len(d) == 1 else self.divide(p, d)

    def union(self, a, b, *, factors=None):
        """Keep coprime increments available for isolating smaller equations."""
        if len(b) <= 1:
            return a
        b = self.squarefree(b)
        if factors is not None and len(factors) > 1:
            # a = product of the pairwise coprime increments. Compute
            # b/gcd(a,b) without feeding the growing product into a PRS.
            self.h.stress_amount(1+len(factors))
            for f in factors:
                d = self.common(f, b)
                if len(d) > 1:
                    b = self.divide(b, d)
                    if len(b) == 1:
                        return a
        elif len(a) > 1:
            b = self.divide(b, self.common(a, b))
        if factors is not None and len(b) > 1:
            self.h.charge(192+len(b)*(48+width(b)//7))
            factors.append(b)
        return b if len(a) <= 1 else self.mul(a, b)

    def union_roots(self, factors):
        """Merge disjoint root sets. Never build a Sturm chain for their product.

        Each consecutive pair is separated by rational endpoints before the
        result is published. Later refinements only shrink the intervals.
        """
        n = sum(len(f)-1 for f in factors)
        self.h.stress_amount(1+n*(1+n.bit_length()))
        self.h.charge(512+192*n)
        roots = [r for f in factors for r in self.roots(f, reduced=True)]

        def compare(p, q):
            if p is q:
                return 0
            while True:
                self.batch(8, 2*max(v.numerator.bit_length()+v.denominator.bit_length()
                                    for v in (p.a,p.b,q.a,q.b)))
                if p.b <= q.a:
                    return -1
                if q.b <= p.a:
                    return 1
                # All factors are squarefree and pairwise coprime.
                p.refine()
                q.refine()

        roots.sort(key=cmp_to_key(compare))
        for a,b in zip(roots,roots[1:]):
            require(compare(a,b)<0, "overlapping event generators")
        return roots

    def at(self, p, x):
        """Evaluate at x=u/v, scaled by the positive v**degree."""
        a, b = x.numerator, x.denominator
        self.batch(2*len(p), width(p)+len(p)*(max(a.bit_length(), b.bit_length())+1), slots=20)
        v, d = 0, 1
        for c in reversed(p):
            v = v*a+c*d
            d *= b
        return v

    def separates(self, p, a, b):
        """An interval sign certificate on [a,b]. Zero means refine."""
        if not p:
            return 0
        bits = max(v.bit_length() for u in (a, b) for v in (u.numerator, u.denominator))
        self.batch(6*len(p), width(p)+len(p)*(2*bits+1), slots=24)
        denom = lcm(a.denominator, b.denominator)
        l = a.numerator*(denom//a.denominator)
        r = b.numerator*(denom//b.denominator)
        lo = hi = 0
        d = 1
        for c in reversed(p):
            vals = (lo*l, lo*r, hi*l, hi*r)
            lo, hi = min(vals)+c*d, max(vals)+c*d
            d *= denom
        return 1 if lo > 0 else -1 if hi < 0 else 0

    def split(self, p, a, b):
        while True:
            self.batch(6, max(u.denominator.bit_length()+u.numerator.bit_length()
                              for u in (a, b))*2)
            t = (a+b)/2
            if self.at(p, t):
                return t
            b = t

    def roots(self, p, *, reduced=False):
        """Disjoint rational open isolators, in order, endpoints off the roots."""
        if not reduced:
            p = self.squarefree(p)
        if len(p) < 2:
            return []
        self.h.charge(256 + len(p)*640)
        with self.h.scope():
            # Separate scratch for the transient isolation proof.
            ar = Arithmetic(self.h)
            # A Fujiwara bound rounded up to a power of two.
            bits = max([0]+[(abs(c).bit_length()-abs(p[-1]).bit_length()+i)//i
                            for i, c in enumerate(reversed(p[:-1]), 1) if c])
            ar.batch(len(p), bits+2)
            b = Fraction(1 << (bits+1))
            # In wide eliminants exact shifts can stay small when the
            # final Sturm remainder would grow to tens of thousands of bits.
            if len(p) > 4 and len(p)*width(p) >= 4096:
                result = ar._descartes(p, b)
            else:
                result = ar._sturm(p, b)
        self.h.charge(sum(192+sum(v.denominator.bit_length()//7+v.numerator.bit_length()//7
                                  for v in pair) for pair in result))
        return [Root(self, p, a, b) for a, b in result]

    def _chart(self, p, a, b):
        """Coefficients of (1+t)^n P((a+bt)/(1+t)), up to positive scale."""
        n = len(p)
        k = max(x.denominator.bit_length()+x.numerator.bit_length() for x in (a, b))
        self.batch(6*n*n, width(p)+n*(2*k+3), slots=16*n)
        d = lcm(a.denominator, b.denominator)
        l = a.numerator*(d//a.denominator)
        r = b.numerator*(d//b.denominator)
        row, den = [p[-1]], [1]
        for c in reversed(p[:-1]):
            row = [l*x+r*y for x,y in zip(row+[0],[0]+row)]
            den = [d*(x+y) for x,y in zip(den+[0],[0]+den)]
            row = [x+c*y for x,y in zip(row,den)]
        return row

    def _descartes(self, p, bound):
        """Subdivide the open interval until the variation count is 0 or 1.

        Descartes' bound differs from the number of positive roots by
        an even integer. For squarefree input subdivision terminates.
        Every node uses exact integer additions and dyadic shifts.
        """
        def right(row):
            # Taylor shift by one followed by scaling the variable by two.
            q = row.copy()
            for i in range(len(q)-1, 0, -1):
                for j in range(i-1, len(q)-1):
                    q[j] += q[j+1]
            return [x << j for j, x in enumerate(q)]

        stack, result = [], []

        def visit(a, b, row):
            self.h.stress_amount(1+len(row))
            changes = variations((c > 0)-(c < 0) for c in row)
            if changes:
                if changes == 1:
                    row = ()
                size = self.h.charge(384+len(row)*(48+width(row)//7)+
                                     sum((x.numerator.bit_length()+x.denominator.bit_length())//7
                                         for x in (a, b)))
                stack.append((a, b, row, size))

        # LIFO order: append children in reverse, including isolated ones.
        visit(-bound, bound, self._chart(p, -bound, bound))
        while stack:
            a, b, row, size = stack.pop()
            if not row:
                result.append((a, b))
                continue
            n = len(row)
            self.batch(6, 2*max(x.numerator.bit_length()+x.denominator.bit_length()
                                for x in (a, b)))
            self.batch(n*(n+4), width(row)+2*n, slots=12*n)
            self.h.release(size)
            hi = right(row)
            if hi[0]:
                t = (a+b)/2
                lo = right(row[::-1])[::-1]
            else:
                # A root on the split must be interior to exactly one child.
                t = self.split(p, a, b)
                lo, hi = self._chart(p, a, t), self._chart(p, t, b)
            visit(t, b, hi)
            visit(a, t, lo)
        return result

    def _sturm(self, p, b):
        chain = [p, self.derivative(p)]
        while len(chain[-1]) > 1:
            r = self.remainder(chain[-2], chain[-1])
            require(r, "non-squarefree Sturm input")
            self.h.charge(128+len(r)*(48+width(r)//7))
            chain.append(self.scale(r, -1))

        def count(x):
            return variations((v > 0)-(v < 0) for v in (self.at(row, x) for row in chain))

        stack = [(-b, b, count(-b), count(b))]
        result = []
        while stack:
            a, b, lo, hi = stack.pop()
            if lo-hi == 1:
                result.append((a, b))
            elif lo > hi:
                t = self.split(p, a, b)
                k = count(t)
                require(lo >= k >= hi, "inconsistent Sturm count")
                if k > hi:
                    stack.append((t, b, k, hi))
                if lo > k:
                    stack.append((a, t, lo, k))
        return result

    def determinant(self, matrix):
        # Matrices are at most 4 x 4 (two equations of degree <= 2).
        if len(matrix) == 1:
            return matrix[0][0]
        acc = ()
        for i, c in enumerate(matrix[0]):
            if c:
                minor = self.determinant([row[:i]+row[i+1:] for row in matrix[1:]])
                acc = self.add(acc, self.mul(c, minor if i%2 == 0 else self.scale(minor, -1)))
        return acc

    def signature(self, moments, r, root, last=None):
        """Inertia by symmetric pivots, including singular zero-diagonal blocks.

        A principal minor extended by one index divided by the last
        nonsingular minor is a diagonal entry of its Schur complement.
        When all are zero, any nonzero off-diagonal gives a 2x2 pivot
        with opposite eigenvalue signs. No division in the number field.
        """
        self.h.stress()
        self.batch(1+sum(len(p) for p in moments[:2*r-1]),
                   max(width(p) for p in moments[:2*r-1]))
        content = gcd(*(c for p in moments[:2*r-1] for c in p))
        if not content:
            return 0
        if content > 1:
            moments = [tuple(c//content for c in p) for p in moments[:2*r-1]]
        used, previous, total = (), 1, 0
        if r >= 3:
            lo, hi = root.narrow()
            done, previous, total = pivots(self, moments, r, lo, hi)
            used = tuple(range(done))
        while len(used) < r:
            remaining = tuple(i for i in range(r) if i not in used)
            for k in (1, 2):
                for block in combinations(remaining, k):
                    ids = used+block
                    if last is not None and len(ids) == r:
                        sign = last()
                    else:
                        p = self.determinant([[moments[i+j] for i in ids] for j in ids])
                        sign = root.sign(p)
                    if sign:
                        if k == 1:
                            total += sign*previous
                        else:
                            require(sign != previous, "invalid two-dimensional pivot")
                        used, previous = ids, sign
                        break
                else:
                    continue
                break
            else:
                break
        return total


def _grid_filter(root, bits, row, size, lo, hi, d):
    """Sign filter on the original integer grid with bounded Newton hints.

    Scale all coefficients by the same power of two. Arithmetic
    right shift rounds toward minus infinity. If |x| <= H, the error
    after a Horner step is at most H times the previous bound, plus
    one unit each for the coefficient and the rounded product. An
    ambiguous value always goes to the full polynomial. The derivative
    only suggests a test point; it never certifies a sign or a root.
    """
    ar, p = root.ar, root.p
    m = len(p)
    grid = max(d.bit_length(), lo.bit_length(), hi.bit_length())
    growth = 1+max(lo.bit_length(), hi.bit_length())-d.bit_length()
    keep = bits+24
    # All products of the reduced accumulator and a grid integer,
    # including the proposed correction. At most m terms in a value
    # and m squared in its derivative. No gain for a very wide grid.
    work = grid+keep+m*max(0, growth)+2*m.bit_length()+6
    if work >= 512 or work//256 >= size//256:
        return lo, hi
    ar.batch(3*m+8, max(work, width(p)+1))
    shift = width(p)-keep
    reduced = tuple((v >> shift if shift >= 0 else v << -shift) for v in reversed(p))
    bound = 1
    radius = (max(abs(lo), abs(hi))+d-1)//d
    for _ in range(m-1):
        bound = radius*bound+2
    t = (lo+hi)//2
    # Limit unsuccessful proposals. The ordinary exact bisection
    # resumes inside the proven bracket, even on a flat derivative.
    for _ in range(12):
        if hi-lo <= 1:
            break
        ar.batch(6*m+12, work, slots=24)
        val, slope = reduced[0], 0
        for c in reduced[1:]:
            slope = slope*t//d+val
            val = val*t//d+c
        sign = val
        if abs(val) <= bound:
            ar.horner_block(2*m+2, size, lo, hi)
            sign = 0
            for c in row:
                sign = sign*t+c
            if sign == 0:
                return t, t
        if (sign > 0) == root.positive:
            lo = t
        else:
            hi = t
        mid = (lo+hi)//2
        if slope:
            guess = t-val*d//slope
            if guess == t:
                guess += 1 if t == lo else -1
            if lo < guess < hi:
                mid = guess
        t = mid
    return lo, hi


def isolate_grid(root, bits):
    """Enclose one simple real root on a common integer grid.

    The isolator proves uniqueness. All signs are exact, even if an iterate
    itself is the root. Reuse the scaled polynomial across bisections.
    """
    ar, p = root.ar, root.p
    a,b = root.a, root.b
    w = max(x.numerator.bit_length()+x.denominator.bit_length() for x in (a,b))
    ar.batch(16, 3*w+bits)
    d = lcm(a.denominator,b.denominator) << bits
    lo = a.numerator*(d//a.denominator)
    hi = b.numerator*(d//b.denominator)
    size = width(p)+len(p)*(1+max(d.bit_length(),lo.bit_length(),hi.bit_length()))
    ar.batch(2*len(p),size)
    row = tuple(c*d**i for i,c in enumerate(reversed(p)))
    if bits >= 48 and len(p) > 3:
        lo, hi = _grid_filter(root, bits, row, size, lo, hi, d)
        if lo == hi:
            return lo,d,True
    while hi-lo>1:
        steps = min(16,(hi-lo-1).bit_length())
        ar.horner_block(steps*(2*len(row)+2), size, lo, hi)
        for _ in range(steps):
            mid = (lo+hi)//2
            val = 0
            for c in row:
                val = val*mid+c
            if not val:
                return mid,d,True
            if (val>0)==root.positive:
                lo = mid
            else:
                hi = mid
            if hi-lo==1:
                break
    return lo,d,False


class Root:
    """A distinct real root of a squarefree polynomial."""
    __slots__ = ("ar", "p", "a", "b", "positive", "_narrow")

    def __init__(self, ar, p, a, b):
        self.ar, self.p, self.a, self.b = ar, p, a, b
        self.positive = ar.at(p, a) > 0
        self._narrow = None

    def narrow(self):
        # Reuse a private enclosure for the signatures at this one root.
        # Avoid injecting filter precision into transverse slab samples.
        if self._narrow is None:
            r = Root(self.ar, self.p, self.a, self.b)
            for _ in range(40):
                r.refine()
            self.ar.h.charge(384+sum((x.numerator.bit_length()+x.denominator.bit_length())//7
                                     for x in (r.a, r.b)))
            self._narrow = r.a, r.b
        return self._narrow

    def refine(self):
        t = self.ar.split(self.p, self.a, self.b)
        if (self.ar.at(self.p, t) > 0) == self.positive:
            self.a = t
        else:
            self.b = t

    def sign(self, p):
        if not p:
            return 0
        if len(p) == 1:
            return 1 if p[0] > 0 else -1
        tested = False
        while True:
            s = self.ar.separates(p, self.a, self.b)
            if s:
                return s
            if not tested:
                d = self.ar.common(self.p, p)
                # Exactly one simple root in this interval, endpoints off it.
                if len(d) > 1 and (self.ar.at(d, self.a) > 0) != (self.ar.at(d, self.b) > 0):
                    return 0
                tested = True
            self.refine()
