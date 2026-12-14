# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Work and memory accounting for one task.

An Organism keeps two counters. `serotonin` is a reserve of work units: every
public call spends at least one, and work proportional to the size of a
request is paid before it is done. `cortisol` is the memory the task holds at
once: it is charged before memory is taken and released when it is let go.
Running out of the reserve raises SerotoninBurnout; passing the memory ceiling
raises CortisolBurnout.

`multiplier` (0 to 1000) scales both the reserve and the ceiling. A host with
its own accounting passes an object with stress(n), charge(n) and release(n)
instead, and the library charges that.
"""

import math

from ._errors import (InputError, InternalError, SerotoninBurnout,
                      CortisolBurnout)

# Work reserve of one task at multiplier 1. Flat: it does not grow with the
# size of the input, because a vector chart has no canvas that must be visited
# point by point, and a reserve that grows with the input would buy a large
# hostile input the tolerance to finish. Calibrated so that honest heavy charts
# (hundreds of thousands of points, a 500x500 heatmap, a KDE over a hundred
# thousand values) pass with room to spare and ten times that starts to hurt.
_MX_SEROTONIN = 20_000_000

# Live memory the organism is willing to hold at multiplier 1.
_MX_CORTISOL_CEILING = 1 << 30

# Persistence: the unit is one public call, not one charge -- a single honest
# call may charge thousands of times while drawing a large heatmap, and that is
# not persistence. After this many calls in one task each further call pays a
# surcharge growing as base**(calls - threshold). An honest script makes
# thousands of calls, a heavy one tens of thousands; ten times the heaviest
# begins to hurt, and a loop making a few million calls is finished.
# Computed on float so the surcharge itself stays O(1).
_MX_LATE_CALL_FROM = 200_000
_MX_LATE_CALL_BASE = 1.0000168

# Nesting: entering level d costs base**max(d - free, 0). Twenty levels are
# free, which covers any formula a person writes; around eighty the reserve is
# gone, well before Python's recursion limit.
_MX_DEPTH_FREE = 20
_MX_DEPTH_BASE = 1.3

_MX_MULTIPLIER_MAX = 1000.0


def _mx_amount(value):
    """A charge as a non-negative int. Non-finite means unbounded."""
    if value.__class__ is int:
        amount = value
    elif isinstance(value, float):
        if value != value or value == math.inf:
            return None
        amount = int(math.ceil(value))
    else:
        amount = int(value)
    if amount < 0:
        raise InternalError("a negative charge was computed (%r)" % (value,))
    return amount


def _mx_bits(value):
    """Magnitude probe in bits, cheap for any int or float.

    Used before arithmetic on a number the caller supplied, so a huge integer
    dies on its size estimate instead of inside a multiplication.
    """
    if isinstance(value, bool):
        return 1
    if isinstance(value, int):
        return abs(value).bit_length()
    if isinstance(value, float):
        if value != value or value in (math.inf, -math.inf):
            return 1024
        if value == 0.0:
            return 0
        return max(math.frexp(value)[1], 0)
    return 0


class _mx_Scope:
    """Releases on exit whatever cortisol was charged inside it."""

    __slots__ = ("organism",)

    def __init__(self, organism):
        self.organism = organism

    def __enter__(self):
        self.organism._scopes.append(0)
        return self.organism

    def __exit__(self, *exc):
        held = self.organism._scopes.pop()
        self.organism._drop(held)
        return False


class _mx_Descent:
    """One level deeper: the depth price is paid before the child is expanded."""

    __slots__ = ("organism",)

    def __init__(self, organism):
        self.organism = organism

    def __enter__(self):
        self.organism._depth += 1
        try:
            self.organism._charge_depth()
        except BaseException:
            # __exit__ is never invoked when entering the scope fails.
            self.organism._depth -= 1
            raise
        return self.organism

    def __exit__(self, *exc):
        self.organism._depth -= 1
        return False


class _mx_Labelled:
    """Names the public operation running, for the burnout message."""

    __slots__ = ("organism", "previous", "name")

    def __init__(self, organism, name):
        self.organism = organism
        self.name = name
        self.previous = None

    def __enter__(self):
        self.previous = self.organism._operation
        self.organism._operation = self.name
        return self.organism

    def __exit__(self, *exc):
        self.organism._operation = self.previous
        return False


class Organism:
    """One task's sense of danger. Not shared between threads or tasks.

    The contract the rest of the library uses:
      stress(amount)            spend serotonin, at least one unit
      stress_magnitude(v, bits) spend for the size of a caller's number
      charge(nbytes)            raise cortisol before holding memory
      release(nbytes)           lower it when the memory is let go
      scope()                   context: release what was charged inside
      descend()                 context: one nesting level deeper
    """

    __slots__ = ("multiplier", "_serotonin", "_cortisol", "_peak",
                 "_ceiling", "_count", "_depth", "_scopes", "_operation")

    def __init__(self, multiplier=1.0):
        factor = _mx_multiplier(multiplier)
        self.multiplier = factor
        self._serotonin = int(_MX_SEROTONIN * factor)
        self._ceiling = int(_MX_CORTISOL_CEILING * factor)
        self._cortisol = 0
        self._peak = 0
        self._count = 0
        self._depth = 0
        self._scopes = []
        self._operation = None

    # read-only diagnostics -------------------------------------------------

    @property
    def serotonin(self):
        return self._serotonin

    @property
    def cortisol(self):
        return self._cortisol

    @property
    def cortisol_peak(self):
        return self._peak

    @property
    def cortisol_ceiling(self):
        return self._ceiling

    # serotonin ---------------------------------------------------------------

    def stress(self, amount=1):
        """Spend work units, at least one, and check at once."""
        cost = _mx_amount(amount)
        if cost is None:
            self._serotonin = 0
            raise SerotoninBurnout(self._operation, "an unbounded charge")
        remaining = self._serotonin - (cost if cost > 1 else 1)
        self._serotonin = remaining
        if remaining <= 0:
            raise SerotoninBurnout(self._operation, "the reserve is spent")

    def persist(self):
        """The persistence surcharge for one more public call in this task.

        A separate deduction from the call's own floor, checked on its own.
        """
        count = self._count
        self._count = count + 1
        excess = count - _MX_LATE_CALL_FROM
        if excess > 0:
            surcharge = pow(_MX_LATE_CALL_BASE, float(excess)) - 1.0
            if not surcharge < self._serotonin:
                self._serotonin = 0
                raise SerotoninBurnout(self._operation,
                                       "too many calls in one task")
            self.stress(surcharge)

    def stress_magnitude(self, value, bits):
        """Spend for a number larger than `bits` bits: (excess bits) squared."""
        excess = _mx_bits(value) - bits
        if excess > 0:
            self.stress(excess * excess)

    # cortisol ----------------------------------------------------------------

    def charge(self, nbytes):
        size = _mx_amount(nbytes)
        if size is None:
            raise CortisolBurnout(self._operation, "an unbounded allocation")
        live = self._cortisol + size
        if live > self._ceiling:
            raise CortisolBurnout(
                self._operation,
                "%d bytes live would pass the ceiling of %d"
                % (live, self._ceiling))
        self._cortisol = live
        if live > self._peak:
            self._peak = live
        if self._scopes:
            self._scopes[-1] += size

    def release(self, nbytes):
        size = _mx_amount(nbytes)
        if size is None:
            size = self._cortisol
        if self._scopes:
            inner = self._scopes[-1] - size
            self._scopes[-1] = inner if inner > 0 else 0
        self._drop(size)

    def _drop(self, size):
        live = self._cortisol - size
        self._cortisol = live if live > 0 else 0

    def scope(self):
        return _mx_Scope(self)

    # nesting -----------------------------------------------------------------

    def descend(self):
        return _mx_Descent(self)

    def _charge_depth(self):
        steps = self._depth - _MX_DEPTH_FREE
        if steps <= 0:
            self.stress(1)
            return
        price = pow(_MX_DEPTH_BASE, float(steps))
        if not price < self._serotonin:
            self._serotonin = 0
            raise SerotoninBurnout(self._operation,
                                   "nesting %d levels deep" % self._depth)
        self.stress(price)

    def operation(self, name):
        return _mx_Labelled(self, name)


class _mx_HostOrganism:
    """Wraps an organism supplied by the host.

    The host's organism keeps the books: serotonin, cortisol and its own
    exhaustion exceptions. This wrapper adds what the library needs on top and
    the host contract may not provide -- nesting depth, cortisol scopes, the
    floor of one unit and the refusal of a negative charge.
    """

    __slots__ = ("host", "_depth", "_scopes", "_operation")

    def __init__(self, host):
        for name in ("stress", "charge", "release"):
            if not callable(getattr(host, name, None)):
                raise InputError(
                    "organism must provide stress(), charge() and release(); "
                    "%r has no %s()" % (type(host).__name__, name))
        self.host = host
        self._depth = 0
        self._scopes = []
        self._operation = None

    def stress(self, amount=1):
        cost = _mx_amount(amount)
        if cost is None:
            raise SerotoninBurnout(self._operation, "an unbounded charge")
        self.host.stress(cost if cost > 1 else 1)

    def stress_magnitude(self, value, bits):
        excess = _mx_bits(value) - bits
        if excess > 0:
            self.stress(excess * excess)

    def persist(self):
        """Persistence is the host organism's own business; its every charge
        already counts towards it."""
        return None

    def charge(self, nbytes):
        size = _mx_amount(nbytes)
        if size is None:
            raise CortisolBurnout(self._operation, "an unbounded allocation")
        self.host.charge(size)
        if self._scopes:
            self._scopes[-1] += size

    def release(self, nbytes):
        size = _mx_amount(nbytes)
        if size is None:
            return
        if self._scopes:
            inner = self._scopes[-1] - size
            self._scopes[-1] = inner if inner > 0 else 0
        self.host.release(size)

    def _drop(self, size):
        if size > 0:
            self.host.release(size)

    def scope(self):
        return _mx_Scope(self)

    def descend(self):
        return _mx_Descent(self)

    def _charge_depth(self):
        steps = self._depth - _MX_DEPTH_FREE
        if steps <= 0:
            self.stress(1)
            return
        price = pow(_MX_DEPTH_BASE, float(steps))
        if price == math.inf:
            raise SerotoninBurnout(self._operation,
                                   "nesting %d levels deep" % self._depth)
        self.stress(price)

    def operation(self, name):
        return _mx_Labelled(self, name)


def _mx_multiplier(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise InputError("multiplier must be a number from 0 to 1000, not %r"
                         % (type(value).__name__,))
    if isinstance(value, int) and abs(value).bit_length() > 16:
        raise InputError("multiplier must be a number from 0 to 1000")
    factor = float(value)
    if not 0.0 <= factor <= _MX_MULTIPLIER_MAX:
        raise InputError("multiplier must be a number from 0 to 1000, got %r"
                         % (value,))
    return factor


def _mx_organism(organism=None, multiplier=1.0):
    """The organism for a new task: the caller's, or a fresh one."""
    if organism is None:
        return Organism(multiplier)
    if not (isinstance(multiplier, (int, float)) and multiplier == 1.0):
        raise InputError("multiplier applies only to an organism the library "
                         "creates; pass one or the other")
    if isinstance(organism, (Organism, _mx_HostOrganism)):
        return organism
    return _mx_HostOrganism(organism)


