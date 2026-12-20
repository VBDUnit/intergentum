# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Closed solid predicates -> shared, sign-invariant oriented boundary strips.

This is an internal path. It requires the complete material expression
of each operand. Guessing a conjunction from a list of B-rep faces loses
holes, nonconvex components and the selected nappe of a cone.
"""
from dataclasses import dataclass
from fractions import Fraction as Q

from ..core.errors import CoreGapError, MalformedError
from ..core.limits import _Block, _builder_h
from ..geom._exact import require, width
from ..geom._projection import Ring
from ..geom.implicit import _number, _width, from_surface
from ..geom.quadric_graph import _condition
from ..geom.section_sweep import Sweep
from .region_signs import Working, certificate, reduce_open, selected
from .trim_domain import Trim, combine
from .quadric_assembly import assemble


@dataclass(eq=False, slots=True)
class Strip:
    slab: int
    sheet: tuple
    low: object
    high: object
    below: tuple
    above: tuple

    def sense(self, op):
        """+1 if the upper side is exterior, -1 if the lower one is."""
        return int(selected(op, self.below))-int(selected(op, self.above))


def _shared_frame(ar, forms):
    """Minimize primitive coefficient height independently of operand order.

    Consider the supplied local frames and the world frame. A single remote
    plane must not force high-degree elimination around its own origin.
    Inspect one transformed row at a time, retaining only the winning frame.
    """
    h = ar.h
    h.stress_amount(1+len(forms))
    h.charge(384*(1+len(forms)))
    frames = {((Q(0), Q(0), Q(0)), Q(1))}
    for f in forms:
        ar.batch(16, 2*_width(f.origin+(f.scale,)))
        frames.add((f.origin, f.scale))
    if len(frames) == 1:
        return next(iter(frames))
    best = None
    for origin, scale in frames:
        h.stress_amount(1+len(forms))
        peak = total = 0
        for f in forms:
            with h.scope():
                trial = Ring(h)
                if (f.origin, f.scale) != (origin, scale):
                    f = f.in_frame(origin, scale, h=h)
                row = trial.integers(f.coefficients)
                peak = max(peak, width(row))
                total += sum(v.bit_length() for v in row)
        score = (peak, total, _width(origin+(scale,)), origin, scale)
        if best is None or score < best:
            best = score
    return best[-2:]


def _normalize(ar, domains):
    """Treat proportional supports once. Preserve all signs in the two programs."""
    h = ar.h
    coefficients = []
    orientation = []
    forms = []
    for domain in domains:
        if not isinstance(domain, (Trim, Working)) or not domain.forms:
            raise MalformedError("each operand needs a nonempty solid predicate")
        h.stress_amount(1+len(domain.forms)+(len(domain.program) if isinstance(domain, Trim) else 0))
        h.charge(896*len(domain.forms))
        if isinstance(domain, Trim) and any(op in ("edge","turn") for op, _ in domain.program):
            raise CoreGapError("a planar face contour does not define the material of a solid",
                               code="SOLID_DOMAIN")
        forms.extend(from_surface(s, h=h) for s in domain.forms)
    origin, scale = _shared_frame(ar, forms)
    for f in forms:
        if (f.origin, f.scale) != (origin, scale):
            f = f.in_frame(origin, scale, h=h)
        row = ar.integers(f.coefficients)
        if not any(row[:9]):
            raise MalformedError("constant equation in the boundary of a solid")
        sign = 1 if next(v for v in row if v) > 0 else -1
        coefficients.append(ar.scale(row, sign))
        orientation.append(sign)
    h.stress_amount(1+len(coefficients)*len(coefficients).bit_length())
    equations = tuple(sorted(set(coefficients)))
    index = {f: i for i, f in enumerate(equations)}
    columns = tuple((index[f], s) for f, s in zip(coefficients, orientation))
    if len(equations) > 1:
        origin, first, rest = _condition(ar, origin, scale, equations[:2], equations[2:])
        equations = first+rest
    if len(domains) == 1:
        return origin, scale, equations, (columns,)
    cut = len(domains[0].forms)
    return origin, scale, equations, (columns[:cut], columns[cut:])


def _sign_bits(h, size):
    """One bit for each sign relative to the common exterior ray.

    An open cell has no zero signs. Every transverse crossing flips
    exactly one bit. Prepay the masks and the width of the XOR and
    dictionary keys, including domains wider than a machine word.
    """
    words = 1+size//30
    h.stress_amount(1+size*words)
    h.charge(512+size*(64+8*words))
    return tuple(1 << j for j in range(size)), words


def _classify(h, sweep, domains, columns, *, labels=None, open_only=False):
    """Walk every open interval. Only the final predicates must be bounded.

    For a proper subexpression record all membership changes, including
    unbounded ones. No intermediate shells, contacts or owners are required.
    """
    n = len(sweep.equations)
    h.charge(1024+256*(n+sum(map(len, columns))))
    if labels is None:
        labels = {}
    require(not labels, "cannot reuse classifications from another sweep")

    masks, words = _sign_bits(h, n)

    def material(key):
        if key not in labels:
            h.stress_amount(1+n*words)
            h.charge(512+16*n+8*words)
            signs = tuple(-s if key & bit else s for s, bit in zip(sweep.initial, masks))
            values = []
            for domain, mapping in zip(domains, columns):
                h.stress_amount(1+len(mapping))
                row = tuple(s*signs[i] for i, s in mapping)
                value = domain.locate(row, h)
                require(value, "indeterminate signs in an open material cell")
                values.append(value > 0)
            labels[key] = tuple(values)
        return labels[key]

    cells, rays = {}, []
    initial = material(0)
    h.charge(1024+64*n)  # temporary ray, at most two roots per support
    active = 0
    if not open_only and any(initial):
        raise CoreGapError("unbounded material at the start of a transverse ray", code="UNBOUNDED_SOLID")
    for j, slab in enumerate(sweep.slices):
        h.stress()
        for t, stack in slab.stacks:
            h.stress_amount(1+(1+words)*len(stack))
            key = 0
            ray = []
            below = initial
            for sheet, low, high in stack:
                i, side = sheet
                previous = -sweep.initial[i] if key & masks[i] else sweep.initial[i]
                require(previous == -side, "inconsistent order of lifted roots")
                key ^= masks[i]
                above = material(key)
                if below != above and open_only:
                    active |= masks[i]
                elif below != above:
                    if low is None or high is None or not 0 < j < len(sweep.slices)-1:
                        raise CoreGapError("open boundary of a material predicate",
                                           code="UNBOUNDED_SOLID", hint="Provide all closing constraints.")
                    bounds = j, sheet, low, high
                    if bounds not in cells:
                        h.charge(896)
                        cells[bounds] = Strip(*bounds, below, above)
                    cell = cells[bounds]
                    require((cell.below, cell.above) == (below, above), "material changes inside one strip")
                    ray.append(cell)
                below = above
            if not open_only:
                require(not any(below), "unclosed material ray")
            if ray:
                h.charge(256+64*len(ray))
                rays.append(tuple(ray))
    return active if open_only else (tuple(cells.values()), tuple(rays))


def partition(h, domain, predicate, positions):
    """Project a proper subtree. Discard its sweep before visiting a sibling."""
    with h.scope():
        terms = (predicate,)
        origin, scale, equations, columns = _normalize(Ring(h), terms)
        sweep = Sweep(h, origin, scale, equations)
        labels = {}
        active = _classify(h, sweep, terms, columns, labels=labels, open_only=True)
        reduced = reduce_open(h, domain, positions, sweep, columns[0], labels, active)
    if reduced is not None:
        h.charge(reduced.size)
    return reduced


@dataclass(slots=True)
class Boundary:
    operation: str
    domain: Trim
    body: object
    patches: dict
    contacts: tuple

    @property
    def empty(self):
        return not self.body.solids


class Arrangement:
    """One preparation shared by all four regularized operations."""
    def __init__(self, domains, sweep, cells, rays, columns, labels):
        self._labels = labels
        self._graph = _Block(sweep.size)
        self.domains = domains
        self.columns = columns
        self.sweep = sweep
        self.cells = cells
        self.rays = rays

    def _reserve(self, h, size):
        # A factored program transfers the prepared arrangement out of a
        # scratch scope. Transfer the graph identity along with its bytes.
        h.charge(size)
        h._retain((self._graph,), prepaid=self._graph.size)
        return self

    def select(self, operation, *, tolerance=1e-8, h=None, _single=False):
        h = _builder_h(h)
        h.stress()
        if operation not in ("union", "intersection", "difference", "reverse_difference"):
            raise MalformedError("expected union, intersection, difference or reverse_difference")
        tol = _number(h, tolerance)
        if tol <= 0 or tol > 2**1023 or not float(tol):
            raise MalformedError("expected a positive, representable tolerance")
        with h.scope():
            if _single:
                # The direct implicit base is D union D. Do not retain duplicate
                # occurrences or indices into the discarded second program.
                require(operation == "union" and self.domains[0] is self.domains[1],
                        "single material selection requires identical operands")
                domain, columns = self.domains[0], self.columns[0]
            else:
                mode = {"union": "any", "intersection": "all"}.get(operation, "difference")
                a, b = (1, 0) if operation == "reverse_difference" else (0, 1)
                domain = combine(mode, (self.domains[a], self.domains[b]), h=h)
                h.charge(256+16*len(domain.forms))
                columns = self.columns[a]+self.columns[b]
            body, patches, contacts, size = assemble(h, self, operation, tol)
            if body.regions is not None:
                body.regions.domain = domain
                proof = certificate(h, self.sweep, domain, columns, self._labels, operation, patches)
                if proof is not None:
                    body.regions.open_cells = proof
                metadata = 2048 + 64 * (len(domain.forms) + len(domain.program))
                if proof is not None:
                    metadata += proof.size
                body._storage = (_Block(size), self._graph, _Block(metadata))
        if body.regions is None:
            h.charge(size)
        else:
            h._retain(body._storage, borrow=(self._graph,))
        return Boundary(operation, domain, body, patches, contacts)


def arrange(left, right, *, h=None):
    """Prepare two bounded sign domains without changing their source graphs."""
    if not isinstance(left, Trim) or not isinstance(right, Trim):
        raise MalformedError("expected two complete solid predicates")
    return _prepare(_builder_h(h), (left, right))


def _prepare(h, domains, bind=None):
    """Normalize once. A boundary compiler can label the very same open cells."""
    h.stress()
    with h.scope():
        origin, scale, equations, columns = _normalize(Ring(h), domains)
        sweep = Sweep(h, origin, scale, equations)
        if bind is not None:
            domains, columns = bind(h, sweep, columns)
        # Only the temporary classifier uses the reduced columns. Owners,
        # exact point queries and persistence refer to the original programs.
        labels = {}
        cells, rays = _classify(h, sweep, domains, columns, labels=labels)
        columns = tuple(d.occurrences(h, c) if isinstance(d, Working) else c
                        for d,c in zip(domains, columns))
        domains = tuple(d.domain if isinstance(d, Working) else d for d in domains)
        size = sweep.size+256*sum(map(len, columns))+8192+1024*len(cells)+sum(256+64*len(ray) for ray in rays)
        size += 512+(320+8*(len(equations)//30))*len(labels)
    return Arrangement(domains, sweep, cells, rays, columns, labels)._reserve(h, size)
