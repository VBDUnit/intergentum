# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)

"""Value representation of bounded implicit solids and their editable history.

A record stores equations and the material program. Ray order, chart cuts,
graph labels and object identities are products of a build, never input data.
"""
from fractions import Fraction as Q

from ..brep.validate import require_brep
from ..core.errors import (CODE_SELECTOR_EMPTY, CODE_SELECTOR_AMBIGUOUS, Diag,
                           MalformedError, UnsupportedError)
from ..core.limits import _builder_h
from ..geom.implicit import Form, _number, _values
from ..geom._exact import Arithmetic
from ..ops.region_program import rebuild, validate_program
from ..ops.trim_domain import Trim
from .features import Feature

_VERSION = 1
_OPERATIONS = ("new", "union", "intersection", "difference", "reverse_difference")


def _expect(ok, detail):
    if not ok:
        raise MalformedError("implicit solid: "+detail)


def _ratio(x):
    return x.numerator, x.denominator


def _rational(ar, pair):
    _expect(type(pair) is tuple and len(pair) == 2 and
            all(type(v) is int for v in pair) and pair[1] > 0,
            "expected integer numerator and positive denominator")
    p, q = pair
    ar.batch(4, p.bit_length()+q.bit_length()+1)
    return Q(p, q)


def encode_domain(domain, *, h=None):
    """Versioned, immutable parameters accepted by the normal feature stack."""
    h = _builder_h(h)
    h.stress()
    _expect(isinstance(domain, Trim), "expected a solid predicate")
    rows = domain.forms
    validate_program(h, domain.program, len(rows))
    h.stress_amount(1+len(rows)*14)
    h.charge(256+1536*len(rows))
    _expect(all(isinstance(f, Form) for f in rows), "expected implicit forms")
    data = tuple(tuple(_ratio(x) for x in f.coefficients+f.origin+(f.scale,)) for f in rows)
    return _VERSION, data, domain.program


def _domain(h, geometry, offset=(0, 0, 0), scale=1):
    h.stress()
    _expect(type(geometry) is tuple and len(geometry) == 3 and
            type(geometry[0]) is int and geometry[0] == _VERSION, "unsupported geometry version")
    _, rows, ops = geometry
    _expect(type(rows) is tuple, "missing equation table")
    validate_program(h, ops, len(rows))
    k, delta = _number(h, scale), _values(h, offset)
    _expect(k > 0, "expected positive uniform scale")
    h.charge(512+128*len(rows))
    forms = []
    for row in rows:
        _expect(type(row) is tuple and len(row) == 14, "incomplete local equation")
        with h.scope():
            h.charge(8192)
            ar = Arithmetic(h)
            v = tuple(_rational(ar, r) for r in row)
            _expect(any(v[:9]), "constant equation in the boundary of a solid")
            width = max(max(x.numerator.bit_length(), x.denominator.bit_length())
                        for x in v[10:]+delta+(k,))
            ar.batch(12, 4*width+2)
            origin = tuple(x*k+d for x,d in zip(v[10:13],delta))
            unit = v[13]*k
        forms.append(Form(v[:10], origin, unit, h=h))
    return Trim(tuple(forms), ops)


def _base(h, domain, tolerance):
    # A single closed expression. The two sides of the common arrangement
    # refer to the same predicate. No duplicate definition survives the build.
    plan = rebuild(h, domain)
    result = plan.select("union", tolerance=tolerance, h=h, _single=True)
    if result.empty:
        raise UnsupportedError("solid definition encloses no material", code="EMPTY_BODY")
    return result.body, plan.columns[0]


def _signature(h, body):
    """Components, shell ownership and genus, independent of chart subdivision."""
    def euler(shell):
        vertices, edges = set(), set()
        chi = 0
        for face in shell.faces:
            h.stress()
            chi += 2-len(face.loops)
            for loop in face.loops:
                h.stress_amount(1+len(loop.coedges))
                h.charge(256*len(loop.coedges))
                for ce in loop.coedges:
                    vertices.add(ce.vertex)
                    edges.add(ce.edge)
        return len(vertices)-len(edges)+chi

    shapes = []
    for solid in body.solids:
        n = len(solid.shells)
        h.charge(256+128*n)
        h.stress_amount(1+n*n.bit_length())
        outer, *voids = map(euler,solid.shells)
        shapes.append((outer, tuple(sorted(voids))))
    n = len(shapes)
    h.stress_amount(1+n*n.bit_length())
    return tuple(sorted(shapes))


def _validate_topology(h, signature):
    """Only compare a canonical component list after independently assembling it."""
    def euler(v):
        _expect(type(v) is int, "invalid shell characteristic")
        h.bits_cost(v, 64)
        _expect(v <= 2 and v % 2 == 0, "invalid shell characteristic")

    _expect(type(signature) is tuple and signature, "missing shell topology")
    h.stress_amount(1+len(signature))
    last = None
    for item in signature:
        _expect(type(item) is tuple and len(item) == 2 and type(item[1]) is tuple,
                "invalid shell topology")
        outer, voids = item
        euler(outer)
        h.stress_amount(1+len(voids))
        for i, v in enumerate(voids):
            euler(v)
            _expect(not i or voids[i-1] <= v, "unordered void shells")
        _expect(last is None or last <= item, "unordered solid components")
        last = item


