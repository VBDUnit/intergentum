# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Turning a caller's arguments into the plain values the library works on.

Everything a public method receives passes through here first. A value of the
wrong kind becomes an InputError naming the argument, never a TypeError from
deep inside a computation. Sizes are paid for before anything is built: a
sequence costs serotonin by its length and cortisol for the list that will
hold it, both charged before the list exists, and an integer the caller chose
is gated by its bit length before any arithmetic is done with it.

`holder` is whoever keeps the converted values alive (a figure); it is told
how many bytes it now holds so the cortisol can be released when it closes.
"""

import math
from numbers import Real

from ._errors import InputError

# Live memory of one number kept in a list: the float object and the slot.
_MX_NUMBER_BYTES = 32
# Items converted between two charges when the length is not known upfront.
_MX_BATCH = 4096
# Widest integer that still converts to a float.
_MX_FLOAT_BITS = 1023
# Bits an integer argument such as a count may have before its size alone is
# suspect: two million and change covers any honest count.
_MX_COUNT_BITS = 21


def _mx_name(text):
    """A short rendering of a caller's value for an error message."""
    shown = repr(text)
    return shown if len(shown) <= 40 else shown[:37] + "..."


def _mx_length(values, organism):
    """len() of a sized collection, or None. A length too large to report is
    unbounded and exhausts the reserve at once."""
    try:
        size = len(values)
    except OverflowError:
        organism.stress(math.inf)
        return None
    except TypeError:
        return None
    except ValueError:
        raise InputError("a collection reported a negative length")
    organism.stress_magnitude(size, 24)
    return size


def _mx_number(value, name, allow_none=False):
    """One numeric value as a float. NaN and infinities are kept: they are
    honest gaps in data and the drawing skips them."""
    if value.__class__ is float:
        return value
    if isinstance(value, bool):
        return 1.0 if value else 0.0
    if isinstance(value, int):
        if abs(value).bit_length() > _MX_FLOAT_BITS:
            raise InputError("%s holds a number too large for a float" % name)
        return float(value)
    if value is None and allow_none:
        return math.nan
    if isinstance(value, Real):
        try:
            return float(value)
        except OverflowError:
            raise InputError("%s holds a number too large for a float" % name)
    raise InputError("%s must contain numbers, found %s"
                     % (name, type(value).__name__))


def _mx_items(values, name, organism, holder=None):
    """The items of a caller's collection as a list, paid for as they come.

    The declared length is only a hint for the first charge: items are taken
    in batches and every batch is paid for before it is read, so an object
    that lies about its length, or never ends, runs into its own bill instead
    of into an unpaid loop. More items than the declared length is an error.
    """
    if isinstance(values, (str, bytes)) or values is None:
        raise InputError("%s must be a sequence, not %s"
                         % (name, _mx_name(values)))
    size = _mx_length(values, organism)
    try:
        iterator = iter(values)
    except TypeError:
        raise InputError("%s must be a sequence, not %s"
                         % (name, type(values).__name__))
    out = []
    while True:
        organism.stress(_MX_BATCH)
        _mx_hold(organism, holder, _MX_BATCH * _MX_NUMBER_BYTES)
        batch = 0
        for value in iterator:
            out.append(value)
            batch += 1
            if batch == _MX_BATCH:
                break
        if size is not None and len(out) > size:
            raise InputError("%s produced more items than its length" % name)
        if batch < _MX_BATCH:
            return out


def _mx_numbers(values, name, organism, holder=None, allow_none=False):
    """A sequence of numbers as a list of floats."""
    if isinstance(values, (str, bytes)):
        raise InputError("%s must be a sequence of numbers, not text" % name)
    if isinstance(values, (int, float)) or values is None:
        raise InputError("%s must be a sequence of numbers, not %s"
                         % (name, _mx_name(values)))
    items = _mx_items(values, name, organism, holder)
    return [_mx_number(value, name, allow_none) for value in items]


def _mx_labels(values, name, organism, holder=None):
    """A sequence of labels as strings, paid for by their total length."""
    if isinstance(values, (str, bytes)) or values is None:
        raise InputError("%s must be a sequence of labels" % name)
    if _mx_length(values, organism) is None:
        raise InputError("%s must be a list or tuple of labels" % name)
    items = _mx_items(values, name, organism, holder)
    return [_mx_text(value, name, organism, holder) for value in items]


