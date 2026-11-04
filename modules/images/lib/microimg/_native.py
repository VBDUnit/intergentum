# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Native (Rust) core bridge -- OPTIONAL acceleration, reached through the host door.

The pure-Python library is the source of truth: without a core every op runs in
Python with the same results. The library never loads a binary: it asks the door
(``native_core()``) and the door hands back a loaded core or None. A host switches
the core off by returning None, or anyone calls ``set_backend("python")``.

The vegetative organism rides across the boundary in six int slots (ABI 2):

    [0] serotonin (a real value)   [1] op counter   [2] cortisol now
    [3] cortisol peak              [4] cortisol ceiling (a real value)
    [5] flags: bit 0 = serotonin unlimited, bit 1 = no cortisol ceiling

The core arms itself and writes the slots back on EVERY outcome except a
panic, so work done before a burnout or before junk is detected is paid for.
Python never ASSIGNS serotonin from the core: it charges what the core
spent through Homeostasis.stress (the hormone law), refuses a core that "spent" a
negative amount, and never lets a dead organism enter the core. Panic stays
distinguishable: -100 Burnout, -101 CortisolOverflow, -3 MalformedError,
anything else NativeCoreError.
"""

from . import host as _host
from ._core import Burnout, CortisolOverflow, MalformedError, ImageError, need_organism

NATIVE_ABI = 2          # six-slot organism buffer, written back on every outcome
_NATIVE_MODES = ("auto", "python", "native")
_FLAG_SERO_UNLIMITED = 1
_FLAG_CEIL_UNLIMITED = 2
_ERR_PANIC = -1
_I64_MAX = (1 << 63) - 1


class NativeCoreError(ImageError, RuntimeError):
    """Native-core failure: a non-zero call code, a core of the wrong ABI, or
    backend 'native' asked while the host has no core."""
    def __init__(self, message, code=None):
        super().__init__(message)
        self.code = code


# The backend switch: (mode, core-or-None, reason). Replaced as a whole under the
# "native" lock; read without a lock (one reference read is atomic).
_NATIVE_STATE = {"cur": None}


def _native_resolve(mode):
    """(mode, core, reason) for a mode, asking the door when the mode allows."""
    if mode == "python":
        return (mode, None, "backend='python' (forced)")
    core = _host.host_call("native_core")
    if core is None:
        why = _host.host_call("native_reason") or "the host gives no native core"
        if mode == "native":
            raise NativeCoreError("mode 'native' but no core: %s" % why)
        return (mode, None, why)
    abi = getattr(core, "abi_version", None)
    if abi != NATIVE_ABI:
        why = "ABI mismatch: core v%s, library expects v%d" % (abi, NATIVE_ABI)
        if mode == "native":
            raise NativeCoreError(why)
        return (mode, None, why)
    return (mode, core, "ok")


def _native_cur():
    st = _NATIVE_STATE["cur"]
    if st is None:
        # the door is asked OUTSIDE the lock; the first state published wins
        mode = (_host.host_call("setting", "MICROIMG_BACKEND") or "auto").strip().lower()
        new = _native_resolve(mode if mode in _NATIVE_MODES else "auto")
        with _host.host_lock("native"):
            st = _NATIVE_STATE["cur"]
            if st is None:
                _NATIVE_STATE["cur"] = st = new
    return st


def native_core():
    """The core to use now, or None (pure Python)."""
    return _native_cur()[1]


def set_backend(mode):
    """'auto' (use the host's core when it has one), 'python' (never), 'native'
    (require it: NativeCoreError when the host has none). Returns True when a
    core is now in use."""
    if mode not in _NATIVE_MODES:
        raise ValueError("mode must be one of %r, got %r" % (_NATIVE_MODES, mode))
    st = _native_resolve(mode)                   # asks the door: outside the lock
    with _host.host_lock("native"):
        _NATIVE_STATE["cur"] = st
    return st[1] is not None


def backend_info():
    mode, c, reason = _native_cur()
    info = {"mode": mode, "active": c is not None,
            "backend": "native" if c is not None else "python", "reason": reason,
            "abi": NATIVE_ABI}
    if c is not None and callable(getattr(c, "info", None)):
        info["core"] = dict(c.info())
    return info


@_host.on_host_change
def _native_door_changed():
    with _host.host_lock("native"):
        _NATIVE_STATE["cur"] = None                 # the new door decides again


# --- organism marshalling ---------------------------------------------------
def _nat_slots(org):
    """The task's organism -> six slots. A dead organism never enters the core (it
    would only burn again there): Burnout right here, before the call."""
    need_organism(org, "_nat_slots")
    s = org.serotonin
    if s is not None and s <= 0:
        raise Burnout("serotonin depleted (a dead organism may not enter the native core)")
    cap = org._cort_cap
    flags = (_FLAG_SERO_UNLIMITED if s is None else 0) | (_FLAG_CEIL_UNLIMITED if cap is None else 0)
    # the core sees at most int64: a larger reserve is shown as int64 max -- the
    # core is then only MORE afraid, never less (and what it spends is charged
    # back on the real number below)
    sv = 0 if s is None else (s if s <= _I64_MAX else _I64_MAX)
    cv = 0 if cap is None else (cap if cap <= _I64_MAX else _I64_MAX)
    return [sv, int(org._op_num), int(org.cortisol), int(org.cortisol_peak), cv, flags], sv


def _nat_apply(org, slots, sent_sero):
    """Take the core's result WITHOUT assigning serotonin: charge what it spent
    through stress() (the hormone law; a burnout in the core arrives as the same
    Burnout), sync cortisol through charge/release (so the Python scopes stay
    exact), and refuse a core that 'spent' a negative amount (it would pump
    serotonin)."""
    if org.serotonin is not None:
        spent = sent_sero - int(slots[0])
        if spent < 0:
            raise NativeCoreError("native core raised serotonin (spent %d)" % spent)
    else:
        spent = 0
    op = int(slots[1])
    if op > org._op_num:
        org._op_num = op
    dc = int(slots[2]) - org.cortisol
    if dc > 0:
        org.charge(dc)
    elif dc < 0:
        org.release(-dc)
    if int(slots[3]) > org.cortisol_peak:
        org.cortisol_peak = int(slots[3])
    if spent:
        org.stress(spent)


def _nat_check(code, op):
    """Non-zero return -> a DISTINGUISHABLE panic."""
    if code == 0:
        return
    if code == -100:
        raise Burnout("%s: serotonin depleted (native)" % op)
    if code == -101:
        raise CortisolOverflow("%s: cortisol ceiling (native)" % op)
    if code == -3:
        raise MalformedError("%s: malformed data (native)" % op)
    raise NativeCoreError("%s: native core returned %d" % (op, code), code)


def _nat_run(c, name, org, *args):
    """One core call with the organism: slots out, call, apply on every outcome
    except a panic (the state is then unknown), then raise."""
    slots, sent = _nat_slots(org)
    code = getattr(c, name)(*args, slots)
    if code != _ERR_PANIC:
        _nat_apply(org, slots, sent)
    _nat_check(code, name)


# --- call wrappers ----------------------------------------------------------
def nat_downscale(c, src, w, h, bpp, factor, dw, dh, org):
    """Straight box mean, gamma=off. src bytes/bytearray -> bytearray(dw*dh*bpp)."""
    out = bytearray(dw * dh * bpp)
    _nat_run(c, "downscale_box", org, src, w, h, bpp, factor, out, dw, dh)
    return out


def nat_fill(c, buf, w, h, bpp, subpaths, color, rule, clip, samples, lin, delin, org):
    """buf: bytearray composited in place. subpaths: list of point lists.
    lin/delin: gamma LUTs (None -> gamma off)."""
    coords = []
    rlens = []
    for ring in subpaths:
        rlens.append(len(ring))
        for (x, y) in ring:
            coords.append(float(x))
            coords.append(float(y))
    _nat_run(c, "fill_polygons_aa", org, buf, w, h, bpp, coords, rlens, bytes(color[:bpp]),
         rule != "nonzero", None if clip is None else tuple(int(v) for v in clip),
         samples, lin, delin)


def nat_resample(c, src, sw, sh, bpp, sx0, sy0, srw, srh, inv, achan, premult,
                 edge, ox, oy, ow, oh, org):
    """src bytes/bytearray -> bytearray(ow*oh*bpp) sprite."""
    out = bytearray(ow * oh * bpp)
    _nat_run(c, "resample_bilinear", org, src, sw, sh, bpp, sx0, sy0, srw, srh,
         tuple(float(v) for v in inv), achan, bool(premult), edge == "clamp",
         ox, oy, ow, oh, out)
    return out


def nat_encode(c, pixels, w, h, bpp, quality, color, org):
    """Two-phase encode. color=True -> 4:2:0; else grayscale. Returns bytes.
    Phase A only asks for the output bound on SCRATCH slots (it spends nothing);
    phase B is the real, accounted call, its output buffer paid as cortisol."""
    scratch, _ = _nat_slots(org)
    code, n = c.encode_jpeg(bool(color), pixels, w, h, bpp, quality, None, scratch)
    _nat_check(code, "encode_jpeg")
    with org.scope():
        org.charge(n)
        out = bytearray(n)
        slots, sent = _nat_slots(org)
        code, n2 = c.encode_jpeg(bool(color), pixels, w, h, bpp, quality, out, slots)
        if code != _ERR_PANIC:
            _nat_apply(org, slots, sent)
        _nat_check(code, "encode_jpeg")
        return bytes(out[:n2])


def nat_blit(c, canvas, cw, ch, sprite, sw, sh, x, y, channels, opacity, mask, org):
    """Straight-alpha 8-bit composite of sprite onto canvas (in place)."""
    _nat_run(c, "alpha_blit", org, canvas, cw, ch, sprite, sw, sh, int(x), int(y),
         channels, float(opacity), mask)