class RegionBoundary:
    """Direct analytic boundary codec. No CAD operations are replayed."""

    @staticmethod
    def encode(body, h):
        h.stress()
        data = body.regions
        if data is None or data.domain is None:
            raise UnsupportedError("direct boundary needs a complete implicit material definition",
                                   code="SOLID_DOMAIN",
                                   hint="Save the original CAD history or its ImportedSolid feature.")
        data.check(body, h)
        return dict(geometry=encode_domain(data.domain, h=h), tolerance=_ratio(data.tol),
                    topology=_signature(h, body))

    @staticmethod
    def persist_build(args, h, report):
        h.stress()
        _expect(args.keys() == {"geometry", "tolerance", "topology"}, "incomplete boundary record")
        with h.scope():
            tol = _rational(Arithmetic(h), args["tolerance"])
            _expect(0 < tol <= 2**1023 and float(tol), "expected a positive, representable tolerance")
            _validate_topology(h, args["topology"])
            domain = _domain(h, args["geometry"])
            body, _ = _base(h, domain, tol)
            require_brep(body, h, "restored implicit solid")
            _expect(_signature(h, body) == args["topology"], "rebuilt shell topology differs from record")
        h._retain(body._storage)
        return body


class RegionFeature(Feature):
    """A closed operand by value. Optional support tag must still resolve once."""

    persist = ("geometry", "op", "offset", "scale", "name", "requires_face", "tolerance")
    persist_h = "h"
    _normalizes_before_commit = True

    def __init__(self, geometry, op="new", offset=(0,0,0), scale=1, name=None,
                 requires_face=None, tolerance=1e-8, *, h=None):
        super().__init__(name)
        h = _builder_h(h)
        h.stress()
        self.geometry, self.op, self.offset = geometry, op, offset
        self.scale, self.requires_face, self.tolerance = scale, requires_face, tolerance
        with h.scope():
            self._operand(h)

    @classmethod
    def from_domain(cls, domain, *, h=None, **kw):
        h = _builder_h(h)
        return cls(encode_domain(domain, h=h), h=h, **kw)

    @classmethod
    def from_body(cls, body, *, h=None, **kw):
        h = _builder_h(h)
        h.stress()
        if body.regions is None:
            raise UnsupportedError("missing implicit material definition", code="SOLID_DOMAIN")
        data = body.regions
        data.check(body, h)
        kw.setdefault("tolerance", float(data.tol))
        return cls.from_domain(data.domain, h=h, **kw)

    def _operand(self, h):
        _expect(type(self.op) is str and self.op in _OPERATIONS, "unknown operation")
        _expect(type(self.offset) is tuple and len(self.offset) == 3 and all(type(x) in (float,int) for x in self.offset)
                and type(self.scale) in (float,int), "expected numeric offset triple and scale")
        _expect(type(self.tolerance) in (int,float) and _number(h,self.tolerance) > 0,
                "expected positive tolerance")
        _expect(self.name is None or type(self.name) is str, "expected a feature name")
        _expect(self.requires_face is None or
                (self.op != "new" and type(self.requires_face) is str and self.requires_face),
                "expected the name of a supporting face")
        return _domain(h, self.geometry, self.offset, self.scale)

    def apply(self, h, payload):
        cad = self._body(payload)
        right = self._operand(h)
        n = len(right.forms)
        tag = self.name
        h.stress_amount(1+n*(1+len(tag or "")))
        h.charge(512+n*(384+4*len(tag or "")))
        sources = tuple(("%s.%d" % (tag,i)) if tag else None for i in range(n))
        if self.op == "new":
            if not cad.is_empty():
                raise UnsupportedError("new implicit base requires an empty body", code="SOLID_DOMAIN")
            body, mapping = _base(h, right, self.tolerance)
        else:
            old = cad.brep.regions
            if old is None:
                raise UnsupportedError("prior feature has no implicit material definition",
                                       code="SOLID_DOMAIN", hint="Start from a bounded implicit solid.")
            old.check(cad.brep, h)
            if self.requires_face:
                with h.scope():
                    h.stress_amount(1+len(self.requires_face))
                    found = (f for f in old.cells if self.requires_face in cad.tags.get(id(f), ()))
                    count = old.connected_supports(found, h)
                    if count != 1:
                        raise UnsupportedError("support %r identifies %d connected regions, expected one"
                                               % (self.requires_face, count),
                                               code=CODE_SELECTOR_AMBIGUOUS if count else CODE_SELECTOR_EMPTY,
                                               hint="Check the named support after the earlier edit.")
            plan = rebuild(h, right, old)
            result = plan.select(self.op, tolerance=self.tolerance, h=h)
            if result.empty:
                raise UnsupportedError(self.op+" leaves no solid", code="EMPTY_BODY",
                                       hint="Check placement, size and operand order.")
            h.stress_amount(1+len(plan.cells))
            if all(c.sense(self.op) == c.below[0]-c.above[0] for c in plan.cells):
                payload.notice = Diag(self, "ok", "NO_EFFECT", self.op+" changes no material",
                                      "check placement, overlap and operand order")
                return payload
            body = result.body
            a,b = plan.columns
            h.charge(256+64*(len(a)+len(b)))
            previous = old.sources or (None,)*len(a)
            if self.op == "reverse_difference":
                sources, mapping = sources+previous, b+a
            else:
                sources, mapping = previous+sources, a+b
        h.stress_amount(1+len(mapping)+len(body.regions.cells))
        h.charge(512+512*(len(mapping)+len(body.regions.cells)))
        by_sheet = {}
        for entry, source in zip(mapping, sources, strict=True):
            if entry is not None and source:
                by_sheet.setdefault(entry[0],set()).add(source)
        tags = {}
        for f,group in body.regions.cells.items():
            names = by_sheet.get(group[0].sheet[0], ())
            h.stress_amount(1+len(names))
            h.charge(256*len(names))
            tags[id(f)] = set(names)
        body.regions.sources = sources
        # The assembler already oriented and certified every arc. Publish
        # only after the support checks and source mapping have succeeded.
        cad._brep, cad.tags = body, tags
        return payload