def _mx_positions(values, name, organism, holder=None):
    """Bar positions: numbers, or category labels placed at 0, 1, 2...

    Returns (positions, labels); labels is None for numeric positions.
    """
    if isinstance(values, (str, bytes)) or values is None:
        raise InputError("%s must be a sequence" % name)
    items = _mx_items(values, name, organism, holder)
    if items and all(isinstance(v, str) for v in items):
        labels = _mx_labels(items, name, organism, holder)
        return [float(i) for i in range(len(labels))], labels
    return _mx_numbers(items, name, organism, holder), None


def _mx_matrix(data, name, organism, holder=None, allow_none=False):
    """A rectangular two-dimensional array of numbers, as a list of rows."""
    if isinstance(data, (str, bytes)) or data is None:
        raise InputError("%s must be a two-dimensional array of numbers"
                         % name)
    if _mx_length(data, organism) is None:
        raise InputError("%s must be a list of rows" % name)
    out = []
    width = None
    for row in _mx_items(data, name, organism, holder):
        if isinstance(row, (str, bytes, int, float)) or row is None:
            raise InputError("%s must be a list of rows of numbers" % name)
        converted = _mx_numbers(row, name, organism, holder, allow_none)
        if width is None:
            width = len(converted)
        elif len(converted) != width:
            raise InputError(
                "%s is not rectangular: row %d has %d values, row 0 has %d"
                % (name, len(out), len(converted), width))
        out.append(converted)
    if out and not width:
        raise InputError("%s has empty rows" % name)
    return out


def _mx_real(value, name, organism, allow_none=False, finite=True):
    """One number argument as a float."""
    if value is None:
        if allow_none:
            return None
        raise InputError("%s must be a number" % name)
    if isinstance(value, (str, bytes)) or not isinstance(value, Real):
        raise InputError("%s must be a number, not %s"
                         % (name, type(value).__name__))
    organism.stress_magnitude(value, 64)
    number = _mx_number(value, name)
    if finite and not math.isfinite(number):
        raise InputError("%s must be a finite number" % name)
    return number


def _mx_count(value, name, organism, minimum=0):
    """A whole-number argument such as a bin count, paid for by its size."""
    if isinstance(value, bool) or value is None:
        raise InputError("%s must be a whole number" % name)
    if isinstance(value, float):
        if not math.isfinite(value) or value != int(value):
            raise InputError("%s must be a whole number" % name)
        value = int(value)
    if not isinstance(value, int):
        raise InputError("%s must be a whole number, not %s"
                         % (name, type(value).__name__))
    # A count is a small number by its nature; past two million its size alone
    # costs, and steeply so, before any arithmetic is done with it.
    excess = abs(value).bit_length() - _MX_COUNT_BITS
    if excess > 0:
        organism.stress(excess ** 3)
    if value < minimum:
        raise InputError("%s must be at least %d, got %d"
                         % (name, minimum, value))
    return value


def _mx_text(value, name, organism, holder=None, allow_none=False):
    """A label as a string. Numbers are written out, as matplotlib does."""
    if value is None:
        if allow_none:
            return None
        raise InputError("%s must be text" % name)
    if isinstance(value, str):
        text = value
    elif isinstance(value, bool):
        text = str(value)
    elif isinstance(value, int):
        organism.stress_magnitude(value, 64)
        if abs(value).bit_length() > 4000:
            raise InputError("%s is a number too long to write out" % name)
        text = str(value)
    elif isinstance(value, float):
        text = repr(value)
    else:
        raise InputError("%s must be text, not %s"
                         % (name, type(value).__name__))
    organism.stress(len(text) // 16 + 1)
    _mx_hold(organism, holder, len(text) * 2)
    # A label is a few words, a long one a paragraph. Past that, length is
    # strange rather than large, and its price grows with the square.
    organism.stress((len(text) // 256) ** 2)
    return text


def _mx_choice(value, name, options):
    """One of a fixed set of words."""
    if isinstance(value, str) and value in options:
        return value
    raise InputError("%s must be one of %s, not %s"
                     % (name, ", ".join(repr(o) for o in options),
                        _mx_name(value)))


def _mx_flag(value, name):
    if isinstance(value, bool):
        return value
    if value is None or value in (0, 1):
        return bool(value)
    raise InputError("%s must be True or False" % name)


def _mx_hold(organism, holder, nbytes):
    if holder is not None:
        holder._mx_hold(nbytes)
    else:
        organism.charge(nbytes)
