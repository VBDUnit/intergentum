# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Where ticks go and how their labels read.

Two jobs kept apart, as matplotlib keeps them: a Locator chooses tick positions,
a Formatter turns a position into a string. Formatters are declarative here --
a name or a format string, never a callback -- because the target environment
may not have functions as values. That constraint is also where a plain-number
mode and a compact "1.2M" mode can live, which matplotlib cannot express
declaratively at all.

The default locator walks the same ladder of nice steps matplotlib walks
(1, 2, 2.5, 5, 10 times a power of ten), so an axis comes out with the round
numbers a reader expects rather than whatever the data range happened to be.
"""

from types import MappingProxyType
import math
import re
import string

from ._errors import InputError
from ._organism import _mx_org
from ._transforms import _MX_FLOAT_MAX

_MX_PARSER = string.Formatter()
_MX_DIGITS = re.compile(r"\d+")

_MX_STEPS = (1.0, 2.0, 2.5, 5.0, 10.0)


class _mx_MaxNLocator:
    """Choose at most about `count` ticks at nice round positions.

    The ladder of steps is the point: a range of 0..37 should tick at 0, 10, 20,
    30 rather than at 0, 7.4, 14.8. The step is the smallest ladder value that
    keeps the tick count at or under the target.

    Ticks are computed by index, start + i * step, never by repeated addition:
    far from zero a small step can vanish into a large value's rounding, and
    adding it would never reach the end.
    """

    __slots__ = ("count",)

    def __init__(self, count=6):
        self.count = count

    def ticks(self, lo, hi, organism):
        org = _mx_org(organism)
        org.stress(1)
        if hi < lo:
            lo, hi = hi, lo
        if hi == lo:
            hi = lo + 1.0 if abs(lo) < 1e300 else lo
        span = hi - lo
        if not math.isfinite(span) or span <= 0.0:
            return [lo] if lo == hi else [lo, hi]
        step = _mx_nice_step(span / max(self.count, 1))
        start = math.floor(lo / step) * step
        guard = step * 1e-6
        count = math.floor((hi + guard - start) / step) + 1
        if not math.isfinite(count) or count > 4 * self.count + 4:
            return [lo, hi]
        count = int(count)
        org.stress(count)
        ticks = []
        for index in range(count):
            value = start + step * index
            if value >= lo - guard:
                ticks.append(_mx_clean(value, step))
        return ticks


class _mx_LogLocator:
    """Ticks at powers of the base across the range."""

    __slots__ = ("base",)

    def __init__(self, base=10.0):
        self.base = base

    def ticks(self, lo, hi, organism):
        org = _mx_org(organism)
        org.stress(1)
        if hi < lo:
            lo, hi = hi, lo
        if hi <= 0.0:
            return [1.0, self.base]
        if lo <= 0.0:
            lo = min(hi, 1.0)
        top = math.floor(math.log(_MX_FLOAT_MAX, self.base))
        lo_exp = math.floor(math.log(lo, self.base))
        hi_exp = min(math.ceil(math.log(hi, self.base)), top)
        count = hi_exp - lo_exp + 1
        org.stress(count)
        ticks = []
        for exp in range(lo_exp, hi_exp + 1):
            value = math.pow(self.base, exp)
            if value > 0.0:
                ticks.append(value)
        return ticks


def _mx_nice_step(raw):
    """Smallest ladder step >= raw, scaled to the right power of ten."""
    if raw <= 0.0:
        return 1.0
    power = math.floor(math.log10(raw))
    base = 10.0 ** power
    for candidate in _MX_STEPS:
        if candidate * base >= raw:
            return candidate * base
    return 10.0 * base


def _mx_clean(value, step):
    """Round a tick to the step's precision so 0.30000004 prints as 0.3."""
    if step <= 0:
        return value
    decimals = max(0, -int(math.floor(math.log10(step))) + 1)
    rounded = round(value, decimals)
    if rounded == 0.0:
        return 0.0
    return rounded


# ------------------------------------------------------------- formatters

_MX_ENG_PREFIX = MappingProxyType({
    -12: "p", -9: "n", -6: "\u00b5", -3: "m", 0: "", 3: "k",
    6: "M", 9: "G", 12: "T",
})
_MX_COMPACT_SUFFIX = ((1e12, "T"), (1e9, "B"), (1e6, "M"), (1e3, "K"))


class _mx_ScalarFormatter:
    """The default: plain numbers, trailing zeros trimmed.

    Deliberately simple; the offset-and-scientific behaviour of matplotlib's
    ScalarFormatter is not reproduced, because a readable plain number beats a
    factored-out multiplier a reader may not expect.
    """

    def format(self, value, step=None):
        return _mx_trim(value)


def _mx_format(formatter, value):
    """A tick label. A position that is not a finite number has no digits to
    arrange, so every formatter writes it the same plain way."""
    if not math.isfinite(value):
        return _mx_trim(value)
    return formatter.format(value)


