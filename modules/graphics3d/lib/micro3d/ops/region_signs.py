# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Projection of *realised open* sign cells of a material predicate.

A mask records crossings relative to the original sweep's exterior signs.
Dropping a column is safe only when the projected masks still determine
material. This says nothing about a zero sign or the owner of a patch.
Keep the closed expression and its occurrence indices separately.
"""
from dataclasses import dataclass

from ..core.errors import CoreGapError
from .assembly import _material


def _check(ok, detail):
    if not ok:
        raise CoreGapError("inconsistent solid classification: "+detail, code="SOLID_DOMAIN",
                           hint="Rebuild the operand from its full material definition.")


def selected(op, pair):
    if op == "reverse_difference":
        return _material("difference", pair[1], pair[0])
    return _material(op, pair[0], pair[1])


@dataclass(frozen=True, slots=True)
class OpenCells:
    """Immutable evidence shared only by exact remaps of this partition."""
    sweep: object
    initial: tuple
    domain: object
    rows: tuple
    # For each sweep equation, a position and sign in the closed expression.
    # An auxiliary separator can already be absent from that expression.
    sources: tuple
    active: int
    omitted: bool
    size: int


def certificate(h, sweep, domain, columns, labels, operation, patches):
    """Select from the same labelled stacks that generated the boundary."""
    n = len(sweep.equations)
    words = 1+n//30
    _check(len(columns) == len(domain.forms), "lost predicate occurrence")
    h.stress_amount(1+n*words+len(columns)+len(patches)*words)
    h.charge(1024+256*n)
    sources = [None]*n
    omitted = False
    for pos, entry in enumerate(columns):
        if entry is None:
            omitted = True
            continue
        i, sign = entry
        sources[i] = (pos, sign)
    active = 0
    for group in patches.values():
        i = group[0].sheet[0]
        _check(sources[i] is not None, "boundary sheet has no defining surface")
        active |= 1 << i
    # With no removable column the closed predicate is already sufficient.
    # An older projection may have removed occurrences before this sweep.
    if not omitted and all(src is None or active & (1 << i)
                           for i, src in enumerate(sources)):
        return None
    h.stress_amount(1+len(labels)*words)
    size = 1024+192*n+(192+8*words)*len(labels)
    h.charge(size)
    _check(labels.get(0) == (False, False), "missing exterior cell")
    rows = tuple((mask, selected(operation, pair)) for mask, pair in labels.items())
    return OpenCells(sweep, sweep.initial, domain, rows, tuple(sources), active, omitted, size)


def _separators(h, rows, active, available, words):
    """Each collision requires at least one distinguishing source column.

    Keep the first distinguishing bit in the common sweep order. Each pass
    adds a bit or terminates. No enumeration of unrealised sign vectors.
    """
    keep = active
    while True:
        h.stress_amount(1+len(rows)*(1+words))
        with h.scope():
            h.charge(512+len(rows)*(256+8*words))
            first = {}
            for row in rows:
                mask, inside = row
                other, label = first.setdefault(mask & keep, row)
                if label != inside:
                    choices = (mask ^ other) & available
                    if not choices:
                        return None
                    keep |= choices & -choices
                    break
            else:
                return keep


@dataclass(frozen=True, slots=True)
class Working:
    """Open-cell evaluator with positions in the original closed expression."""
    domain: object
    positions: tuple
    forms: tuple

    def occurrences(self, h, columns):
        """Map working indices back into the complete source program."""
        n = len(self.domain.forms)
        h.stress_amount(1+n+len(columns))
        h.charge(512+32*n)
        full = [None]*n
        for pos, entry in zip(self.positions, columns, strict=True):
            full[pos] = entry
        return tuple(full)


@dataclass(frozen=True, slots=True)
class Projection(Working):
    """Transient sign lookup. Never used to classify a point on a surface."""
    labels: dict

    def locate(self, signs, h):
        h.stress_amount(1+len(signs))
        value = self.labels.get(signs)
        _check(value is not None, "open cell absent from the source partition")
        return 1 if value else -1

    @property
    def size(self):
        n = len(self.positions)
        return 1024+96*n+(384+16*n)*len(self.labels)


def project(h, regions):
    """Choose one classifier before starting the new sweep, or keep the full one."""
    proof = regions.open_cells
    if proof is None:
        return None
    _check(proof.sweep is regions.sweep and proof.initial is regions.sweep.initial
           and proof.domain is regions.domain,
           "material definition changed since assembly")
    return _project(h, proof.domain, proof.sources, proof.initial, proof.rows,
                    proof.active, proof.omitted)


def reduce_open(h, domain, positions, sweep, columns, labels, active):
    """A temporary subprogram need not bound a solid, or even contain material."""
    n = len(sweep.equations)
    h.stress_amount(1+n+len(columns)+len(labels)*(1+n//30))
    h.charge(1024+256*n+128*len(labels))
    sources = [None]*n
    for pos, (i, sign) in zip(positions, columns, strict=True):
        sources[i] = (pos, sign)
    _check(all(sources) and 0 in labels, "incomplete open partition")
    rows = tuple((mask, pair[0]) for mask, pair in labels.items())
    return _project(h, domain, sources, sweep.initial, rows, active, False)


def _project(h, domain, sources, initial, rows, active, omitted):
    n = len(sources)
    words = 1+n//30
    with h.scope():
        h.stress_amount(1+n*words)
        h.charge(512+n*(256+8*words))
        available = sum(1 << i for i, src in enumerate(sources) if src is not None)
        _check((active & available) == active, "missing boundary support")
        keep = _separators(h, rows, active, available, words)
        # For a constant subprogram keep one carrier from the expression.
        # Even a constant root then has a transverse ray to classify.
        if keep == 0:
            keep = available & -available
        if keep is None or (keep == available and not omitted):
            return None
        # The source bit is relative to the OLD transverse direction. Convert
        # to the sign of the retained expression occurrence. The next sweep
        # independently normalises its frame, direction and proportional forms.
        positions, signs = [], []
        for i, src in enumerate(sources):
            if keep & (1 << i):
                pos, orientation = src
                positions.append(pos)
                signs.append((1 << i, initial[i]*orientation))
        h.stress_amount(1+len(rows)*(1+len(signs)*words))
        h.charge(1024+96*n)
        table = {}
        for mask, inside in rows:
            h.charge(384+16*len(signs))
            row = tuple(-s if mask & bit else s for bit, s in signs)
            _check(table.setdefault(row, inside) == inside, "ambiguous projected open cell")
        positions = tuple(positions)
        forms = tuple(domain.forms[pos] for pos in positions)
        result = Projection(domain, positions, forms, table)
    h.charge(result.size)
    return result
