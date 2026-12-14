# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Core: exception hierarchy, pixel-format registry, Limits, convert.

Everything here is dependency-free (stdlib only) and has no I/O.
Design rule: sizes/strides/limits are ALWAYS derived from the format
registry via bytes_per_pixel(tag). The number "4" (bytes per pixel) is
never hardcoded anywhere.
"""

import struct
import array
from collections import namedtuple

_NATIVE_BIG_ENDIAN = array.array("H", b"\x00\x01")[0] == 1   # how array stores ints here

# --------------------------------------------------------------------------
# Exception hierarchy
# --------------------------------------------------------------------------


class ImageError(Exception):
    """Base for every error this library raises on bad/hostile input."""


class MalformedError(ImageError):
    """File structure is broken / does not match the format (incl. truncation)."""


class UnsupportedError(ImageError):
    """Valid as a concept, but this subvariant/pixel-format is not implemented."""


class LimitExceededError(ImageError):
    """A caller-provided limit (size, memory, work) was exceeded."""


class Burnout(LimitExceededError):
    """Serotonin (the vegetative work/danger reserve) is exhausted: the request
    smelled too dangerous for too long. Subclasses LimitExceededError so existing
    handlers still catch it. This is the primary defence against loops,
    combinatorial blow-ups and runaway generation."""


class CortisolOverflow(LimitExceededError):
    """The MEMORY hormone ran out -- the cortisol ceiling (the host's tolerance)
    would be crossed by an allocation. Distinguishable from serotonin burnout
    (Burnout: too much work)."""


class DecodeError(ImageError):
    """Generic decode failure, incl. actual output not matching declared meta."""


# --------------------------------------------------------------------------
# Pixel-format registry
# --------------------------------------------------------------------------
#
# Internal channel order is BGR(A). PNG/JPEG store RGB(A)/YCbCr, so decoders
# swap into BGR on the way in and encoders swap back to RGB on the way out.
#
# Each entry is a frozen dict. bytes_per_pixel is precomputed (channels*bits//8).

def _fmt(channels, bits, kind, order, byte_order="le"):
    return {
        "channels": channels,
        "bits": bits,
        "kind": kind,            # "uint" | "float"
        "order": order,          # "bgr" | "bgra"
        "byte_order": byte_order,  # for >8-bit samples
        "bytes_per_pixel": channels * (bits // 8),
    }


# The registry is a module-level constant. It is never mutated at runtime.
_REGISTRY = {
    "bgr8":    _fmt(3, 8,  "uint",  "bgr"),
    "bgra8":   _fmt(4, 8,  "uint",  "bgra"),
    "bgr16":   _fmt(3, 16, "uint",  "bgr"),
    "bgra16":  _fmt(4, 16, "uint",  "bgra"),
    "bgra32f": _fmt(4, 32, "float", "bgra"),
    "gray8":   _fmt(1, 8,  "uint",  "gray"),
    "gray16":  _fmt(1, 16, "uint",  "gray"),
    "gray32f": _fmt(1, 32, "float", "gray"),
}


def pixel_formats():
    """Return a fresh shallow copy of the registry (caller cannot mutate ours)."""
    return {tag: dict(desc) for tag, desc in _REGISTRY.items()}


def is_format(fmt):
    return isinstance(fmt, str) and fmt in _REGISTRY


def _require_format(fmt):
    if not is_format(fmt):
        raise UnsupportedError(f"unknown pixel format: {fmt!r}")
    return _REGISTRY[fmt]


def bytes_per_pixel(fmt):
    """Bytes per pixel for a registry tag. Raises UnsupportedError if unknown."""
    return _require_format(fmt)["bytes_per_pixel"]


def format_channels(fmt):
    return _require_format(fmt)["channels"]


def format_bits(fmt):
    return _require_format(fmt)["bits"]


def format_kind(fmt):
    return _require_format(fmt)["kind"]


def format_order(fmt):
    """Channel order string, e.g. 'bgra', 'bgr', 'gray'. Position of a role is
    order.index(role)."""
    return _require_format(fmt)["order"]


def has_alpha(fmt):
    return _require_format(fmt)["channels"] == 4


# Helpers used by decoders to pick / move around the registry by properties.

def find_format(channels, bits, kind="uint"):
    """Find the registry tag matching (channels, bits, kind). None if absent."""
    for tag, d in _REGISTRY.items():
        if d["channels"] == channels and d["bits"] == bits and d["kind"] == kind:
            return tag
    return None


# --------------------------------------------------------------------------
# Limits
# --------------------------------------------------------------------------
#
# Limits are an EXPLICIT, caller-owned argument. There is no hidden ceiling:
# whatever the caller sets is law ("I know what I'm doing, don't get in my way").
# DEFAULT_LIMITS is a convenience preset, not a cap. The library never silently
# min()'s against some secret maximum.

_GiB = 1024 * 1024 * 1024


class _Unlimited:
    """Explicit 'no ceiling' marker for a host limit. Passing UNLIMITED removes the
    guard ON PURPOSE and VISIBLY at the call site -- unlike None, which means 'use
    the default ceiling'. This matters for the cortisol ceiling (max_output_bytes):
    the OS-level memory measures are OFF for a library that runs in
    the host process, so the cortisol ceiling is the ONLY memory guarantee. It must
    not be droppable by an absent-minded None; dropping it has to be a word you can
    read in the code."""
    __slots__ = ()

    def __repr__(self):
        return "UNLIMITED"


UNLIMITED = _Unlimited()

# The default cortisol ceiling used when max_output_bytes is None. Single source of
# truth for "the safe default", shared by Limits and the resolver below.
_DEFAULT_OUTPUT_CEILING = _GiB            # 1 GiB: the cortisol ceiling is deliberately
                                          # cowardly; a host that needs more raises it


def resolve_output_ceiling(raw):
    """Map a raw max_output_bytes value to the effective cortisol ceiling:
        UNLIMITED  -> None  (no ceiling -- but only because it was asked for)
        None       -> the DEFAULT ceiling  (never 'no ceiling')
        a number   -> that number
    Resolved at point-of-use (not stored) so Limits.replace() can't silently
    re-enable a ceiling that was deliberately lifted."""
    if raw is UNLIMITED:
        return None
    if raw is None:
        return _DEFAULT_OUTPUT_CEILING
    return raw


class HostLimits:
    """Budgets and ceilings -- the levers of whoever CONSTRAINS. These must come
    only from the host (the caller that owns the process) and NEVER be handed to a
    script: step_budget is the serotonin budget, max_output_bytes the cortisol
    ceiling. A knob to raise your own budget, in the hands of the one whose budget
    is being limited, is not a knob -- it's an off-switch. None/UNLIMITED
    handling of max_output_bytes lives in resolve_output_ceiling."""

    __slots__ = ("max_output_bytes", "step_budget")

    def __init__(
        self,
        max_output_bytes=_GiB,            # cortisol ceiling (1 GiB); None -> default, UNLIMITED -> off
        step_budget=500_000_000,          # serotonin budget (own number, unclued from pixels)
    ):
        self.max_output_bytes = max_output_bytes
        self.step_budget = step_budget

    def replace(self, **kw):
        cur = {n: getattr(self, n) for n in self.__slots__}
        cur.update(kw)
        return HostLimits(**cur)

    def __repr__(self):
        inner = ", ".join(f"{n}={getattr(self, n)!r}" for n in self.__slots__)
        return f"HostLimits({inner})"


class DecodeOptions:
    """Behaviour -- what a script is allowed to CHOOSE. None of these can widen a
    budget or lift a ceiling, so they are safe to expose to script code: strictness,
    CRC verification, repair tolerance, inflate slack."""

    __slots__ = ("verify_crc", "strict", "inflate_slack", "repair_tolerance")

    def __init__(self, verify_crc=True, strict=False, inflate_slack=4096,
                 repair_tolerance=0.2):
        self.verify_crc = verify_crc
        self.strict = strict
        self.inflate_slack = inflate_slack
        self.repair_tolerance = repair_tolerance

    def replace(self, **kw):
        cur = {n: getattr(self, n) for n in self.__slots__}
        cur.update(kw)
        return DecodeOptions(**cur)

    def __repr__(self):
        inner = ", ".join(f"{n}={getattr(self, n)!r}" for n in self.__slots__)
        return f"DecodeOptions({inner})"


# Field-name sets so a FACADE builder can mechanically red-error any attempt to
# expose a hormonal (host) budget as a script-visible argument (the structure
# makes that check possible; the check itself lives in the facade).
HOST_LIMIT_FIELDS = frozenset(HostLimits.__slots__)
DECODE_OPTION_FIELDS = frozenset(DecodeOptions.__slots__)


def is_host_only(field_name):
    """True if field_name is a host budget/ceiling that must NOT be exposed to a
    script. A facade that finds one among its script-visible params should RAISE."""
    return field_name in HOST_LIMIT_FIELDS


class Limits:
    """Backwards-compatible COMPOSITE of HostLimits + DecodeOptions. Kept so existing
    code that reads `limits.step_budget` / `limits.strict` or constructs
    `Limits(step_budget=..., strict=...)` keeps working unchanged; new code that
    wants the separation reads `.host` / `.options` (or builds those directly).

    Chosen over a hard break because the split exists to make host/script separation
    POSSIBLE for the facade, not to force a library-wide rewrite: the flat surface
    stays, the structured surface is added underneath."""

    __slots__ = ("host", "options")

    def __init__(self, **kw):
        unknown = set(kw) - HOST_LIMIT_FIELDS - DECODE_OPTION_FIELDS
        if unknown:
            raise TypeError("Limits got unknown field(s): %s"
                            % ", ".join(sorted(unknown)))
        host_kw = {k: v for k, v in kw.items() if k in HOST_LIMIT_FIELDS}
        opt_kw = {k: v for k, v in kw.items() if k in DECODE_OPTION_FIELDS}
        self.host = HostLimits(**host_kw)
        self.options = DecodeOptions(**opt_kw)

    @classmethod
    def of(cls, host, options):
        """Compose from an existing HostLimits + DecodeOptions."""
        obj = cls.__new__(cls)
        obj.host = host
        obj.options = options
        return obj

    def __getattr__(self, name):
        # Only called when normal lookup fails (i.e. not 'host'/'options'): delegate
        # the flat field surface to the two sub-objects. 'host'/'options' unset during
        # __init__ land here with name not in either set -> clean AttributeError.
        if name in HOST_LIMIT_FIELDS:
            return getattr(self.host, name)
        if name in DECODE_OPTION_FIELDS:
            return getattr(self.options, name)
        raise AttributeError(name)

    def replace(self, **kw):
        cur = {n: getattr(self.host, n) for n in HostLimits.__slots__}
        cur.update({n: getattr(self.options, n) for n in DecodeOptions.__slots__})
        cur.update(kw)
        return Limits(**cur)

    def __repr__(self):
        return f"Limits.of({self.host!r}, {self.options!r})"


# A module-level convenience preset: the default levers.
DEFAULT = Limits()


# --------------------------------------------------------------------------
# Limit-checking helpers (used by every decoder before allocation)
# --------------------------------------------------------------------------
#
# The cardinal rule: allocate only AFTER the cortisol check, and the
# amount is in BYTES via bytes_per_pixel of the native format -- never pixels*4.


def _le(value, cap):
    """True if value is within cap (None cap == unbounded)."""
    return cap is None or value <= cap


def check_geometry(width, height, limits):
    """Validate declared width/height (positive) -> pixel count. No allocation and
    no size ceiling: a huge declared size is FEARED by the decoder (declared_fear)
    and its buffer is cortisol before it exists."""
    if width <= 0 or height <= 0:
        raise MalformedError(f"non-positive dimensions {width}x{height}")
    return width * height


# Frames of one animation (GIF / APNG). Typical: tens to hundreds; a heavy honest
# one is a ten-minute screen capture at 15 fps, ~10k frames -> x10. Past it the
# frame count is feared (strangeness); a flood of tiny frames burns out.
ANIM_FRAME_POINT = 100_000
# Live size of one decoded frame's Python objects (its record while parsing, the
# Frame, its meta), rounded toward danger. Charged to cortisol with the pixels, so
# a million 1x1 frames weigh what they really weigh, not four bytes each.
FRAME_OBJECT_BYTES = 1024


def output_bytes(width, height, fmt):
    """Exact output buffer size in bytes for (w,h,fmt). Via registry, no hardcode."""
    return width * height * bytes_per_pixel(fmt)


def check_output_bytes(width, height, fmt, limits):
    """Cortisol for a pixel buffer. Must pass BEFORE allocating it."""
    nbytes = output_bytes(width, height, fmt)
    cap = resolve_output_ceiling(limits.max_output_bytes)
    if not _le(nbytes, cap):
        raise CortisolOverflow(
            f"output buffer {nbytes} bytes (={width}x{height} {fmt}) "
            f"exceeds max_output_bytes={cap}"
        )
    return nbytes


def charge_transform(org, width, height, fmt, px_divisor=4096):
    """Shared vegetative charge for a whole-image transform that sweeps every
    pixel once (tone LUT, rotate/flip, convert, threshold).

    - Serotonin: ONE coarse up-front charge for the sweep. The pixel is <<1 (we
      divide the pixel count) because these are cheap C-level passes (bytes.
      translate etc.); an honest large image must NOT burn out on time (fear
      must not add to the slowness). stress() already floors at 1 and adds the
      sensitisation surcharge, so a runaway CALLER (a flood of ops) still dies on
      frequency + persistence.
    - Cortisol: the output buffer (plus one transient copy of its size -- the
      measured peak is ~2x the output) is charged BEFORE it is allocated. For cheap
      ops this is the PRIMARY guard -- a memory bomb (gigapixels) trips here long
      before serotonin.

    Charged once, up front, before the work. `px_divisor` is the
    per-op cost knob: big for cheap sweeps; for heavy ops (convolution) charge
    stress(1 + w*h) directly instead.
    """
    org = armed(org)   # never a free public op
    if width < 0 or height < 0:
        raise MalformedError("charge_transform: negative dimensions")
    org.stress(1 + (width * height) // px_divisor)
    # rounded toward danger: the output buffer AND one transient working copy
    # of its size (measured: the sweep peaks at ~2x the output).
    org.charge(2 * output_bytes(width, height, fmt))


def charge_layer(org, width, height, fmt, px_divisor=4096):
    """Per-layer self-charge (each layer charges itself, not trusting
    the caller). Returns the organism to use.

    - `org is None` (byte-fn called DIRECTLY, no wrapper protected us): make a
      fresh organism and charge it FULL (serotonin + cortisol) -- we are the only
      guard on this path.
    - `org` given (threaded down from the wrapper, one organism): charge
      SEROTONIN ONLY -- overlap insurance if the wrapper's charge is ever broken.
      Do NOT re-charge cortisol on the SAME organism: the memory peak was already
      accounted once at the common point, and double-charging one organism would
      misreport the live-bytes peak.
    """
    if org is None:
        org = Homeostasis(Limits())
        charge_transform(org, width, height, fmt, px_divisor)
    else:
        if width >= 0 and height >= 0:
            org.stress(1 + (width * height) // px_divisor)
        else:
            org.stress(1)
    return org


# probe-dict keys that describe the whole container (vs the individual frame)
_CONTAINER_KEYS = ("trailing_bytes", "declared_pixels", "native_output_bytes",
                   "repaired", "repair_notes")
# probe-dict keys that become structured FrameMeta fields (not duplicated)
_STRUCTURED_KEYS = ("width", "height", "native_format", "format")


def _split_details(pd):
    """Split a raw probe dict into (container-level, frame-level) detail dicts."""
    container = {k: pd[k] for k in _CONTAINER_KEYS if k in pd}
    frame = {k: v for k, v in pd.items() if k not in _STRUCTURED_KEYS}
    return container, frame


def _frame_from_raw(w, h, pf, buf, pd, duration_ms=-1):
    _, fdet = _split_details(pd)
    return make_frame(w, h, pf, buf, duration_ms=duration_ms, format_details=fdet)


class Decoder:
    """Base for format decoders. A class per format is
    a namespace: internal helpers become methods and can never collide across
    formats in the flat single-file build. Subclasses set `fmt` and implement
    sniff / probe / decode_raw. Dispatch is by the _DECODERS registry.

    Contract:
      classmethod sniff(cls, data) -> bool      (signature only, cheap, no deep parse)
      probe(self, data, limits)    -> dict       (keys like probe_png)
      decode_raw(self, data, limits, want_format, org, scale, gamma)
                                   -> (w, h, pixel_format, bytes)
      decode(self, ...)            -> Animation   (default builds a still; multi-frame
                                                  formats like GIF/APNG override it)
    Shared vegetative checks (declared_fear / check_output_bytes) live in the
    subclasses' decode_raw so every decoder arms itself the same way."""

    fmt = None
    supports_scale_gamma = False               # only JPEG reads scale/gamma

    @classmethod
    def sniff(cls, data):
        raise NotImplementedError

    @classmethod
    def sniff_with(cls, data, org):
        """Registry routing with the task's organism. Signature checks read a few
        leading bytes and ignore it; a sniff that walks the input overrides this."""
        return cls.sniff(data)

    def probe(self, data, limits, org):
        raise NotImplementedError

    def decode_raw(self, data, limits, want_format, org, scale=1, gamma="off"):
        raise NotImplementedError

    def decode(self, data, limits, want_format, org, scale=1, gamma="off"):
        """Default: decode a single still frame into a one-frame Animation."""
        if not self.supports_scale_gamma and (scale != 1 or gamma != "off"):
            raise UnsupportedError("scale/gamma are only supported for JPEG")
        w, h, pf, buf = self.decode_raw(data, limits, want_format, org, scale, gamma)
        pd = self.probe(data, limits, org)
        frame = _frame_from_raw(w, h, pf, buf, pd)
        container, _ = _split_details(pd)
        return still_animation(frame, source_format=self.fmt, format_details=container)

    def probe_dict(self, data, limits, org=None):
        """Raw probe dict for the _probe_dict dispatch. Stills reuse probe();
        multi-frame formats override to flatten their AnimMeta into one dict."""
        org = armed(org, limits)   # never a free public op
        return self.probe(data, limits, org)

    @staticmethod
    def _flatten_anim_meta(am, fmt):
        """Flatten an AnimMeta (multi-frame probe) into a single raw dict."""
        fm = am.frame_metas[0]
        d = dict(fm.format_details)
        d.update(am.format_details)
        d["width"] = am.width
        d["height"] = am.height
        d["native_format"] = fm.pixel_format
        d["format"] = fmt
        d["frame_count"] = am.frame_count
        return d


class Encoder:
    """Base for format encoders (symmetric to Decoder). Subclasses set `fmt` and
    implement encode(image, limits, **opts) -> bytes. Dispatch is by the
    _ENCODERS registry keyed on the target format string."""

    fmt = None

    def encode(self, image, limits, **opts):
        raise NotImplementedError


# --------------------------------------------------------------------------
# Homeostasis: one unified tick (serotonin) + memory (cortisol) budget
# --------------------------------------------------------------------------
#
# One instance per decode of ONE image; it flows through every phase and every
# frame. It is one budget that is hard to bypass BY CONSTRUCTION: the charged
# allocators are the only way
# to obtain a large buffer, so "forgetting a gate" (the root cause of the GIF
# frame-size bomb) becomes structurally hard rather than a matter of discipline.
#
#   serotonin  - the tick budget. Starts high, every bit of work spends some,
#                goes below zero => LimitExceededError. Monotonic downward.
#   stress()   - the act of spending ticks (the hot, cheap operation).
#   cortisol   - LIVE bytes we have charged. Rises on charge(), falls on release().
#                We bound the PEAK of simultaneously-live memory (that is what
#                causes OOM), never the sum-over-time.
#
# Serotonin is ONLY ever charged (>= 1 per operation, even a no-op). It is
# assigned in exactly one place -- birth of the organism -- and never rewritten,
# lowered to an "expected" value, or returned. The cortisol ceiling is the host's
# tolerance, fixed at birth (x multiplier); no decoder tightens or restores it.
#
# Decoders defend so: right after the header is parsed and BEFORE anything the
# header declared is allocated, they charge serotonin for the DECLARED size (floor
# 1, bit-gate, coarse bulk, and a steep "strangeness" term past the format's
# derived point -- see declared_fear()), then charge cortisol for the buffer. A lie
# in the header therefore kills the organism on the advance, before it becomes
# memory. There is no size ceiling on top of that.

# Tuning constants (deliberately generous; we catch 10x-100x anomalies, not
# byte-exact accounting).
INT_COST = 32                  # bytes charged per Python int kept in a list

# Vegetative tuning (EXAMPLES, derived by methodology, not law -- see
# VEGETATIVE_SECURITY.md). All deliberately generous: honest work never feels
# them, only anomalies do.
#
# Sensitisation: every stress() call bumps an operation counter; past a high
# threshold each further call costs a super-shallow exponential surcharge.
# Honest op-counts (decode ~<1e6 charges even on huge images; honest draw
# ~<1e6) stay far below the threshold, so they pay nothing extra. A runaway
# loop reaching ~1e9 ops burns out. Computed strictly on float (O(1)); NEVER on
# Decimal/bignum (the surcharge must not itself become the bomb).
_SENSITIZE_THRESHOLD = 10_000_000      # ~10x the worst honest op-count
_SENSITIZE_BASE = 1.00000005           # asleep to ~1e8 ops, annihilates by ~1e9
# Nesting: descending one level costs base**depth, charged BEFORE expanding the
# child. Honest nesting (tens of levels) is pennies; a reference cycle / bottom-
# less nesting burns out around ~100-115 levels (well before Python's stack
# wall), emergently -- no explicit cycle check needed.
_NEST_BASE = 1.2                       # ~Typhon's 6/5 calibration
# Bit-gate: charge for the bit-width of a big integer BEFORE doing arithmetic on
# it, so multiplying/parsing attacker-huge numbers dies on the estimate.
_BITGATE_KEEP = 16                     # bits left free before it bites


class Homeostasis:
    __slots__ = ("serotonin", "cortisol", "cortisol_peak",
                 "_cort_cap", "_scopes",
                 "repaired", "repair_notes", "_op_num", "_depth", "_totals")

    def __init__(self, limits):
        # the serotonin reserve; None only when the host asked for no reserve at all
        self.serotonin = limits.step_budget
        # absolute memory ceiling. None -> default (never "no ceiling"); the only
        # way to _cort_cap = None (no cap) is the explicit UNLIMITED sentinel.
        self._cort_cap = resolve_output_ceiling(limits.max_output_bytes)
        self.cortisol = 0
        self.cortisol_peak = 0
        self._scopes = []
        self._op_num = 0               # sensitisation counter (per stress call)
        self._depth = 0                # shared nesting depth (structure + refs)
        self._totals = {}              # per-task running magnitudes (fear_total)
        self.repaired = False          # did we tolerate damage rather than reject?
        self.repair_notes = []         # human-readable list of what we patched

    def note_repair(self, reason):
        """Record that decoding survived damage by repairing it (and continued)
        instead of raising. Surfaced to the caller so a repaired image can be
        treated with suspicion -- it is NOT a clean source."""
        self.repaired = True
        if reason not in self.repair_notes:
            self.repair_notes.append(reason)

    # ---- ticks (serotonin) -------------------------------------------------
    def stress(self, n=1):
        """Spend danger. Two separate subtract-then-check steps (never summed):
        (1) the danger itself, floored at 1 (even a no-op costs 1 -- the tax on
        frequency); (2) the sensitisation surcharge from the operation counter.
        Refuses a negative charge (the last wall against a forgotten clamp -- a
        silently-swallowed negative would let an attacker PUMP serotonin)."""
        s = self.serotonin
        if s is None:
            return
        if n < 0:
            raise ValueError("stress charged a negative value (forgotten clamp?)")
        # (1) danger component, floor-of-1, check. Burnout at <= 0 (consistent with the design
        # with Typhon's `remaining <= 0`: after a successful deduction the remainder
        # is strictly > 0), so the last tick still burns on the next op.
        s -= n if n > 1 else 1
        if s <= 0:
            self.serotonin = s
            raise Burnout("serotonin depleted")
        # (2) sensitisation, a SEPARATE subtract+check (not summed with (1))
        op = self._op_num
        self._op_num = op + 1
        k = op - _SENSITIZE_THRESHOLD
        if k > 0:
            extra = pow(_SENSITIZE_BASE, float(k)) - 1.0   # float, O(1)
            if not (extra < s):        # extra >= remaining, or inf/nan -> burn out
                # charge what kills (everything left + 1) -- a SUBTRACTION, never an
                # assignment; int(inf) is never formed.
                s -= s + 1
                self.serotonin = s
                raise Burnout("serotonin burned out (sensitisation)")
            s -= int(extra)
        self.serotonin = s

    # Convenience alias: a "step" of work is a unit of stress. Shared decode
    # helpers spell their per-unit charge `.spend(1)`; it is exactly stress(1).
    def spend(self, n=1):
        return self.stress(n)

    def bit_gate(self, x, keep=_BITGATE_KEEP):
        """Charge for the bit-width of a big integer BEFORE doing arithmetic on
        it, so that multiplying/parsing attacker-huge numbers dies on the cheap
        estimate (bit_length is O(1)) instead of hanging on the real operation.
        Excess bits are squared."""
        b = x.bit_length() - keep
        if b > 0:
            self.stress(b * b)

    def fear_total(self, kind, amount, point):
        """Fear a magnitude summed over the WHOLE task (persistence past a point).
        For work that arrives in many pieces each below its own point -- a font
        whose every glyph is just under the per-glyph point: no single piece is
        strange, the sum is. The running total is only an input of strangeness
        (like the nesting depth is of the depth exponent): it charges, never
        refuses, never returns anything."""
        if amount < 0:
            raise ValueError("fear_total of a negative amount (forgotten clamp?)")
        t = self._totals.get(kind, 0) + amount
        self._totals[kind] = t
        self.strangeness(t, point)

    def strangeness(self, value, point):
        """Fear of a magnitude that is past its NORMAL range (the point P is the
        heavy-honest value x 10, derived per place). Only charges -- never compares
        against a limit, never refuses on its own. The point is where the
        bite STARTS, not where the free ride ends just before death:
          x = value/P - 1;  below P: nothing (these charges sit on frequent calls --
          coordinates, sizes -- so the normal range must stay free);
          from P on: 1e7 * 100**x  (float, O(1), overflow-guarded):
          P: ~1e7 (a noticeable bite, ~2% of the default budget), 1.5P: ~1e8,
          2P: ~1e9 -> dead. The organism dies because the charge drains it, not
          because of an if."""
        s = self.serotonin
        if s is None:
            return
        # never form a float from an attacker-sized int (OverflowError)
        if isinstance(value, int):
            vf = float(value) if value.bit_length() <= 1000 else float("inf")
        else:
            vf = float(value)
        x = vf / float(point) - 1.0
        if not (x <= 0.0):                        # past the point, or NaN -> fear
            # float pow RAISES past ~1e308 instead of giving inf
            e = 1e7 * pow(100.0, x) if x < 140.0 else float("inf")   # NaN stays NaN
            if not (e < s):                       # >= remaining, or inf -> all of it
                self.stress(s if s > 0 else 1)    # an already-dead organism: any charge
                                                  # burns it (never a negative stress)
            else:
                self.stress(int(e))

    def numeral_tax(self, length, keep=24, floor=True):
        """A number arriving as TEXT pays for its length BEFORE it is
        converted. `keep` comes from the MEANING of the field (a pixel size ~9
        digits, a byte 3-4, a float literal ~24): past it the tax is the square of
        the excess, so a megabyte-long literal dies here instead of being refused by
        a wall (or silently eaten by int()/float()). Rule 3: the floor and the
        excess are separate charges, each checked. `floor=False` for a streamed
        value whose scan is already charged coarsely."""
        if floor:
            self.stress(1)
        k = length - keep
        if k > 0:
            self.stress(k * k)

    # Points for numbers a CALLER passes into drawing/text (the long-number
    # attack hits public API parameters). Only fear, never a refusal of their own.
    _COORD_POINT = 100_000_000   # coordinates/sizes of shapes: heavy honest ~1e5 px (a map
                                 # drawn past the canvas edge), taken generously x1000
    _TEXT_SIZE_POINT = 10_000    # font size px: honest 8-200, heavy ~1000 (a poster) x10
    _GRID_POINT = 500            # collage cols/rows: honest <= 20, heavy ~50, x10

    def _fear_values(self, values, point):
        for v in values:
            if v is not None:                    # None = "use the default"
                self.strangeness(abs(v), point)  # abs: a huge negative is as absurd;
                                                 # NaN/inf/giant ints die, no float() first

    def fear_coords(self, *values):
        """Fear caller-given shape coordinates/sizes BEFORE any float arithmetic."""
        self._fear_values(values, self._COORD_POINT)

    def fear_text_size(self, *values):
        """Fear a caller-given font size BEFORE any float arithmetic."""
        self._fear_values(values, self._TEXT_SIZE_POINT)

    def fear_grid(self, *values):
        """Fear caller-given grid counts (collage cols/rows)."""
        self._fear_values(values, self._GRID_POINT)

    def fear_sides(self, width, height):
        """Bits of the width ->
        bits of the height -> the width itself -> the height itself; each a separate
        charge with its own check. Only after this may width*height be computed: a
        side huge in bits dies on its bit-gate, a side huge in value dies on its own
        charge -- before any multiply. (Sides are clamped at 0 for the charge: a
        stress is never negative; non-positive sizes are junk, rejected by
        the caller's integrity checks.)"""
        self.bit_gate(width)
        self.bit_gate(height)
        self.stress(width if width > 0 else 0)
        self.stress(height if height > 0 else 0)

    def declared_fear(self, width, height, point):
        """Fear what the header DECLARED, in advance, before any of it is
        allocated. Separate charge-then-check steps (never summed): floor 1
        -> the sides (fear_sides: bits, bits, width, height) -> only then the product:
        coarse bulk 1 + px//64 (a pixel << 1) -> strangeness of the pixel count
        past the format's point P."""
        self.stress(1)
        self.fear_sides(width, height)
        pixels = width * height                 # safe now: both sides already feared
        self.stress(1 + (pixels if pixels > 0 else 0) // 64)
        self.strangeness(pixels, point)

    def descend(self):
        """`with h.descend():` -- enter one nesting level. Charges base**depth
        BEFORE the child is expanded, so reference cycles and bottomless nesting
        burn out emergently (no explicit cycle check). The caller separately
        charges for the SIZE of the expanded child after this."""
        return _Descent(self)

    def _charge_nesting(self):
        s = self.serotonin
        if s is None:
            return
        cost = pow(_NEST_BASE, float(self._depth))     # float, O(1)
        if not (cost < s):             # cost >= remaining, or inf -> burn out
            # charge everything left through stress() (a subtraction) -- no
            # direct write to serotonin outside birth/stress, and no int(inf).
            try:
                self.stress(s if s > 0 else 1)   # never a negative stress
            except Burnout:
                raise Burnout("serotonin burned out (nesting depth)") from None
        self.stress(int(cost))

    # ---- memory (cortisol) -------------------------------------------------
    def charge(self, n):
        """Account n live bytes BEFORE allocating them; raise if over the cap."""
        c = self.cortisol + n
        cap = self._cort_cap
        if cap is not None and c > cap:
            raise CortisolOverflow(
                f"cortisol {c} bytes exceeds memory budget {cap}")
        self.cortisol = c
        if c > self.cortisol_peak:
            self.cortisol_peak = c
        if self._scopes:
            self._scopes[-1] += n

    def release(self, n):
        """Free n previously-charged bytes (the live level falls). Clamped at
        zero: cortisol is the peak of LIVE memory and can never be negative.
        Without the clamp a double release (or a release with no matching
        charge) drives it below zero, and the NEXT charge then starts with slack
        -- a memory bomb that should hit the ceiling slips under it (only
        serotonin is one-way; cortisol still floors at 0). Harmless while the
        organism lived one call and died with the negative; under a SHARED organism
        the negative survives the call and poisons the next operation's ceiling."""
        c = self.cortisol - n
        self.cortisol = c if c > 0 else 0
        if self._scopes:
            s = self._scopes[-1] - n
            self._scopes[-1] = s if s > 0 else 0

    # ---- charged allocators (the ONLY sanctioned way to get a buffer) ------
    def alloc_bytes(self, n):
        self.charge(n)
        return bytearray(n)

    def alloc_ints32(self, n):
        import array as _a
        self.charge(n * 4)
        return _a.array("i", bytes(4 * n))

    def alloc_uint16(self, n):
        import array as _a
        self.charge(n * 2)
        return _a.array("H", bytes(2 * n))

    def alloc_intlist(self, n, fill=0):
        self.charge(n * INT_COST)
        return [fill] * n

    # ---- scope: auto-release everything charged within ---------------------
    def scope(self):
        """`with h.scope():` releases, on exit, whatever was charged inside it.
        Used for per-frame buffers so the live level returns to baseline between
        frames and the PEAK is bounded by one frame, not the sum of all frames."""
        return _CortisolScope(self)

    # ---- phase gates -------------------------------------------------------
    def require_geometry(self, width, height, fmt):
        """Positive sides, and the buffer they make against the cortisol ceiling.
        Run BEFORE any allocation that depends on these dimensions."""
        if width <= 0 or height <= 0:
            raise MalformedError(f"non-positive dimensions {width}x{height}")
        pixels = width * height
        nbytes = pixels * bytes_per_pixel(fmt)
        if self._cort_cap is not None and nbytes > self._cort_cap:
            raise CortisolOverflow(
                f"output {nbytes} bytes ({width}x{height} {fmt}) "
                f"exceeds memory budget {self._cort_cap}")
        return pixels


class EnvHomeostasis(Homeostasis):
    """The organism of a LIBRARY-OWNED process on the shared environment -- today:
    indexing the system font folders (and probing each font file in them): an
    organism accompanies a PROCESS. The font index is a shared object that outlives
    every caller's task; building it is not the caller's task, so a junk file somebody
    dropped into ~/.fonts must not kill the caller's drawing -- it kills the probe of
    that one file (the file is skipped), or at worst the index build (system fonts are
    then unavailable and fall back to the built-ins). The caller still pays its toll
    (a tick per call, a tick per file indexed on its behalf). A separate type so the
    one-organism-per-task check can tell this legitimate birth from a forgotten
    thread-through."""
    __slots__ = ()


def armed(org, limits=None):
    """A PUBLIC operation is never free. If the caller handed an organism,
    that one is used (shared budget); otherwise the operation is born with its own,
    right here at the entry, and threads it down. There is no organism-less path."""
    if org is not None:
        return org
    return Homeostasis(limits if limits is not None else DEFAULT)


def need_organism(org, where):
    """An INTERNAL working layer must be handed the task's organism. Forgetting
    to thread it is a loud TypeError, never a silent free run (arming a fresh
    organism here would make the check unreachable: a forgotten thread-through
    would run on its own budget)."""
    if org is None:
        raise TypeError(f"{where}: internal operation called without an organism "
                        f"(the task's Homeostasis must be threaded through)")
    return org


class _CortisolScope:
    __slots__ = ("h",)

    def __init__(self, h):
        self.h = h

    def __enter__(self):
        self.h._scopes.append(0)
        return self.h

    def __exit__(self, *exc):
        # release whatever is still outstanding (charged minus already-released),
        # floored at 0 like release() -- a double-counted release inside the scope
        # must not drive the shared organism's cortisol negative on exit.
        # The outstanding amount goes down through release() -- the ONE path by
        # which cortisol falls, so an organism a caller substitutes (a facade
        # keeping one ledger for a whole run) sees every byte come back, not only
        # the explicit releases. release() floors at 0 and also lowers the CURRENT
        # scope's counter, so it runs while this scope is still on top of the stack
        # (after pop() it would wrongly debit the enclosing scope -> an outer leak).
        charged = self.h._scopes[-1]
        if charged > 0:
            self.h.release(charged)
        self.h._scopes.pop()
        # scope releases CORTISOL only (live memory falls). Serotonin is never
        # returned by anything, and the cortisol ceiling is never
        # touched here -- it is the host's tolerance, fixed at birth.
        return False


class _Descent:
    """One nesting level: bump shared depth and charge base**depth BEFORE the
    child is expanded; restore depth on exit. Cycles/bottomless nesting burn out
    emergently via the exponent."""
    __slots__ = ("h",)

    def __init__(self, h):
        self.h = h

    def __enter__(self):
        self.h._depth += 1
        try:
            self.h._charge_nesting()
        except BaseException:
            # __exit__ is never invoked when entering the scope fails.
            self.h._depth -= 1
            raise
        return self.h

    def __exit__(self, *exc):
        self.h._depth -= 1
        return False


# --------------------------------------------------------------------------
# Buffer / data sanity (never trust meta, verify fact)
# --------------------------------------------------------------------------


def validate_buffer(width, height, fmt, data):
    """Ensure len(data) matches width*height*bytes_per_pixel exactly.

    Used by encode_png and convert: pixel_format must match the data.
    """
    expected = output_bytes(width, height, fmt)
    actual = len(data)
    if actual != expected:
        raise DecodeError(
            f"buffer length {actual} != expected {expected} "
            f"for {width}x{height} {fmt}"
        )


# --------------------------------------------------------------------------
# Format conversion
# --------------------------------------------------------------------------
#
# convert(img, target_format) -> (w, h, target_format, data)
# img is the 4-tuple (w, h, pixel_format, data).
#
# Operations:
#   * add/remove alpha  (bgr<->bgra at same bits)
#   * bit depth 8<->16  (8->16 via *257 lossless; 16->8 via >>8, exact inverse)
#   * int<->float for bgra32f (uint normalize 0..1 and back with clamp)
# Internal order is always BGR(A); no cross-order permutation needed here.

def _has_format(channels, bits, kind):
    return find_format(channels, bits, kind) is not None


def _convert_raw(img, target_format, org=None):
    need_organism(org, "_convert_raw")   # internal layer, organism must be threaded
    if not (isinstance(img, tuple) and len(img) == 4):
        raise DecodeError("convert: img must be a 4-tuple (w,h,fmt,data)")
    w, h, src_fmt, data = img
    src = _require_format(src_fmt)
    dst = _require_format(target_format)
    validate_buffer(w, h, src_fmt, data)
    # layer self-charges. Cortisol on whichever format is heavier
    # (src stays live while dst is built), so widening (gray8->bgra8) is honest.
    _heavy = target_format if bytes_per_pixel(target_format) >= bytes_per_pixel(src_fmt) else src_fmt
    charge_layer(org, w, h, _heavy)

    if src_fmt == target_format:
        # Return a copy to keep convert's output independently owned.
        return (w, h, target_format, bytearray(data))

    # Strategy: normalize source to a canonical working representation, then
    # emit the target. To keep it simple and correct we route through explicit
    # pairwise steps rather than a universal intermediate, because float vs uint
    # and 8 vs 16 each need specific handling.

    # Step 1: bring channel count to match target (add/drop alpha) at SOURCE depth;
    # Step 2: bring sample type / bit depth to target. When the format in between
    # does not exist (gray32f -> bgr8 would pass through a 3-channel float, which
    # the registry has not), the two steps run the other way round.
    if _has_format(dst["channels"], src["bits"], src["kind"]):
        data, src_fmt, src = _match_channels(w, h, src_fmt, src, data, dst)
        data, src_fmt, src = _match_sampletype(w, h, src_fmt, src, data, dst, target_format)
    else:
        mid = find_format(src["channels"], dst["bits"], dst["kind"])
        data, src_fmt, src = _match_sampletype(w, h, src_fmt, src, data,
                                               _require_format(mid), mid)
        data, src_fmt, src = _match_channels(w, h, src_fmt, src, data, dst)

    if src_fmt != target_format:
        # Should not happen if registry is consistent; guard anyway.
        raise UnsupportedError(f"convert {img[2]} -> {target_format} not supported")
    return (w, h, target_format, data)


def _ensure_format(img, target_format, org):
    """Guarantee an image is in ``target_format``. Returns the image unchanged
    (same object, no copy) when it already matches, otherwise the converted copy.
    Single source of truth so call sites never re-implement 'convert if needed'.
    ``img`` is a (w, h, fmt, data) tuple."""
    if img[2] == target_format:
        return img
    return _convert_raw(img, target_format, org)


def _match_channels(w, h, src_fmt, src, data, dst):
    """Add or drop alpha so channel count equals dst's, staying at src depth/kind."""
    if src["channels"] == dst["channels"]:
        return data, src_fmt, src
    target_tag = find_format(dst["channels"], src["bits"], src["kind"])
    if target_tag is None:
        raise UnsupportedError(
            f"no registry format with {dst['channels']}ch/{src['bits']}b/{src['kind']}"
        )
    tdesc = _require_format(target_tag)
    if src["channels"] == 1:               # grey -> colour: replicate
        out = _gray_to_color(data, src, tdesc)
    elif tdesc["channels"] == 1:           # colour -> grey: Rec.601 luminance
        out = _color_to_gray(data, src, tdesc)
    else:                                  # colour <-> colour: add/drop alpha
        out = _convert_channels(data, src, tdesc)
    return out, target_tag, tdesc


def _convert_channels(data, src, dst):
    """Pixel-wise add/remove alpha. src and dst share bits & kind."""
    bits = src["bits"]
    kind = src["kind"]
    sc = src["channels"]
    dc = dst["channels"]
    n = len(data)
    if kind == "float":
        return _convert_channels_f32(data, sc, dc)
    # uint path: sample size in bytes
    ss = bits // 8
    px = n // (sc * ss)
    out = bytearray(px * dc * ss)
    # alpha fill value: max for the depth
    if dc > sc:  # adding alpha
        amax = (1 << bits) - 1
        a_bytes = amax.to_bytes(ss, "little")
        color_bytes = sc * ss  # bytes of color channels to copy
        for i in range(px):
            si = i * sc * ss
            di = i * dc * ss
            out[di:di + color_bytes] = data[si:si + color_bytes]
            out[di + color_bytes:di + color_bytes + ss] = a_bytes
    else:  # dropping alpha
        color_bytes = dc * ss
        for i in range(px):
            si = i * sc * ss
            di = i * dc * ss
            out[di:di + color_bytes] = data[si:si + color_bytes]
    return out


def _convert_channels_f32(data, sc, dc):
    import array as _array
    src = le_load("f", data)
    px = len(src) // sc
    out = _array.array("f", [0.0]) * (px * dc)
    if dc > sc:  # add alpha = 1.0
        for i in range(px):
            si = i * sc
            di = i * dc
            for c in range(sc):
                out[di + c] = src[si + c]
            out[di + sc] = 1.0
    else:        # drop alpha
        for i in range(px):
            si = i * sc
            di = i * dc
            for c in range(dc):
                out[di + c] = src[si + c]
    return bytearray(le_dump(out))


def _gray_to_color(data, src, dst):
    """Replicate a 1-channel grey buffer into dst's colour channels (B=G=R=grey),
    alpha = opaque if dst carries it. src and dst share bits & kind."""
    dc = dst["channels"]
    bits = src["bits"]
    if src["kind"] == "float":
        g = _array_view(data, "float", 32)
        px = len(g)
        out = array.array("f", bytes(px * dc * 4))
        out[0::dc] = g
        out[1::dc] = g
        out[2::dc] = g
        if dc == 4:
            out[3::dc] = array.array("f", [1.0]) * px
        return bytearray(_array_to_bytes(out))
    ss = bits // 8
    px = len(data) // ss
    pstride = dc * ss
    out = bytearray(px * pstride)
    for k in range(ss):
        col = bytes(data[k::ss])
        out[k::pstride] = col              # B
        out[ss + k::pstride] = col         # G
        out[2 * ss + k::pstride] = col     # R
    if dc == 4:
        for k in range(ss):
            out[3 * ss + k::pstride] = b"\xff" * px   # opaque alpha
    return out


_REC601_RGB = (9798, 19235, 3735)
_REC601_SHIFT = 15
_REC601_HALF = 1 << (_REC601_SHIFT - 1)


def _color_to_gray(data, src, dst):
    """Collapse a colour buffer to 1-channel grey via Rec.601 luminance
    (0.299R + 0.587G + 0.114B). Channel order is BGR(A); alpha is ignored.
    src and dst share bits & kind."""
    sc = src["channels"]
    bits = src["bits"]
    if src["kind"] == "float":
        a = _array_view(data, "float", 32)
        b_, g_, r_ = a[0::sc], a[1::sc], a[2::sc]
        res = array.array("f", (0.299 * r + 0.587 * g + 0.114 * b
                                for r, g, b in zip(r_, g_, b_)))
        return bytearray(_array_to_bytes(res))
    kr, kg, kb = _REC601_RGB
    bias, shift = _REC601_HALF, _REC601_SHIFT
    if bits == 8:
        # the 15-bit fixed-point form of the Rec.601 weights that OpenCV 4.x's
        # cvtColor(BGR2GRAY) uses (9798/19235/3735 of 32768, rounded): an 8-bit grey
        # matches OpenCV on ALL 16.7M colours (verified against cv2 4.13); plain
        # round() of the float weights differs by 1 on some ties
        b_, g_, r_ = data[0::sc], data[1::sc], data[2::sc]
        return bytearray((r * kr + g * kg + b * kb + bias) >> shift
                         for r, g, b in zip(r_, g_, b_))
    a = _array_view(data, "uint", 16)      # gray16 -- the same 15-bit fixed point
    b_, g_, r_ = a[0::sc], a[1::sc], a[2::sc]   # as OpenCV 4.x (verified vs cv2 4.13)
    res = array.array("H", ((r * kr + g * kg + b * kb + bias) >> shift
                            for r, g, b in zip(r_, g_, b_)))
    return bytearray(_array_to_bytes(res))


def _match_sampletype(w, h, src_fmt, src, data, dst, target_format):
    """Bring bit depth / kind to match target. Channels already match."""
    if src["bits"] == dst["bits"] and src["kind"] == dst["kind"]:
        return data, src_fmt, src

    # uint 8 <-> uint 16
    if src["kind"] == "uint" and dst["kind"] == "uint":
        if src["bits"] == 8 and dst["bits"] == 16:
            out = _u8_to_u16(data)
        elif src["bits"] == 16 and dst["bits"] == 8:
            out = _u16_to_u8(data)
        else:
            raise UnsupportedError(
                f"uint depth {src['bits']}->{dst['bits']} not supported"
            )
        tag = find_format(src["channels"], dst["bits"], "uint")
        return out, tag, _require_format(tag)

    # uint <-> float32  (normalize 0..1)
    if src["kind"] == "uint" and dst["kind"] == "float":
        out = _uint_to_f32(data, src["bits"])
        tag = find_format(src["channels"], 32, "float")
        return out, tag, _require_format(tag)
    if src["kind"] == "float" and dst["kind"] == "uint":
        out = _f32_to_uint(data, dst["bits"])
        tag = find_format(src["channels"], dst["bits"], "uint")
        return out, tag, _require_format(tag)

    raise UnsupportedError(
        f"convert sampletype {src['kind']}{src['bits']} -> {dst['kind']}{dst['bits']}"
    )


def _u8_to_u16(data):
    """8->16 via v*257 (full-range, lossless; (v*257)>>8 == v exactly)."""
    import array as _array
    n = len(data)
    out = _array.array("H", bytes(n * 2))
    for i in range(n):
        out[i] = data[i] * 257
    return bytearray(le_dump(out))


def _u16_to_u8(data):
    """16->8 via >>8 (high byte). Exact inverse of *257 for round-trip."""
    import array as _array
    src = le_load("H", data)
    out = bytearray(len(src))
    for i in range(len(src)):
        out[i] = src[i] >> 8
    return out


def _uint_to_f32(data, bits):
    import array as _array
    maxv = float((1 << bits) - 1)
    out = _array.array("f")
    if bits == 8:
        out.extend(b / maxv for b in data)
    elif bits == 16:
        out.extend(v / maxv for v in le_load("H", data))
    else:
        raise UnsupportedError(f"uint{bits}->float not supported")
    return bytearray(le_dump(out))


def _f32_to_uint(data, bits):
    """Float samples (nominally 0..1) -> uint of `bits`, rounded. Out of range is
    clamped; NaN (a legal "no data" value in float rasters) becomes 0, +inf the
    maximum, -inf 0 -- never an error."""
    import array as _array
    src = le_load("f", data)
    maxv = (1 << bits) - 1

    def q(x):
        if x > 1.0:                 # also +inf
            return maxv
        if x > 0.0:
            return int(x * maxv + 0.5)
        return 0                    # x <= 0, -inf, and NaN (every comparison is false)
    if bits == 8:
        return bytearray(map(q, src))
    elif bits == 16:
        return bytearray(le_dump(_array.array("H", map(q, src))))
    raise UnsupportedError(f"float->uint{bits} not supported")


# --------------------------------------------------------------------------
# Decoded-image model (frozen value classes; the single hand-off currency)
# --------------------------------------------------------------------------
#
# A decoded image is ALWAYS an Animation (a still is an Animation of one
# eternal frame). Each Frame is a self-contained, finished picture: its own
# size, pixel format and timing. There is no inter-frame compositing here -
# whatever consumes these never has to deal with deltas/disposal/offsets.
#
#   Animation(meta: AnimMeta, frames: tuple[Frame, ...])
#     AnimMeta(frame_count, direction, loop_count, total_duration_ms,
#              frame_metas: tuple[FrameMeta, ...], source_format, format_details)
#   Frame(meta: FrameMeta, data: bytes)
#     FrameMeta(width, height, pixel_format, duration_ms, pixel_aspect,
#               dpi_x, dpi_y, format_details)
#
# Invariant: anim.frames[i].meta IS anim.meta.frame_metas[i] (one shared
# immutable object - the duplication is API surface, not memory).

from dataclasses import dataclass, field
from enum import Enum
from fractions import Fraction
from types import MappingProxyType

_EMPTY_DETAILS = MappingProxyType({})


def _empty_details():
    """Default for format_details. A factory, not a plain default: before Python
    3.12 a mappingproxy has no __hash__, and dataclasses refuses an unhashable
    default as "mutable" -- the class would not even be defined on 3.11."""
    return _EMPTY_DETAILS


def _freeze_details(d):
    if isinstance(d, MappingProxyType):
        return d
    if not d:
        return _EMPTY_DETAILS
    return MappingProxyType(dict(d))


class PlayDirection(Enum):
    """How a multi-frame animation is meant to be played back."""
    FORWARD = "forward"
    BACKWARD = "backward"
    PINGPONG = "pingpong"


@dataclass(frozen=True, slots=True)
class FrameMeta:
    """Everything about one frame except its pixels. duration_ms: -1 = eternal
    (still), 0 = minimal possible duration, N = milliseconds. pixel_aspect is a
    width:height Fraction (almost always 1). dpi_* and format_details optional.
    format_details is a READ-ONLY mapping (types.MappingProxyType), not a dict:
    read it like a dict, take dict(...) for a copy to change."""
    width: int
    height: int
    pixel_format: str
    duration_ms: int = -1
    pixel_aspect: Fraction = Fraction(1)
    dpi_x: "float | None" = None
    dpi_y: "float | None" = None
    format_details: "MappingProxyType" = field(default_factory=_empty_details, compare=False)

    def __post_init__(self):
        if not isinstance(self.pixel_aspect, Fraction):
            object.__setattr__(self, "pixel_aspect", Fraction(self.pixel_aspect))
        object.__setattr__(self, "format_details", _freeze_details(self.format_details))

    @property
    def bytes_per_pixel(self):
        return bytes_per_pixel(self.pixel_format)

    @property
    def expected_data_len(self):
        return self.width * self.height * bytes_per_pixel(self.pixel_format)


@dataclass(frozen=True, slots=True)
class Frame:
    """A finished, standalone picture: its metadata + read-only pixel bytes."""
    meta: FrameMeta
    data: bytes

    def __post_init__(self):
        if not isinstance(self.data, bytes):
            object.__setattr__(self, "data", bytes(self.data))

    # convenience pass-throughs so callers can read frame.width etc directly
    @property
    def width(self): return self.meta.width
    @property
    def height(self): return self.meta.height
    @property
    def pixel_format(self): return self.meta.pixel_format
    @property
    def duration_ms(self): return self.meta.duration_ms
    @property
    def pixel_aspect(self): return self.meta.pixel_aspect
    @property
    def dpi_x(self): return self.meta.dpi_x
    @property
    def dpi_y(self): return self.meta.dpi_y
    @property
    def format_details(self): return self.meta.format_details


@dataclass(frozen=True, slots=True)
class AnimMeta:
    """The whole-animation view, available from probe() BEFORE a full decode.
    frame_metas mirrors each frame's meta (no pixel data) so the entire layout
    and per-frame sizes/timing are visible up front. loop_count: 0 = forever.
    total_duration_ms is the plain sum of frame durations (-1 if any frame is
    eternal); playback direction does not scale it. format_details is a
    READ-ONLY mapping (types.MappingProxyType), not a dict."""
    frame_count: int
    direction: PlayDirection
    loop_count: int
    total_duration_ms: int
    frame_metas: "tuple"
    source_format: str
    format_details: "MappingProxyType" = field(default_factory=_empty_details, compare=False)

    def __post_init__(self):
        object.__setattr__(self, "frame_metas", tuple(self.frame_metas))
        object.__setattr__(self, "format_details", _freeze_details(self.format_details))

    @property
    def is_animated(self): return self.frame_count > 1
    # first-frame pass-throughs (duplicated properties of the first frame)
    @property
    def width(self): return self.frame_metas[0].width
    @property
    def height(self): return self.frame_metas[0].height
    @property
    def pixel_format(self): return self.frame_metas[0].pixel_format
    @property
    def pixel_aspect(self): return self.frame_metas[0].pixel_aspect
    @property
    def dpi_x(self): return self.frame_metas[0].dpi_x
    @property
    def dpi_y(self): return self.frame_metas[0].dpi_y


@dataclass(frozen=True, slots=True)
class Animation:
    """A decoded image: animation metadata + the list of finished frames.
    Stills are an Animation of one eternal frame. Iterable / indexable over
    frames."""
    meta: AnimMeta
    frames: "tuple"

    def __post_init__(self):
        object.__setattr__(self, "frames", tuple(self.frames))

    def __len__(self): return len(self.frames)
    def __iter__(self): return iter(self.frames)
    def __getitem__(self, i): return self.frames[i]

    @property
    def is_animated(self): return self.meta.is_animated
    @property
    def source_format(self): return self.meta.source_format
    @property
    def width(self): return self.meta.width
    @property
    def height(self): return self.meta.height
    @property
    def pixel_format(self): return self.meta.pixel_format
    @property
    def total_duration_ms(self): return self.meta.total_duration_ms


@dataclass(frozen=True, slots=True)
class DecodeResult:
    """Verdict from the non-throwing try_* entry points. Truthy iff ok."""
    ok: bool
    value: "Animation | None" = None
    error_type: "str | None" = None
    message: "str | None" = None

    def __bool__(self): return self.ok


# ---- model construction helpers -----------------------------------------

def make_frame(width, height, pixel_format, data, *, duration_ms=-1,
               pixel_aspect=Fraction(1), dpi_x=None, dpi_y=None,
               format_details=None):
    """Build a Frame from raw decoded pixels. Integrity (not a limit): the data must
    be exactly width*height*bpp bytes -- every later operation trusts the metadata,
    so a frame whose sides lie about its bytes is rejected at birth. The sides are
    compared with len(data) first (O(1) for any int), so the multiply only runs on
    operands bounded by real memory."""
    n = len(data)
    if not isinstance(width, int) or not isinstance(height, int) or width < 0 or height < 0:
        raise ValueError("make_frame: width/height must be non-negative ints")
    if width > n and height > 0 or height > n and width > 0 or \
            width * height * bytes_per_pixel(pixel_format) != n:
        raise ValueError(f"make_frame: data is {n} bytes, width*height*bpp does not "
                         f"match (width {width.bit_length()} bits, height "
                         f"{height.bit_length()} bits, {pixel_format})")
    meta = FrameMeta(width, height, pixel_format, duration_ms, pixel_aspect,
                     dpi_x, dpi_y, _freeze_details(format_details))
    return Frame(meta, data)


def build_animation(frames, *, direction=PlayDirection.FORWARD, loop_count=0,
                    source_format="", format_details=None):
    """Assemble an Animation from a sequence of Frames, deriving frame_count,
    the shared frame_metas tuple, and the summed total duration."""
    frames = tuple(frames)
    metas = tuple(f.meta for f in frames)         # same references, no copies
    total = 0
    for m in metas:
        if m.duration_ms < 0:
            total = -1
            break
        total += m.duration_ms
    meta = AnimMeta(len(frames), direction, loop_count, total, metas,
                    source_format, _freeze_details(format_details))
    return Animation(meta, frames)


def still_animation(frame, *, source_format="", format_details=None):
    """Wrap a single frame as a one-frame (eternal) Animation (a still image)."""
    return build_animation((frame,), direction=PlayDirection.FORWARD,
                           loop_count=0, source_format=source_format,
                           format_details=format_details)


# ==========================================================================
# Plain-tuple bitmap interchange. A bitmap is (width, height, format-string,
# stride, bytes) built from builtins only -- the lingua franca for exchanging
# pixels between independent libraries without importing each other. Frame ->
# bitmap is a zero-copy export (dense positive stride); bitmap -> Frame is an
# untrusted import (validated against Limits, de-strided, channel-normalised and
# copied for quarantine). Metadata is intentionally dropped: pixels are square
# (aspect 1:1), dpi is a constant 96, there is no timing / format_details.
# Both BGRA-order names (native) and RGBA-order names (channel-swapped on the
# fly) are accepted. Negative stride means bottom-up rows (Windows-DIB style).
# ==========================================================================

# interchange format string -> (canonical internal BGRA format, needs R<->B swap)
_BITMAP_FORMATS = {
    "bgr8": ("bgr8", False),   "rgb8": ("bgr8", True),
    "bgra8": ("bgra8", False), "rgba8": ("bgra8", True),
    "bgr16": ("bgr16", False), "rgb16": ("bgr16", True),
    "bgra16": ("bgra16", False), "rgba16": ("bgra16", True),
    "bgra32f": ("bgra32f", False), "rgba32f": ("bgra32f", True),
}

def _swap_rb(data, channels, sample_bytes):
    """Swap channel 0 and channel 2 (R<->B) in a dense pixel buffer. sample_bytes
    is 1 (8-bit), 2 (16-bit) or 4 (float). Returns a new bytearray."""
    out = bytearray(data)
    ps = channels * sample_bytes
    for k in range(sample_bytes):
        o0 = k
        o2 = 2 * sample_bytes + k
        s0 = bytes(out[o0::ps])
        s2 = bytes(out[o2::ps])
        out[o0::ps] = s2
        out[o2::ps] = s0
    return out


def _destride(data, width, height, stride, bpp):
    """Copy strided rows into a dense top-down buffer. stride may be negative
    (bottom-up): row y (0 = top) then starts at (height-1-y)*|stride|."""
    rowbytes = width * bpp
    if stride == rowbytes:
        return bytearray(data[:height * rowbytes])
    ab = stride if stride >= 0 else -stride
    out = bytearray(height * rowbytes)
    for y in range(height):
        so = (y * stride) if stride >= 0 else ((height - 1 - y) * ab)
        out[y * rowbytes:(y + 1) * rowbytes] = data[so:so + rowbytes]
    return out


def frame_to_bitmap(frame, fmt=None, homeostasis=None):
    """Export a Frame as a plain (width, height, format, stride, bytes) tuple.
    fmt=None keeps the frame's native BGRA-order format (zero-copy, shares the
    frame's immutable bytes). Pass an RGBA-order name of matching depth/channels
    (e.g. 'rgba8' for a bgra8 frame) to emit a channel-swapped copy."""
    homeostasis = armed(homeostasis)   # never a free public op
    if not isinstance(frame, Frame):
        raise TypeError("frame_to_bitmap expects a Frame")
    homeostasis.stress(1)                      # being asked costs
    src = frame.pixel_format
    bpp = bytes_per_pixel(src)
    stride = frame.width * bpp
    if fmt is None or fmt == src:
        return (frame.width, frame.height, src, stride, frame.data)   # zero-copy
    entry = _BITMAP_FORMATS.get(fmt)
    if entry is None:
        raise UnsupportedError("frame_to_bitmap: unknown format %r" % (fmt,))
    canon, swap = entry
    if canon != src:
        raise UnsupportedError(
            "frame_to_bitmap: %r is not a channel-order variant of %r" % (fmt, src))
    if not swap:
        return (frame.width, frame.height, src, stride, frame.data)   # zero-copy
    # swap path: a per-sample channel swap into a FRESH copy -> fear volume + cortisol
    homeostasis.stress(1 + (frame.width * frame.height * format_channels(src)) // 4096)
    homeostasis.charge(len(frame.data))        # cortisol BEFORE the copy
    data = bytes(_swap_rb(frame.data, format_channels(src), format_bits(src) // 8))
    homeostasis.release(len(frame.data))       # net-zero: the copy is handed off
    return (frame.width, frame.height, fmt, stride, data)


def frame_from_bitmap(bitmap, limits=DEFAULT, duration_ms=-1, homeostasis=None):
    """Import an untrusted (width, height, format, stride, bytes) tuple into a
    Frame. The middle two -- format string and integer stride -- may appear in
    either order (they are told apart by type). Structure, format, stride and
    buffer length are all validated against ``limits`` before any pixel is read.
    Always copies (de-strides and quarantines the producer's bytes). Square
    pixels, dpi 96, no timing/format_details."""
    homeostasis = armed(homeostasis, limits)   # never a free public op
    homeostasis.stress(1)                        # being asked costs
    if not isinstance(bitmap, (tuple, list)) or len(bitmap) != 5:
        raise MalformedError("bitmap must be a 5-tuple (width, height, format, stride, bytes)")
    width, height, m2, m3, data = bitmap
    if (not isinstance(width, int) or isinstance(width, bool)
            or not isinstance(height, int) or isinstance(height, bool)):
        raise MalformedError("width and height must be plain ints")
    # The middle two are a format string and an integer stride, accepted in
    # EITHER order -- str vs int tells them apart, so callers can't transpose
    # them by mistake.
    if isinstance(m2, str) and isinstance(m3, int) and not isinstance(m3, bool):
        fmt, stride = m2, m3
    elif isinstance(m3, str) and isinstance(m2, int) and not isinstance(m2, bool):
        fmt, stride = m3, m2
    else:
        raise MalformedError("the middle two elements must be one format string "
                             "and one integer stride, in either order")
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise MalformedError("pixel data must be bytes-like")
    if width <= 0 or height <= 0:
        raise MalformedError("width and height must be positive")
    entry = _BITMAP_FORMATS.get(fmt)
    if entry is None:
        raise UnsupportedError("from_bitmap: unknown format %r" % (fmt,))
    canon, swap = entry
    bpp = bytes_per_pixel(canon)
    rowbytes = width * bpp
    ab = stride if stride >= 0 else -stride
    if height > 1 and ab < rowbytes:
        raise MalformedError("stride (%d) smaller than one row (%d bytes)" % (ab, rowbytes))
    if stride == 0 and height > 1:
        raise MalformedError("stride may not be zero for a multi-row bitmap")
    if isinstance(data, memoryview):
        data = data.tobytes()
    need = (height - 1) * ab + rowbytes
    if len(data) < need:
        raise MalformedError("pixel buffer too small: have %d bytes, need %d" % (len(data), need))
    outbytes = width * height * bpp
    homeostasis.stress(1 + outbytes // 4096)
    homeostasis.charge(outbytes)
    dense = _destride(data, width, height, stride, bpp)
    if swap:
        dense = _swap_rb(dense, format_channels(canon), format_bits(canon) // 8)
    result = make_frame(width, height, canon, bytes(dense),
                        duration_ms=duration_ms, pixel_aspect=Fraction(1),
                        dpi_x=96, dpi_y=96)
    homeostasis.release(outbytes)                # net-zero: the Frame is handed off
    return result


# ==========================================================================
# Per-element buffer arithmetic. Two images of identical size and pixel format
# in, a third out: Photoshop-style add / absolute-difference / normalised
# multiply, plus a per-channel summator. These are debugging eyes for the
# renderer -- render a reference SVG with a real engine, render ours, take the
# absolute difference, sum the channels, and the total says how far off we are
# (the diff buffer shows where). Integer channels are 0..M; multiply normalises
# to 0..1 first (black=0.0, white=1.0) so it matches layer "Multiply". Float
# channels (bgra32f) are processed raw -- they may be negative or exceed 1.0,
# so only abs-difference and sum make hard sense there; add is unclamped.
# Buffers are dense (stride == row), so every op is a single linear pass: 8-bit
# goes byte-wise through a 65536-entry LUT, wider formats through array(), and
# channel sums fall out of a strided slice -- no per-pixel Python loop.
# ==========================================================================

_ARITH_LUT = {}   # 'diff'|'add'|'mul' -> 65536-byte LUT, index (x<<8)|y


def _arith_lut(kind):
    lut = _ARITH_LUT.get(kind)
    if lut is None:
        if kind == "diff":
            lut = bytes(abs((i >> 8) - (i & 0xFF)) for i in range(65536))
        elif kind == "sub":      # a - b saturated at 0 (it can never exceed 255)
            lut = bytes(max(0, (i >> 8) - (i & 0xFF)) for i in range(65536))
        elif kind == "add":
            lut = bytes(min(255, (i >> 8) + (i & 0xFF)) for i in range(65536))
        else:   # mul, normalised: round(x/255 * y/255 * 255) == round(x*y/255)
            lut = bytes(round((i >> 8) * (i & 0xFF) / 255.0) for i in range(65536))
        _ARITH_LUT[kind] = lut
    return lut


def _img_parts(x):
    """(width, height, format, data-as-bytes) from a Frame or Canvas."""
    data = x.data
    if not isinstance(data, bytes):
        data = bytes(data)
    return x.width, x.height, x.pixel_format, data


def _require_same_geometry(a, b):
    aw, ah, af, ad = _img_parts(a)
    bw, bh, bf, bd = _img_parts(b)
    if af != bf:
        raise UnsupportedError(
            "buffer arithmetic needs identical pixel formats: %r vs %r" % (af, bf))
    if aw != bw or ah != bh:
        raise MalformedError(
            "buffer arithmetic needs identical dimensions: %dx%d vs %dx%d"
            % (aw, ah, bw, bh))
    if len(ad) != len(bd):
        raise MalformedError("buffer length mismatch")
    return aw, ah, af, ad, bd


# Every multi-byte sample (16-bit uint, 32-bit float) is stored LITTLE-endian, on
# every machine. Python's array and memoryview.cast use the machine's order, so
# samples cross between bytes and numbers only through these three.
def le_load(code, data):
    """Little-endian samples -> a new array of typecode `code` (machine order)."""
    a = array.array(code)
    a.frombytes(data)
    if _NATIVE_BIG_ENDIAN:
        a.byteswap()
    return a


def le_dump(arr):
    """An array of samples -> their little-endian bytes."""
    if _NATIVE_BIG_ENDIAN:
        arr = array.array(arr.typecode, arr)
        arr.byteswap()
    return arr.tobytes()


def le_view(data, code):
    """Read-only indexable samples of `data`: a zero-copy cast where the machine
    is little-endian, a converted copy where it is not."""
    if _NATIVE_BIG_ENDIAN:
        return le_load(code, data)
    return memoryview(data).cast(code)


def _array_view(data, fkind, bits):
    """Decode little-endian 16-bit/float samples into an array, host-endian
    corrected. Returns None for 8-bit (handled byte-wise)."""
    if fkind == "float":
        return le_load("f", data)
    if bits == 16:
        return le_load("H", data)
    return None


def _array_to_bytes(arr):
    return le_dump(arr)


def _binary_op(a, b, kind, org=None):
    need_organism(org, "_binary_op")   # internal layer, organism must be threaded
    w, h, fmt, ad, bd = _require_same_geometry(a, b)
    nch = format_channels(fmt)

    def work():
        fkind = format_kind(fmt)
        bits = format_bits(fmt)
        if fkind != "float" and bits == 8:
            lut = _arith_lut(kind)
            out = bytes(lut[(x << 8) | y] for x, y in zip(ad, bd))
        elif fkind == "float":
            A = _array_view(ad, fkind, bits)
            B = _array_view(bd, fkind, bits)
            if kind == "diff":
                gen = (abs(x - y) for x, y in zip(A, B))
            elif kind == "sub":          # float is raw (unclamped), like add
                gen = (x - y for x, y in zip(A, B))
            elif kind == "add":
                gen = (x + y for x, y in zip(A, B))
            else:
                gen = (x * y for x, y in zip(A, B))
            out = _array_to_bytes(array.array('f', gen))
        else:   # 16-bit
            M = 65535
            A = _array_view(ad, fkind, bits)
            B = _array_view(bd, fkind, bits)
            if kind == "diff":
                gen = (abs(x - y) for x, y in zip(A, B))
            elif kind == "sub":          # saturated at 0 (never above M)
                gen = (x - y if x > y else 0 for x, y in zip(A, B))
            elif kind == "add":
                gen = (min(M, x + y) for x, y in zip(A, B))
            else:
                gen = (round(x * y / M) for x, y in zip(A, B))
            out = _array_to_bytes(array.array('H', gen))
        return make_frame(w, h, fmt, out)

    if org is None:
        return work()
    # self-arm: floor-1 + a COARSE volume charge (pixel << 1 -- a
    # whole-buffer sweep priced per ~4k samples, not per sample), then cortisol for the
    # output buffer BEFORE it is built, released on scope exit so the returned image is
    # handed off net-zero (the facade tracks its live memory).
    org.stress(1)
    org.stress(1 + (w * h * nch) // 4096)
    with org.scope():
        org.charge(output_bytes(w, h, fmt))
        return work()


def add(a, b, homeostasis=None):
    """Per-channel sum of two identical-format images. Integer formats saturate
    at the format maximum; float is raw (unclamped)."""
    homeostasis = armed(homeostasis)   # never a free public op
    return _binary_op(a, b, "add", org=homeostasis)


def subtract(a, b, absolute=True, homeostasis=None):
    """Per-channel difference of two identical-format images.

    ``absolute=True`` (default): the modulus |a-b| -- never negative, the same
    result as before. ``absolute=False``: plain a-b; integer formats saturate at
    0 (a-b never exceeds the format maximum, so only the bottom needs clamping),
    float is raw and may go negative (like ``add``, float is unclamped). Every
    channel is treated alike, alpha included."""
    homeostasis = armed(homeostasis)   # never a free public op
    return _binary_op(a, b, "diff" if absolute else "sub", org=homeostasis)


def difference(a, b, homeostasis=None):
    """Per-channel absolute difference |a-b| -- the unambiguous name (always the
    modulus; ``subtract(..., absolute=False)`` is the signed, clamped variant)."""
    homeostasis = armed(homeostasis)   # never a free public op
    return _binary_op(a, b, "diff", org=homeostasis)


def multiply(a, b, homeostasis=None):
    """Per-channel normalised product (Photoshop "Multiply"): channels are taken
    to 0..1 (black=0.0, white=1.0), multiplied, then rescaled to the format's
    range. Float channels multiply directly."""
    homeostasis = armed(homeostasis)   # never a free public op
    return _binary_op(a, b, "mul", org=homeostasis)


ChannelSums = namedtuple("ChannelSums", "channels total peak")


def channel_sums(image, homeostasis=None):
    """Accumulate every channel across the whole image in one pass. Returns
    ``channels`` (per-channel totals in buffer order -- B,G,R[,A] for our
    formats), ``total`` (sum of all channels) and ``peak`` (largest single
    sample). Integer sums are ints, float sums are floats."""
    homeostasis = armed(homeostasis)   # never a free public op
    w, h, fmt, data = _img_parts(image)
    nch = format_channels(fmt)
    homeostasis.stress(1)
    homeostasis.stress(1 + (w * h * nch) // 4096)
    fkind = format_kind(fmt)
    bits = format_bits(fmt)
    if fkind != "float" and bits == 8:
        chans = tuple(sum(data[c::nch]) for c in range(nch))
        peak = max(data) if data else 0
    else:
        arr = _array_view(data, fkind, bits)
        chans = tuple(sum(arr[c::nch]) for c in range(nch))
        peak = max(arr) if len(arr) else (0.0 if fkind == "float" else 0)
    return ChannelSums(chans, sum(chans), peak)


Comparison = namedtuple("Comparison", "difference total per_channel peak identical")


def compare(a, b, homeostasis=None):
    """Render-diff helper. Returns the absolute-difference image, the grand total
    of all channel deltas, the per-channel totals, the worst single-sample delta,
    and an ``identical`` flag (total == 0). Feed two renders of the same SVG to
    see how far apart they are -- and ``difference`` shows you where."""
    homeostasis = armed(homeostasis)   # never a free public op
    d = subtract(a, b, homeostasis=homeostasis)
    cs = channel_sums(d, homeostasis=homeostasis)
    return Comparison(d, cs.total, cs.channels, cs.peak, cs.total == 0)
