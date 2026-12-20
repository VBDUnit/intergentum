# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Recover solid predicates from oriented trims on a shared exact sweep.

Each transverse stack starts outside. Only a crossing inside an actual
trim can change material. Support signs, refined by this operand's own
branch separators, must imply equal material, even in disconnected
cells. The expression remains reusable when the tool is moved or lost.
"""
from ..brep.validate import require_brep
from ..core.errors import CoreGapError, UnsupportedError
from ..geom._projection import Ring
from ..geom.implicit import Form, substitute, ZERO
from ..geom.section_sweep import _basis
from ..geom._ray_order import lift, sign_at
from .quadric_regions import _prepare, _sign_bits
from .region_signs import project
from .trim_domain import Trim, patch_window, solid_window


def _check(test, reason):
    if not test:
        raise CoreGapError("cannot recover solid material: "+reason, code="SOLID_DOMAIN",
                           hint="Check oriented trims or supply the complete bounded solid predicate.")


def _local(ar, sweep, form):
    row = form.in_frame(sweep.origin, sweep.scale, h=ar.h)
    return ar.integers(row.coefficients)


def _window(ar, sweep, trim):
    if trim is None:
        return ()
    h = ar.h
    h.stress_amount(1+len(trim.forms))
    h.charge(512*len(trim.forms))
    axes = _basis(sweep.frame, sweep.k)
    rows = []
    for form in trim.forms:
        row = _local(ar, sweep, form)
        ar.batch(160, 4*max(abs(v).bit_length() for v in row)+32)
        rows.append(substitute(row, ZERO, axes))
    return rows


def _hit(ar, sweep, x, t, sheet, candidates):
    """Classify a sheet by the signs of its trim forms in the algebraic root."""
    h = ar.h
    i, derivative = sheet
    z = lift(ar, sweep.local[i], x, t, derivative)
    hit = None
    for patch, direction, trim, rows in candidates:
        h.stress_amount(1+len(rows))
        if trim is not None:
            signs = tuple(sign_at(ar, z, f, x, t) for f in rows)
            status = trim.locate(signs, h)
            _check(status, "boundary edge inside an open strip")
            if status < 0:
                continue
        _check(hit is None, "overlapping face interiors on one carrier")
        hit = patch, direction*derivative < 0
    return hit


def _predicate(h, forms, columns, labels, guards):
    # Only realised sign vectors are needed. All full-dimensional cells were
    # visited. No "don't care" rule for an unobserved, possibly different body.
    h.stress_amount(1+len(labels))
    count = sum(labels.values())
    _check(count, "no occupied open cell")
    size = count*len(forms)
    h.stress_amount(1+size)
    h.charge(512+192*size+128*count)
    # Merge a pair only when both sides were independently observed to
    # contain material. Eliminating a guard must never invent a sign cell.
    with h.scope():
        h.charge(1024+count*(512+64*len(forms)))
        rows = dict.fromkeys(row for row, inside in labels.items() if inside)
        for j in guards:
            h.stress_amount(1+len(rows)*(1+len(forms)))
            reduced = {}
            for row in rows:
                if row[j] and row[:j]+(-row[j],)+row[j+1:] in rows:
                    row = row[:j]+(0,)+row[j+1:]
                reduced[row] = None
            rows = reduced
        program, used, indices = [], [], []
        for row in rows:
            n = 0
            for i, sign in enumerate(row):
                if sign:
                    used.append(forms[i])
                    indices.append(columns[i])
                    program.append(("side", sign))
                    n += 1
            _check(n, "unbounded predicate")
            if n > 1:
                program.append(("all", n))
        if len(rows) > 1:
            program.append(("any", len(rows)))
        return Trim(tuple(used), tuple(program)), tuple(indices)


def _patches(h, faces, columns, tol):
    """Connected oriented sheets, using the sweep's exact carrier identity.

    A cut left by an earlier overlay may be strictly inside a sheet. Such
    edges have no defining intersection in the sweep and cannot separate
    material. Connect only actual mates, never coincident points or boxes.
    """
    h.stress_amount(1+len(faces))
    h.charge(512+384*len(faces))
    tags = {f: (i, sign if f.orientation else -sign)
            for (f, _), (i, sign) in zip(faces, columns)}
    seen = set()
    for first, trim in faces:
        if first in seen:
            continue
        tag = tags[first]
        seen.add(first)
        component = [first]
        for face in component:
            h.stress_amount(1+len(face.loops))
            for loop in face.loops:
                h.stress_amount(1+len(loop.coedges))
                for use in loop.coedges:
                    _check(use.mate is not None, "missing boundary mate")
                    other = use.mate.loop.face
                    if tags.get(other) == tag and other not in seen:
                        seen.add(other)
                        component.append(other)
        if len(component) == 1:
            yield tag, first, trim
        else:
            # A change of source inside a patch does not change material.
            # Do not attribute the entire result to one arbitrary subface.
            yield tag, None, patch_window(h, component, tol)


class _Placement:
    """One exact map for all supports, separators and patches of a sweep.

    The rows implement WorkPlane.to_local. Treat the *shared* coefficients
    as exact. Projecting each rounded world vertex back independently
    would lose incidence at a tangent before the sweep.
    """
    def __init__(self, h, chart, body):
        self.local, self.origin, self.axes = chart
        actual = body.faces()
        h.stress_amount(1+len(actual))
        h.charge(1024+256*len(actual))
        self.owners = dict(zip(self.local.faces(), actual, strict=True))

    def world(self, h, form):
        with h.scope():
            coeff = form.pullback(ZERO, self.axes, h=h).coefficients
        return Form(coeff, self.origin, h=h)

    def trim(self, h, window):
        if window is None:
            return None
        h.stress_amount(1+len(window.forms))
        h.charge(256+64*len(window.forms))
        return Trim(tuple(self.world(h,f) for f in window.forms), window.program)


class _Operand:
    def __init__(self, h, body, tol, *, reuse=False):
        require_brep(body, h, "Boolean operand")
        self.regions = body.regions
        self.faces = []
        self.tol = tol
        self.sources = []
        self.owners = {}
        self.lookup = {}
        self.names = ()
        if self.regions is not None:
            self.seed = self.regions.domain
            _check(self.seed is not None, "missing source predicate")
            _check(not self.regions.sources or len(self.regions.sources) == len(self.seed.forms),
                   "source names do not match the material definition")
            if reuse:
                self.seed = project(h, self.regions) or self.seed
            return
        forms, guards = [], []
        recipe = body._construction
        chart = recipe.chart(h,body) if recipe is not None else None
        self.placement = _Placement(h,chart,body) if chart is not None else None
        for f in (self.placement.local if self.placement else body).faces():
            h.stress()
            h.charge(896)
            form, window, planes = solid_window(f, tol, h)
            if self.placement:
                form = self.placement.world(h,form)
                planes = tuple(self.placement.world(h,p) for p in planes)
            self.faces.append((f, window))
            forms.append(form)
            # Opposite nappes and disconnected angular branches can have
            # identical carrier signs. Keep their supporting separators.
            if planes:
                h.stress_amount(1+len(planes))
                h.charge(64*len(planes))
                guards.extend(planes)
        self.seed = Trim(tuple(forms+guards), ())

    def bind(self, h, sweep, columns):
        ar = Ring(h)
        if self.regions is not None:
            self.names = self.regions.sources
            h.stress_amount(1+len(sweep.equations)+len(self.regions.cells))
            h.charge(1024+512*(len(sweep.equations)+len(self.regions.cells)))
            index = {row:i for i,row in enumerate(sweep.equations)}
            for face in self.regions.cells:
                row = _local(ar, sweep, face.surface.form)
                i = index.get(row)
                _check(i is not None, "lost the source of a boundary sheet")
                self.lookup.setdefault(i, []).append(face)
            return self.seed, columns

        # Work with one variable per carrier, remembering the original
        # orientation of every face even on shared or reversed planes.
        h.stress_amount(1+len(columns))
        h.charge(1024+512*len(columns))
        groups, variables = {}, {}
        for (i, sign), form in zip(columns, self.seed.forms):
            variables.setdefault(i, (sign, form))
        for (i, direction), source, trim in _patches(h, self.faces, columns, self.tol):
            if self.placement:
                if source is not None:
                    source = self.placement.owners[source]
                trim = self.placement.trim(h,trim)
            patch = len(self.sources)
            self.sources.append(source)
            groups.setdefault(i, []).append((patch, direction, trim, _window(ar, sweep, trim)))
        unique = tuple((i, s) for i, (s, _) in variables.items())
        labels, visited = {}, set()

        masks, words = _sign_bits(h, len(unique))
        flags = {i: bit for (i, _), bit in zip(unique, masks)}
        known = {}

        def label(key, inside):
            if key not in known:
                h.stress_amount(1+len(unique)*words)
                h.charge(512+24*len(unique)+8*words)
                row = tuple(sweep.initial[i]*(-s if key & bit else s)
                            for (i, s), bit in zip(unique, masks))
                labels[row] = known[key] = inside
            _check(known[key] == inside,
                   "disconnected cells with identical signs have different material")

        for j, slab in enumerate(sweep.slices):
            h.stress()
            for t, stack in slab.stacks:
                h.stress_amount(1+(1+words)*len(stack))
                inside = False
                state = 0
                label(state, inside)
                for sheet, low, high in stack:
                    i, polarity = sheet
                    if i not in variables:
                        continue
                    if i in groups:
                        key = j, sheet, low, high
                        # A track is one open arc, split at every incident
                        # event. Identical limits in adjacent slabs continue
                        # across a non-collapsed open interval of this sheet.
                        # Projection is finite, so no whole edge can lie at
                        # the intervening level. Never jump a missing slab:
                        # the same bounds can reappear after a hole.
                        if key not in self.owners:
                            h.stress()
                            previous = j-1, sheet, low, high
                            if previous in self.owners:
                                hit = self.owners[previous]
                            else:
                                with h.scope():
                                    hit = _hit(Ring(h), sweep, slab.x, t, sheet, groups[i])
                            h.charge(448)
                            self.owners[key] = hit
                        hit = self.owners[key]
                        if hit is not None:
                            patch, entering = hit
                            _check(entering != inside, "inconsistent entry/exit orientation")
                            visited.add(patch)
                            inside = entering
                    old = -sweep.initial[i] if state & flags[i] else sweep.initial[i]
                    _check(old == -polarity, "inconsistent order of solid crossings")
                    state ^= flags[i]
                    label(state, inside)
                _check(not inside, "open shell on a transverse line")
        _check(len(visited) == len(self.sources), "a patch has no certified interior")
        guards = tuple(j for j, (i, _) in enumerate(unique) if i not in groups)
        return _predicate(h, tuple(f for _, f in variables.values()), unique, labels, guards)

    def owner(self, cell):
        if self.regions is None:
            patch = self.owners[cell.slab, cell.sheet, cell.low, cell.high][0]
            return self.sources[patch]
        owners = self.lookup.get(cell.sheet[0], ())
        return owners[0] if len(owners) == 1 else None


class SolidPlan:
    def __init__(self, h, a, b, tol, *, reuse=False):
        # Keep the full sweep as the default until exchange and mesh checks
        # also cover reduced partitions. Each operand chooses independently.
        self.operands = tuple(_Operand(h, body, tol, reuse=reuse) for body in (a, b))
        self.tol = tol
        self.graph = _prepare(h, tuple(o.seed for o in self.operands), self._bind)
        # No synthetic cut may acquire a physical material transition.
        h.stress_amount(1+2*len(self.graph.cells))
        for cell in self.graph.cells:
            for k, operand in enumerate(self.operands):
                if operand.regions is None and cell.below[k] != cell.above[k]:
                    key = cell.slab, cell.sheet, cell.low, cell.high
                    _check(operand.owners.get(key) is not None, "boundary outside its trim")
        # Bind runs inside the sweep scratch scope. Its source indices and
        # strip provenance remain live through selection and publication.
        for operand in self.operands:
            h.charge(1024+448*len(operand.owners)+512*len(operand.lookup)+16*len(operand.sources))
            if operand.regions is not None:
                h.charge(128*len(operand.regions.cells))

    def _bind(self, h, sweep, columns):
        a,b = (o.bind(h, sweep, c) for o,c in zip(self.operands, columns))
        return (a[0], b[0]), (a[1], b[1])

    def select(self, h, op, origins):
        plan = self.graph
        h.stress_amount(1+len(plan.cells))
        if all(c.sense(op) == c.below[0]-c.above[0] for c in plan.cells):
            return None
        result = plan.select(op, tolerance=self.tol, h=h)
        if result.empty:
            raise UnsupportedError("Boolean %s: the result contains no material" % op,
                                   code="BOOLEAN_EMPTY", hint="check overlap and operand order")
        n = len(result.domain.forms)
        h.stress_amount(1+n+len(result.patches))
        h.charge(1024+64*n+256*len(result.patches))
        order = (1, 0) if op == "reverse_difference" else (0, 1)
        result.body.regions.sources = tuple(
            name for i in order for name in (self.operands[i].names or (None,)*len(plan.domains[i].forms)))
        if origins is not None:
            for face, cells in result.patches.items():
                h.stress_amount(1+len(cells))
                first = cells[0]
                side = 0 if first.below[0] != first.above[0] else 1
                source = self.operands[side].owner(first)
                for c in cells:
                    if c.below[side] == c.above[side] or self.operands[side].owner(c) is not source:
                        source = None
                        break
                origins[face] = origins[source] if source else (side, None)
        return result.body


def shared_labels(h, old, new, tags):
    """Match physical carriers across a change of sweep coordinates.

    A single patch may replace several old chart faces. A label belonging
    only to one candidate must never migrate to a different patch.
    """
    ar = Ring(h)
    h.stress_amount(1+len(old.cells)+len(new.cells))
    h.charge(1024+448*(len(old.cells)+len(new.cells)))
    common = {}
    for face in old.cells:
        row = _local(ar, new.sweep, face.surface.form)
        names = tags.get(id(face), ())
        h.stress_amount(1+len(names))
        h.charge(256+128*len(names))
        if row not in common:
            common[row] = set(names)
        else:
            common[row].intersection_update(names)
    return {f: common.get(new.sweep.equations[group[0].sheet[0]], ())
            for f,group in new.cells.items()}
