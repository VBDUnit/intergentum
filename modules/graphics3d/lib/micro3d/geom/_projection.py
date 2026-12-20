# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Projection of two implicit forms, and real signs on exceptional fibers.

Use t=y+k*z in a local sweep frame. A polynomial in t is represented
by its integer coefficient polynomials in x, in ascending degree.
"""
from fractions import Fraction as Q

from ._exact import Arithmetic, ONE, require, trim, width
from .implicit import ZERO, substitute

UNIT = (ONE,)


class Ring(Arithmetic):
    __slots__ = ()

    def plus(self, a, b):
        if len(a) < len(b):
            a, b = b, a
        return trim([self.add(a[i], v) for i, v in enumerate(b)] + list(a[len(b):]))

    def times(self, a, b):
        if not a or not b:
            return ()
        out = [()]*(len(a)+len(b)-1)
        for i, p in enumerate(a):
            for j, q in enumerate(b):
                out[i+j] = self.add(out[i+j], self.mul(p, q))
        return trim(out)

    def factor(self, a, n):
        return tuple(self.scale(p, n) for p in a) if n else ()

    def evaluate_x(self, p, x, degree=None):
        """Clear ONE denominator across t coefficients, or a family of polynomials."""
        if not p:
            return ()
        if degree is None:
            degree = max(map(len, p))-1
        self.batch(len(p), max(map(width, p))+(degree+1)*x.denominator.bit_length())
        return trim([self.at(a, x)*x.denominator**(degree+1-len(a)) if a else 0 for a in p])

    def restrict(self, form, frame, k):
        a, b = frame
        self.batch(128, width(form)+4*(abs(a)+abs(b)+abs(k)+1).bit_length())
        c = substitute(form, ZERO, ((1, 0, 0), (a, 1, 0), (b-a*k, -k, 1)))
        # A z² + B(x,t) z + C(x,t)
        return (c[2], trim([trim((c[8], c[4])), trim((c[5],))]),
                trim([trim((c[9], c[6], c[0])), trim((c[7], c[3])), trim((c[1],))]))

    def lift_weight(self, pieces, u, v):
        """U²*H(x,t,-V/U), valid also for linear H. Keeps the sign."""
        a, b, c = pieces
        out = self.plus(self.times(c, u), self.times(b, self.factor(v, -1)))
        return self.plus(self.times(out, u), self.factor(self.times(v, v), a) if a else ())

    def eliminate(self, left, right, frame, k):
        """Return None only for a bad direction. R=0 needs a common-factor test."""
        a, b, c = self.restrict(left, frame, k)
        d, e, f = self.restrict(right, frame, k)
        if ((any(left[:6]) and not a) or (any(right[:6]) and not d)
                or not (a or b) or not (d or e)):
            return None
        if not a:
            # b is a nonzero constant, so the lift is unique.
            u, v = b, c
            r = self.lift_weight((d, e, f), u, v)
            other = None
        else:
            require(d, "form order must be by increasing degree")
            u = self.plus(self.factor(e, a), self.factor(b, -d))
            v = self.plus(self.factor(f, a), self.factor(c, -d))
            r = self.lift_weight((a, b, c), u, v)
            other = (((2*a,),), b)
        if r:
            flat = tuple(n for p in r for n in p)
            self.batch(len(flat), width(flat))
            from_content = self.primitive(flat)
            factor = r[-1][-1]//from_content[-1]
            if factor > 1:
                r = tuple(tuple(n//factor for n in p) for p in r)
        return r, u, v, other


def projection_data(h, graph, k):
    """Retain just the elimination polynomials, never a slab's scratch ring."""
    with h.scope():
        data = Ring(h).eliminate(*graph.carriers, graph.frame, k)
        require(data and data[0], "invalid transverse chart")
        r, u, v, other = data
        size = 2048+sum(128+len(p)*(48+width(p)//7)
                        for row in (r, u, v, *(other or ())) for p in row)
    h.charge(size)
    return data


class Projection:
    """Fixed eliminant and lifts. Rational fibers need no symbolic minors."""
    __slots__ = ("ar", "frame", "k", "r", "u", "v", "other")

    def __init__(self, ar, frame, k, data):
        self.ar, self.frame, self.k = ar, frame, k
        self.r, self.u, self.v, self.other = data

    def lift(self, x, t):
        """Return z=-v/u as a rational function at the isolated root t."""
        u = self.ar.evaluate_x(self.u, x, 2)
        v = self.ar.evaluate_x(self.v, x, 2)
        alternate = not t.sign(u)
        if alternate:
            # Separation means the quadratic fiber has a single double root.
            require(not t.sign(v) and self.other, "unresolved exceptional fiber")
            u, v = (self.ar.evaluate_x(p, x, 2) for p in self.other)
        require(t.sign(u), "zero lift denominator")
        return u, v, alternate

    def label(self, event, t, u, v):
        """Match a branch at a rational witness to its event, across projections."""
        ar = self.ar
        pos = 0
        sign = t.sign(u)
        for q in event.cuts:
            ar.batch(16, 8+q.numerator.bit_length()+q.denominator.bit_length())
            test = ar.add(ar.mul((-q.numerator, q.denominator), u),
                          ar.scale(v, (self.k-event.k)*q.denominator))
            side = t.sign(test)
            require(side, "endpoint on separator")
            pos += side*sign > 0
        require(pos < len(event.kept) and event.kept[pos], "lost endpoint on retained interval")
        return pos


class View(Projection):
    """One admissible projection. Rank counts distinct complex t values."""
    __slots__ = ("lead", "degree", "sums", "recurrence", "minors", "rank", "norms",
                 "_moments", "_weights")

    def __init__(self, ar, frame, k, data):
        super().__init__(ar, frame, k, data)
        self._moments = {}
        self._weights = {}
        self.norms = {}
        n = self.degree = len(self.r)-1
        require(1 <= n <= 4 and len(self.r[-1]) == 1, "projection is not finite")
        L = self.lead = self.r[-1][0]
        ar.batch(64, 8*max(map(width, self.r)))
        # Newton sums of L*t. Scaling makes the recurrence monic over the integers.
        self.recurrence = tuple(ar.scale(self.r[n-i], L**(i-1)) for i in range(1, n+1))
        self.sums = [(n,)]
        self._extend(2*n)
        self.minors = tuple(ar.primitive(self._minor(self.sums, i)) for i in range(1, n+1))
        self.rank = max(i+1 for i, p in enumerate(self.minors) if p)
        ar.h.charge(6144+sum(96+len(p)*(48+width(p)//7)
                             for p in (*self.minors, *self.r, *self.sums, *self.u, *self.v)))

    def _extend(self, length):
        ar = self.ar
        while len(self.sums) < length:
            i = len(self.sums)
            p = ()
            for j, c in enumerate(self.recurrence[:i], 1):
                p = ar.add(p, ar.scale(c, i) if j == i else ar.mul(c, self.sums[i-j]))
            self.sums.append(ar.scale(p, -1))

    def _minor(self, values, n):
        return self.ar.determinant([[values[i+j] for i in range(n)] for j in range(n)])

    def rank_at(self, root):
        for i in range(self.rank, 0, -1):
            if root.sign(self.minors[i-1]):
                return i
        require(False, "zero rank of nonconstant eliminant")

    def _weighted(self, weight, rank, *, extra=0):
        if weight == UNIT:
            return self.sums
        ar, L = self.ar, self.lead
        degree = 2*(len(weight)//2)
        ar.batch(16, L.bit_length()*(degree+1))
        self._extend(len(weight)+2*rank-2+extra)
        parts = [ar.scale(p, L**(degree-j)) for j, p in enumerate(weight)]
        out = []
        for i in range(2*rank-1+extra):
            acc = ()
            for j, p in enumerate(parts):
                acc = ar.add(acc, ar.mul(p, self.sums[i+j]))
            out.append(acc)
        return out

    def _norm(self, weight):
        """Polynomial proportional by a positive constant to prod W(x, t_i).

        In the power basis form the symmetric Bezout matrix of R and W.
        At the roots of R it becomes diag(R'(t_i) W(t_i)) by Vandermonde
        congruence. Cancelling the Vandermonde square leaves only a fixed
        sign and L**n. R has constant nonzero leading coefficient L.
        """
        ar, n = self.ar, self.degree
        require(len(weight) <= n+1, "weight degree exceeds the elimination degree")
        ar.batch(8*n*n, max(map(width, weight), default=0)+1)
        if weight in self.norms:
            return self.norms[weight]
        w = weight+((),)*(n+1-len(weight))
        matrix = [[() for _ in range(n)] for _ in range(n)]
        for i in range(1, n+1):
            for j in range(i):
                term = ar.add(ar.mul(self.r[i], w[j]), ar.scale(ar.mul(self.r[j], w[i]), -1))
                for k in range(i-j):
                    row, col = i-1-k, j+k
                    matrix[row][col] = ar.add(matrix[row][col], term)
        d = ar.primitive(ar.determinant(matrix))
        if (n*(n-1)//2+n*(self.lead < 0)) % 2:
            d = ar.scale(d, -1)
        ar.h.charge(768+sum(128+len(p)*(48+width(p)//7) for p in (*weight, d)))
        self.norms[weight] = d
        return d

    def drop(self, weight, *, critical=False):
        """Events at which any non-identically-zero weight can vanish."""
        if not weight:
            return ONE
        if critical and self.rank == self.degree and len(weight) <= self.degree+1:
            # The discriminant is already in the critical set. When the
            # norm vanishes identically use the lower-rank minors below.
            d = self._norm(weight)
            if d:
                return d
        m = self._weighted(weight, self.rank)
        for n in range(self.rank, 0, -1):
            d = self._minor(m, n)
            if d:
                return self.ar.primitive(d)
        return ONE

    def weights(self, clips):
        for h in clips:
            ar = self.ar
            ar.h.stress()
            if h not in self._weights:
                parts = ar.restrict(h, self.frame, self.k)
                main = ar.lift_weight(parts, self.u, self.v)
                alt = ar.lift_weight(parts, *self.other) if self.other else ()
                ar.h.charge(768+sum(128+len(p)*(48+width(p)//7) for p in (*main, *alt)))
                self._weights[h] = main, alt
            yield self._weights[h]

    def level_weight(self, coordinate, levels, alternate):
        """Numerator of P(L(x,t,z)/D) at z=-V/U, with D positive.

        Only the zero set is needed. The lift and the choice of denominator
        are independently verified on the branch or exceptional fiber.
        """
        ar = self.ar
        linear, d = coordinate
        _, b, c = ar.restrict(linear, self.frame, self.k)
        u, v = self.other if alternate else (self.u, self.v)
        numer = ar.plus(ar.times(c, u), ar.times(b, ar.factor(v, -1)))
        denom = ar.factor(u, d)
        # Powers in both variables accumulate even when all other work
        # on this pair has small degree. Reserve the entire live block.
        count = len(levels)
        bits = max(map(width, (*numer, *denom)), default=0)+8
        ar.batch(count*count, width(levels)+count*bits, slots=12*count*count)
        acc, power = ar.factor(UNIT, levels[-1]), UNIT
        for coef in reversed(levels[:-1]):
            ar.h.stress()
            power = ar.times(power, denom)
            acc = ar.plus(ar.times(acc, numer), ar.factor(power, coef))
        return acc

    def at_cut(self, q):
        """Polynomial R(x,q), denominator cleared positively."""
        ar = self.ar
        ar.batch(24, 5*(q.denominator.bit_length()+q.numerator.bit_length()))
        p = ()
        for j, c in enumerate(self.r):
            p = ar.add(p, ar.scale(c, q.numerator**j*q.denominator**(self.degree-j)))
        return ar.primitive(p)

    def query(self, root, rank, weight, q=None):
        last = None
        if rank == self.degree and rank >= 3 and len(weight) <= rank+1:
            def last(original=weight):
                # det H(W) = det H(1) prod W(t_i). Multiplication by
                # (q-t) therefore costs one further evaluation of R.
                s = root.sign(self.minors[-1])
                if original != UNIT:
                    s *= root.sign(self._norm(original))
                if s and q is not None:
                    s *= root.sign(self.at_cut(q))*(1 if self.lead > 0 else -1)
                return s
        ar = self.ar
        ar.h.stress()
        if not weight:
            return 0
        if weight == UNIT:
            values = self.sums
        else:
            # One table per fixed weight of this view, never per root or cut.
            # The generic rank bounds the rank of every exceptional fiber.
            if weight not in self._moments:
                row = self._weighted(weight, self.rank, extra=1)
                ar.h.charge(768+sum(128+len(p)*(48+width(p)//7) for p in (*weight, *row)))
                self._moments[weight] = row
            values = self._moments[weight]
        if q is not None:
            # M_i = sum W(t) (L*t)^i up to a common positive factor.
            # Multiply by |L| den(q) (q-t) using the next moment.
            ar.batch(4, self.lead.bit_length()+q.numerator.bit_length()+q.denominator.bit_length())
            a = abs(self.lead)*q.numerator
            b = -q.denominator if self.lead > 0 else q.denominator
            values = [ar.add(ar.scale(values[i], a), ar.scale(values[i+1], b))
                      for i in range(2*rank-1)]
        return ar.signature(values, rank, root, last)

    def separators(self, root, rank):
        """Rational barriers between the distinct real roots in this event fiber."""
        n = self.query(root, rank, UNIT)
        require(0 <= n <= rank, "invalid real root count")
        if n < 2:
            return n, ()

        def position(q):
            if not root.sign(self.at_cut(q)):
                return None
            sig = self.query(root, rank, UNIT, q)
            require(abs(sig) <= n and (sig+n)%2 == 0, "invalid real root ordering")
            return (n+sig)//2

        bound = Q(1)
        while position(-bound) != 0 or position(bound) != n:
            self.ar.batch(4, bound.numerator.bit_length()+1)
            bound *= 2
        stack = [(-bound, 0, bound, n)]
        cuts = []
        while stack:
            a, j, b, k = stack.pop()
            if k-j <= 1:
                continue
            trial = b
            while True:
                self.ar.batch(6, 2*max(v.numerator.bit_length()+v.denominator.bit_length()
                                      for v in (a, trial)))
                q = (a+trial)/2
                i = position(q)
                if i is not None:
                    break
                trial = q
            require(j <= i <= k, "inconsistent event order")
            if j < i < k:
                cuts.append(q)
            stack.extend(((a, j, q, i), (q, i, b, k)))
        require(len(cuts) == n-1, "incomplete separation")
        return n, tuple(sorted(cuts))

    def signs(self, weight, root, rank, cuts):
        total = self.query(root, rank, weight)
        n = len(cuts)+1
        # Each distinct real root contributes -1, 0 or +1. Only a
        # saturated sum proves a uniform nonzero sign on the whole fiber.
        if abs(total) == n or not weight:
            return [total//n]*n
        prefix = [0]
        for q in cuts:
            v = total+self.query(root, rank, weight, q)
            require(v%2 == 0, "nonintegral sign count")
            prefix.append(v//2)
        prefix.append(total)
        signs = [j-i for i, j in zip(prefix, prefix[1:])]
        require(all(abs(s) <= 1 for s in signs), "unseparated signs")
        return signs

    def event_signs(self, forms, root, rank, n, cuts):
        """Columns of exact signs on one exceptional fiber, including zero."""
        if n and forms:
            regular = self.signs(self.u, root, rank, cuts)
            for main, alt in self.weights(forms):
                first = self.signs(main, root, rank, cuts)
                other = self.signs(alt, root, rank, cuts) if 0 in regular else ()
                yield tuple(first[j] if normal else other[j] for j, normal in enumerate(regular))