class _mx_StrFormatter:
    """A str.format template with an {x} field: '{x:,.0f}' -> '1,234,567'.

    The template comes from the caller, so it is checked once when the format
    is set: only plain {x} fields, no attribute or index access, no nested
    fields, and every width or precision paid for before a label is written,
    because '{x:>999999999}' asks for a gigabyte in nine characters.
    """

    __slots__ = ("template",)

    def __init__(self, template, organism):
        org = _mx_org(organism)
        org.stress(len(template) + 1)
        reserve = len(template)
        fields = 0
        try:
            pieces = list(_MX_PARSER.parse(template))
        except ValueError as exc:
            raise InputError("number format %r is not valid: %s"
                             % (_mx_short(template), exc))
        for literal, field, spec, conversion in pieces:
            if field is None:
                continue
            fields += 1
            if field != "x" or conversion is not None or "{" in spec:
                raise InputError(
                    "number format %r may only use {x} with a format spec, "
                    "like '{x:,.0f}'" % (_mx_short(template),))
            for digits in _MX_DIGITS.findall(spec):
                if len(digits) > 6:
                    org.stress(math.inf)
                width = int(digits)
                org.stress(width // 64 + 1)
                reserve += width
        if fields == 0:
            raise InputError("number format %r has no {x} field"
                             % (_mx_short(template),))
        org.charge(reserve * 2)
        try:
            template.format(x=1.5)
        except (ValueError, TypeError) as exc:
            raise InputError("number format %r is not valid: %s"
                             % (_mx_short(template), exc))
        self.template = template

    def format(self, value, step=None):
        return self.template.format(x=value)


class _mx_PercentFormatter:
    __slots__ = ("scale", "decimals")

    def __init__(self, scale=1.0, decimals=None):
        self.scale = scale
        self.decimals = decimals

    def format(self, value, step=None):
        pct = value / self.scale * 100.0
        if self.decimals is None:
            return _mx_trim(pct) + "%"
        return ("%.*f%%" % (self.decimals, pct))


class _mx_EngFormatter:
    __slots__ = ("unit",)

    def __init__(self, unit=""):
        self.unit = unit

    def format(self, value, step=None):
        if value == 0.0:
            return "0" + (self.unit if self.unit else "")
        exp = int(math.floor(math.log10(abs(value)) / 3.0) * 3.0)
        exp = max(-12, min(12, exp))
        prefix = _MX_ENG_PREFIX.get(exp, "")
        scaled = value / (10.0 ** exp)
        return _mx_trim(scaled) + (" " + prefix + self.unit
                                   if prefix or self.unit else "")


class _mx_CompactFormatter:
    """1234567 -> 1.2M. What matplotlib cannot do declaratively."""

    __slots__ = ("prefix",)

    def __init__(self, prefix=""):
        self.prefix = prefix

    def format(self, value, step=None):
        sign = "-" if value < 0 else ""
        magnitude = abs(value)
        for threshold, suffix in _MX_COMPACT_SUFFIX:
            if magnitude >= threshold:
                # one decimal is what a business reader expects: 1.2M, not
                # 1.235M -- the extra digits defeat the point of compacting
                return sign + self.prefix + _mx_compact_number(
                    magnitude / threshold) + suffix
        return sign + self.prefix + _mx_trim(magnitude)


def _mx_make_formatter(spec, organism):
    """Resolve a number_format spec into a formatter object.

    A spec is a name ('plain', 'percent', 'eng', 'compact'), a 'currency:$'
    form, or a str.format template containing '{x'. Anything else is refused
    with the list of accepted forms.
    """
    org = _mx_org(organism)
    org.stress(1)
    if spec is None or spec == "plain":
        return _mx_ScalarFormatter()
    if not isinstance(spec, str):
        raise InputError("number format must be text, not %s"
                         % (type(spec).__name__,))
    org.stress(len(spec) // 16 + 1)
    if spec == "percent":
        return _mx_PercentFormatter()
    if spec == "eng":
        return _mx_EngFormatter()
    if spec == "compact":
        return _mx_CompactFormatter()
    if spec.startswith("currency:"):
        return _mx_CompactFormatter(prefix=spec[len("currency:"):])
    if "{" in spec:
        return _mx_StrFormatter(spec, org)
    raise InputError(
        "number format %r is not recognised; use 'plain', 'percent', 'eng', "
        "'compact', 'currency:<symbol>' or a template like '{x:,.0f}'"
        % (_mx_short(spec),))


def _mx_short(text):
    return text if len(text) <= 40 else text[:37] + "..."


def _mx_compact_number(value):
    """One decimal, but no trailing .0: 1.2, 12, 1.5."""
    if not math.isfinite(value):
        return _mx_trim(value)
    if value == int(value):
        return str(int(value))
    return "%.1f" % value


def _mx_trim(value):
    """A number with trailing zeros and a bare decimal point removed."""
    if not math.isfinite(value):
        return "%g" % value
    if value == 0.0:
        return "0"
    if value == int(value) and abs(value) < 1e16:
        return str(int(value))
    text = "%.4g" % value
    return text
