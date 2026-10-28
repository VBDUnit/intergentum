# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""The library's exception family. Everything raised to a caller is one of these.

Three kinds of failure are kept apart because a caller reacts to each in a
different way:

  InputError    the arguments are wrong: a type, a shape, a value that is not a
                number. Fix the call.
  Burnout       the arguments are well formed but asking for this would cost
                more than the library is willing to spend: too much work
                (serotonin) or too much live memory at once (cortisol). Either
                the request is hostile or it is honest but unusually heavy, in
                which case a larger multiplier is the caller's lever.
  StateError    the object is no longer usable: its session has ended or the
                figure was closed.

InternalError means the library itself failed where it should not have. It
always carries the original exception as its cause and is a bug to report.

InputError also derives from ValueError, so code written against the usual
`except ValueError` keeps working.
"""


class MicroplotlibError(Exception):
    """Base of every exception the library raises."""


class InputError(MicroplotlibError, ValueError):
    """An argument is malformed: wrong type, wrong shape, not a number."""


class ColorError(InputError):
    """A colour specification that cannot be parsed."""


class ColormapError(InputError):
    """A colormap name that is unknown or deliberately not offered."""


class ProjectionError(InputError):
    """An unknown projection, or a projection used in a way it cannot serve."""


class FormulaError(InputError):
    """A formula that cannot be read or laid out."""


class LexError(FormulaError):
    """The formula text cannot be split into tokens."""


class ParseError(FormulaError):
    """The tokens do not form a formula."""


class ModelError(FormulaError):
    """A construct received content its slots do not accept."""


class LayoutError(FormulaError):
    """A construct has no layout rule, or its parts cannot be placed."""


class BoxError(FormulaError):
    """A box was built with inconsistent dimensions."""


class StretchError(FormulaError):
    """A delimiter or accent cannot be stretched to the requested size."""


class StateError(MicroplotlibError):
    """The object can no longer be used: its session ended or it was closed."""


class Burnout(MicroplotlibError):
    """The safety system refused to continue.

    `hormone` is "serotonin" (accumulated work) or "cortisol" (live memory);
    `operation` names the public call that was running, when known.
    """

    def __init__(self, hormone, operation, detail):
        self.hormone = hormone
        self.operation = operation
        self.detail = detail
        where = (" during %s" % operation) if operation else ""
        super().__init__("%s exhausted%s: %s" % (hormone, where, detail))


class SerotoninBurnout(Burnout):
    """Too much work was requested: the serotonin reserve ran out."""

    def __init__(self, operation, detail):
        super().__init__("serotonin", operation, detail)


class CortisolBurnout(Burnout):
    """Too much memory at once was requested: cortisol hit its ceiling."""

    def __init__(self, operation, detail):
        super().__init__("cortisol", operation, detail)


class InternalError(MicroplotlibError):
    """The library failed in a way it should not have. Always a bug."""