# Builtin exceptions that mean the library itself failed. They are converted at
# the public boundary into InternalError; anything else -- the library's own
# family, or a host organism's exhaustion -- passes through untouched.
_MX_UNEXPECTED = (TypeError, ValueError, IndexError, KeyError,
                  ZeroDivisionError, OverflowError, AttributeError,
                  RecursionError, AssertionError, UnicodeError)
_MX_UNEXPECTED_EXACT = frozenset(_MX_UNEXPECTED) | frozenset(
    (UnicodeEncodeError, UnicodeDecodeError, FloatingPointError,
     ArithmeticError, LookupError))


def _mx_internal(name, exc):
    return InternalError("%s failed inside the library: %s: %s"
                         % (name, type(exc).__name__, exc))


def _mx_public(method):
    """Boundary of a public method of an object that owns an organism.

    Charges the floor of one unit for being asked at all, labels the
    operation for diagnostics, and turns an unexpected builtin exception into
    InternalError. The object provides `_mx_live_organism()`, which raises
    StateError when the object can no longer be used.
    """
    name = method.__name__

    def public(self, *args, **kwargs):
        organism = self._mx_live_organism()
        with organism.operation(name):
            organism.stress(1)
            organism.persist()
            try:
                return method(self, *args, **kwargs)
            except _MX_UNEXPECTED as exc:
                if type(exc) in _MX_UNEXPECTED_EXACT:
                    raise _mx_internal(name, exc) from exc
                raise

    public.__name__ = name
    public.__qualname__ = method.__qualname__
    public.__doc__ = method.__doc__
    public.__wrapped__ = method
    return public


def _mx_task(name, function, organism, multiplier):
    """Run a standalone public function as one task with its own organism.

    The same boundary as a public method: the floor of one unit, the operation
    label, and unexpected builtin exceptions turned into InternalError.
    """
    org = _mx_organism(organism, multiplier)
    # Standalone functions hand plain values to the caller. Their scratch
    # space and construction reserves have no figure to release them later.
    with org.operation(name), org.scope():
        org.stress(1)
        org.persist()
        try:
            return function(org)
        except _MX_UNEXPECTED as exc:
            if type(exc) in _MX_UNEXPECTED_EXACT:
                raise _mx_internal(name, exc) from exc
            raise


def _mx_org(organism):
    """An internal layer's organism. Never None: a missing one is a bug."""
    if organism is None:
        raise InternalError("an organism was not passed down to an internal "
                            "layer")
    return organism
