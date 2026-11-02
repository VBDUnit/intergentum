# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Process-parallelism for heavy row-wise operations (convolution, downscale, tone
curves, adaptive threshold, JPEG encoding).

The worker processes belong to the HOST: the library asks the door
(host.start_workers) to run a module-level worker function over picklable tasks
and never starts, times or stops a process itself. Without that door method
everything runs here, serially, with the same results.

Doctrine:
  the MAIN process is the caller's -- never killed. Workers are ISOLATES;
    they may die. Their death comes back as WorkerLost / MemoryError, never kills
    the host.
  - processing valid data is a FLAT surface (attacker controls only size +
    numeric params, no exploding structure). Strips are independent.
  one organism is SPREAD across processes. The MAIN organism fears the
    WHOLE task (it burns out first on an attack); each worker is a self-armed
    sub-creature that fears its OWN strip. Duplicate charging is overlapping
    insurance, NOT double payment or resource accounting.

Strip count follows ParallelConfig (max_mpix_per_strip, strips_per_core,
min_strip_height, or an explicit ``strips``); workers = logical cores +
max_workers_delta. On a one-core machine everything runs serially.
"""

import math as _math

from . import host as _host
from ._core import (Homeostasis, Limits, bytes_per_pixel, format_kind, format_channels,
                    format_bits, _ensure_format, armed, need_organism)
from ._resize import (_pixel_luma_norm, _write_binary, _apply_color_curve, _color_idx,
                      _threshold_adaptive_core, _swar_downscale, _downscale_reference)


# --------------------------------------------------------------------------
# Config. Every field is a NULLABLE override: _UNSET means "don't touch, inherit".
# Resolution order for any field: per-call override -> global active -> HARD default.
# This lets a call pass ParallelConfig(strips=8) and change ONLY strips, or the
# user set_parallel_config(ParallelConfig(max_mpix_per_strip=1.0)) globally.
# --------------------------------------------------------------------------

_UNSET = object()

# Hard defaults (the floor of the three-level resolution). Tuned from a measured
# strips -> speed curve on a 16-core desktop, but universal in FORM.
_DEFAULTS = {
    "enabled": True,                 # parallelism ON by default (1 core => degrades to serial)
    "max_mpix_per_strip": 0.25,      # pixels one strip may carry; image <= this => 1 strip, no pool
    "max_workers_delta": -1,         # pool cap = cpu_count + this (i.e. cpu_count-1)
    "strips_per_core": 64,           # strip ceiling = clamp(cpu_count*this, 1, 1024)
    "min_strip_height": 3,           # HARD: a strip is never shorter than this (beats strips=)
    "strips": None,                  # None => derive from area; a number => force that many
    "shrink_floor_divisor": 8,       # shrink floor = max(1, cpu_count // this)
    "adaptive_shrink": True,         # drop the worker cap when a worker dies on memory
    "shrink_step": 1,                # how much to drop the cap on a wall
    "assumed_cores": 4,              # fallback ONLY when the host cannot count cores
}

_STRIP_CEIL_HARD = 1024              # absolute clamp on the strip ceiling


class ParallelConfig:
    """Parallelism knobs. Unset fields inherit (global -> hard default). Pass only
    what you want to override, e.g. ParallelConfig(strips=8)."""

    __slots__ = tuple(_DEFAULTS.keys())

    def __init__(self, **kw):
        bad = set(kw) - set(self.__slots__)
        if bad:
            raise TypeError("ParallelConfig: unknown field(s): %s" % ", ".join(sorted(bad)))
        for name in self.__slots__:
            setattr(self, name, kw.get(name, _UNSET))

    def replace(self, **kw):
        cur = {n: getattr(self, n) for n in self.__slots__ if getattr(self, n) is not _UNSET}
        cur.update(kw)
        return ParallelConfig(**cur)


# The global active config: empty override => everything falls through to _DEFAULTS.
_ACTIVE_CONFIG = ParallelConfig()


def _cfg(name, override=None):
    """Resolve one field: per-call override -> global active -> hard default."""
    if override is not None:
        v = getattr(override, name, _UNSET)
        if v is not _UNSET:
            return v
    v = getattr(_ACTIVE_CONFIG, name, _UNSET)
    if v is not _UNSET:
        return v
    return _DEFAULTS[name]


PARALLEL_DEFAULT = None                 # sentinel meaning "use the global active config"


# --------------------------------------------------------------------------
# Logical-core detection: honest cores, affinity-aware, safe fallback.
# --------------------------------------------------------------------------

def logical_cores(assumed_cores=4):
    """Logical CPUs this process may use, as the host door counts them; falls back
    to assumed_cores ONLY when the host does not know (a FALLBACK, not a cap)."""
    n = _host.host_call("cpu_count")
    if not n or n < 1:
        n = assumed_cores
    return int(n)


def worker_cap(config=None):
    """Max WORKER processes = cpu_count + max_workers_delta, floored by the reactive
    shrink ceiling. May be 0 (e.g. 1 core, delta -1) -> caller runs serial."""
    cpu = logical_cores(_cfg("assumed_cores", config))
    cap = cpu + int(_cfg("max_workers_delta", config))
    if _REAL_MAX_WORKERS is not None:
        cap = min(cap, _REAL_MAX_WORKERS)
    return cap


def strip_count(width, height, config=None):
    """Number of STRIPS (grain), independent of worker count (variant b: strips may
    exceed workers, the queue balances). From area / max_mpix_per_strip, rounded up.
    HARD invariant: a strip is never shorter than min_strip_height rows (this beats
    an explicit strips= override). Ceiling = clamp(cpu*strips_per_core, 1, 1024).
    Image <= max_mpix_per_strip => 1 strip (and the caller won't touch the pool)."""
    if not _cfg("enabled", config):
        return 1
    h = int(height)
    cpu = logical_cores(_cfg("assumed_cores", config))
    ceil_strips = max(1, min(cpu * int(_cfg("strips_per_core", config)), _STRIP_CEIL_HARD))
    min_h = max(1, int(_cfg("min_strip_height", config)))
    max_by_height = max(1, h // min_h)             # HARD 3px floor -> caps strip count

    forced = _cfg("strips", config)
    if forced is not None:
        want = max(1, int(forced))                 # explicit override (still 3px-capped)
    else:
        area_mpix = (width * height) / 1_000_000.0
        per = float(_cfg("max_mpix_per_strip", config))
        if per <= 0 or area_mpix <= per:
            want = 1
        else:
            want = int(_math.ceil(area_mpix / per))
    return max(1, min(want, ceil_strips, max_by_height))


# --------------------------------------------------------------------------
# Running strips on the host's workers (workers are isolates; main is never
# killed).
# --------------------------------------------------------------------------

# Reactive shrink: a process-wide REAL ceiling on workers that DROPS when a worker
# dies on a memory wall and never recovers. Honest about the real wall on THIS
# machine (containers/cgroups/fragmentation lie about "visible" memory). None =>
# no shrink yet. Rebound only under the "workers" lock.
_REAL_MAX_WORKERS = None


def _run_pool(n_strips, make_tasks, worker, config):
    """Run n_strips strips: ONE runs locally in THIS (main) process so it does real
    work instead of idling; the rest go to <= worker_cap workers of the host (strips
    may exceed workers, the queue balances). REACTIVE SHRINK on worker death: a
    MemoryError or WorkerLost from the host -> lower the REAL worker ceiling by
    shrink_step, retry. Floor = max(1, cpu//shrink_floor_divisor); dying at/below
    the floor is NOT memory -- it is breakage -- so it is reported (WorkerLost)."""
    global _REAL_MAX_WORKERS
    cpu = logical_cores(_cfg("assumed_cores", config))
    floor = max(1, cpu // max(1, int(_cfg("shrink_floor_divisor", config))))
    while True:
        cap = worker_cap(config)                   # cpu + delta, already shrink-floored
        n_workers = min(max(0, n_strips - 1), max(0, cap))
        tasks = make_tasks(n_strips)
        if n_workers < 1 or not _host.host_has("start_workers"):
            return [worker(t) for t in tasks]       # nothing to fork onto -> all local
        try:
            batch = _host.get_host().start_workers(worker, tasks[:-1], n_workers)
            local = worker(tasks[-1])               # main pulls its own weight
            results = list(batch.results())
            results.append(local)
            return results
        except (MemoryError, _host.WorkerLost) as e:
            if not _cfg("adaptive_shrink", config) or cap <= floor:
                _host.host_call("shutdown_workers")
                raise _host.WorkerLost("a worker process died (%s: %s)"
                                       % (type(e).__name__, e)) from None
            _host.host_call("shutdown_workers")    # the pool is suspect -> drop it
            with _host.host_lock("workers"):          # only ever lowered: two threads
                want = max(floor, cap - max(1, int(_cfg("shrink_step", config))))
                if _REAL_MAX_WORKERS is None or want < _REAL_MAX_WORKERS:
                    _REAL_MAX_WORKERS = want          # losing workers at once cannot raise it
            # loop: retry with fewer workers (same strips, the queue absorbs it)


def shutdown_pool():
    """Ask the host to stop its worker processes now."""
    _host.host_call("shutdown_workers")


def reset_shrink():
    """Forget any reactive-shrink ceiling (e.g. after conditions change)."""
    global _REAL_MAX_WORKERS
    with _host.host_lock("workers"):
        _REAL_MAX_WORKERS = None


# --------------------------------------------------------------------------
# Strip slicing with halo (strips are independent + apron).
# --------------------------------------------------------------------------

def _slice_rows(buf, w, h, n, radius, rowbytes=None):
    """Cut a row-major buffer into n horizontal strips. `rowbytes` is the bytes per
    row (default w = 1 byte/pixel for gray8; pass w*bpp for a raw colour buffer so
    the conversion to gray can happen INSIDE the worker instead of serially in the
    main process).
    base = h//n; the first (h%n) strips get +1 row (tail spread, not dumped on the
    last -> no fat bottleneck). Each strip carries `radius` halo rows on each side,
    CLIPPED at the image edges (top strip has none above, bottom none below).

    Yields (strip_bytes, strip_w, strip_h_with_halo, halo_top, core_h): the worker
    processes the whole strip; the dispatcher keeps rows [halo_top : halo_top+core_h].
    """
    if rowbytes is None:
        rowbytes = w
    base = h // n
    rem = h % n
    y = 0
    out = []
    for i in range(n):
        ch = base + (1 if i < rem else 0)          # core rows of this strip
        if ch == 0:
            continue
        top = radius if y - radius >= 0 else y      # halo available above
        bot = radius if y + ch + radius <= h else (h - (y + ch))  # below
        y0 = y - top
        y1 = y + ch + bot
        out.append((bytes(buf[y0 * rowbytes: y1 * rowbytes]), w, (y1 - y0), top, ch))
        y += ch
    return out


# --------------------------------------------------------------------------
# Workers -- module-level & picklable (Windows spawn re-imports microimg). Each
# worker builds its OWN organism from the handed-down serotonin + cortisol ceiling
# and self-arms; the underlying op (_conv3/_sobel) already fears its strip via
# stress(1+w*h) (the lower layer of the overlapping insurance).
# --------------------------------------------------------------------------

def _worker_conv3_color_strip(args):
    strip, sw, sh, halo_top, core_h, fmt, kernel, div, offset, sero, cap = args
    from ._ascii import _conv3_fmt as conv
    org = Homeostasis(Limits(step_budget=sero, max_output_bytes=cap))
    full = conv(strip, sw, sh, fmt, kernel, div, offset, org)   # sw*sh*ch bytes (incl halo)
    ch = format_channels(fmt)
    return full[halo_top * sw * ch: (halo_top + core_h) * sw * ch]  # core rows only


def _worker_sobel_mag_strip(args):
    strip, sw, sh, halo_top, core_h, fmt, sero, cap = args
    from ._ascii import _sobel as sobel
    org = Homeostasis(Limits(step_budget=sero, max_output_bytes=cap))
    if fmt != "gray8":
        strip = _ensure_format((sw, sh, fmt, strip), "gray8", org)[3]   # THIS strip only
    mag, _dir = sobel(strip, sw, sh, org)             # magnitude only (effect needs it)
    return mag[halo_top * sw: (halo_top + core_h) * sw]


# --------------------------------------------------------------------------
# Shared strip dispatcher -- the common base for ALL row-wise filters.
#
# Analogy: a C++ multi-threaded image op driven by an std::lambda. Here it
# is MULTI-PROCESS, so the per-strip callable is PICKLED and cannot be a closure.
# We therefore split in two:
#   - `task_of`  : a closure, runs in the MAIN process, packs a strip into a
#                  picklable args-tuple (this is the "lambda" -- captures kernel etc.);
#   - `worker`   : a module-level, picklable fn that processes ONE strip and returns
#                  its CORE rows (halo trimmed INSIDE the worker, so the dispatcher
#                  stays ignorant of output geometry -- downscale, which shrinks the
#                  strip, drops in the same way).
# `radius` is the halo each side (0 = no apron, for filters that need no neighbours),
# clipped at the image edges by _slice_rows. Byte-identical to the serial path;
# falls back to serial for N<=1 or parallelism disabled.
# --------------------------------------------------------------------------

def _dispatch_strips(buf, w, h, radius, worker, task_of, serial_call, org,
                     config=PARALLEL_DEFAULT, rowbytes=None, channels=1):
    n = strip_count(w, h, config)
    if n <= 1 or worker_cap(config) < 1:
        return serial_call()

    # The MAIN organism is the creature of the whole task and must fear
    # ALL the work -- exactly as the serial path does inside _conv3/_sobel -- NOT just
    # "orchestration". If serotonin is starved, it burns out HERE, before any strip is
    # dispatched. This is the top layer of the overlapping self-arming.
    # `channels` makes the top-layer fear COLOUR-AWARE: a bgra8 sweep is 4x a gray one
    # so the shared organism burns at the real scale, not a gray undercount.
    org.stress(1 + w * h * channels)      # serotonin: the whole sweep, coarse, colour-aware

    # Workers are self-armed sub-creatures of their strips (lower layer):
    # each gets the FULL serotonin / cortisol ceiling and fears its OWN strip via the
    # op's own stress(1+strip). We do NOT split serotonin into per-strip "budgets" --
    # that would be the fair-accounting bookkeeping the doctrine forbids.
    # The task limit is carried by the main organism above; a strip is < the whole
    # image, so it fits. Duplicate charging (main for all + each worker for its strip)
    # is the intended insurance, not double payment.
    full_sero = int(org.serotonin) if org.serotonin is not None else int(Limits().step_budget)
    full_cap = int(org._cort_cap) if org._cort_cap is not None else int(Limits().max_output_bytes)

    def make_tasks(nn):
        strips = _slice_rows(buf, w, h, nn, radius, rowbytes)  # (bytes, sw, sh, halo_top, core_h)
        return [task_of(s, full_sero, full_cap) for s in strips]

    # the main process holds the strip copies (input + halos), the gathered
    # results and their join -- coarse prediction, rounded toward danger: 4x the
    # input, charged before, released after (the joined output is handed off)
    with org.scope():
        org.charge(4 * len(buf))
        results = _run_pool(n, make_tasks, worker, config)  # reactive shrink on worker death
        return b"".join(results)


def parallel_conv3(raw, w, h, fmt, kernel, div, offset, org, config=PARALLEL_DEFAULT):
    """Format-preserving 3x3 convolution across row strips. Each worker convolves its
    own strip IN COLOUR (all channels, alpha copied) -- no gray collapse -- so the
    parallelism comes from strips (scales with the machine) while colour is handled
    inside each strip."""
    from ._ascii import _conv3_fmt as conv
    k = tuple(kernel)

    def serial():
        return conv(raw, w, h, fmt, k, div, offset, org)

    return _dispatch_strips(
        raw, w, h, 1, _worker_conv3_color_strip,
        lambda s, ps, pc: (s[0], s[1], s[2], s[3], s[4], fmt, k, div, offset, ps, pc),
        serial, org, config, rowbytes=w * bytes_per_pixel(fmt),
        channels=format_channels(fmt))


def parallel_sobel_mag(raw, w, h, fmt, org, config=PARALLEL_DEFAULT):
    from ._ascii import _sobel as sobel

    def serial():
        g = raw if fmt == "gray8" else _ensure_format((w, h, fmt, raw), "gray8", org)[3]
        return sobel(g, w, h, org)[0]

    return _dispatch_strips(
        raw, w, h, 1, _worker_sobel_mag_strip,
        lambda s, ps, pc: (s[0], s[1], s[2], s[3], s[4], fmt, ps, pc),
        serial, org, config, rowbytes=w * bytes_per_pixel(fmt))


# --------------------------------------------------------------------------
# Tone curves (brightness/contrast/gamma/levels/curve) on strips. 8-bit only:
# the LUT (256 bytes) is built ONCE in the main process (the curve is a closure
# and NOT picklable, but the LUT is), then each worker translates its own strip
# (halo=0, per-pixel, alpha channel untouched). 16-bit/float stay serial (the
# curve can't cross to a worker). This path is memory-bound (translate ~= memcpy)
# so on small images the pickle cost may not pay off -- that's what the bench is for.
# --------------------------------------------------------------------------

def _worker_lut8_strip(args):
    strip, sw, sh, cidx, ch, lut, sero, cap = args
    org = Homeostasis(Limits(step_budget=sero, max_output_bytes=cap))
    org.stress(1 + (sw * sh) // 4096)                 # tone is CHEAP; self-arm
    org.charge(len(strip))                            # cortisol: this strip's output buffer
    out = bytearray(strip)
    for c in cidx:
        out[c::ch] = strip[c::ch].translate(lut)      # colour channels only; alpha kept
    return bytes(out)


def parallel_color_curve(img, curve, org, config=PARALLEL_DEFAULT):
    """Apply a colour curve. Returns (w,h,fmt,data). Tone filters are memory-bound
    around a fast translate but do their real work in cache-unfriendly STRIDED
    channel slices; pickling colour strips costs more than that work, so parallel
    NEVER pays (measured <=0.95x). Therefore: SERIAL by default, and parallel ONLY
    when a per-call override is explicitly passed (config is not None) -- for the
    rare machine/format where someone wants to try. 8-bit only (LUT picklable)."""
    w, h, fmt, data = img
    apply_cc = _apply_color_curve
    if config is None:                            # no explicit override -> serial
        return apply_cc(img, curve, org)
    if format_bits(fmt) != 8:
        return apply_cc(img, curve, org)          # 16/float: serial
    n = strip_count(w, h, config)
    if n <= 1 or worker_cap(config) < 1:
        return apply_cc(img, curve, org)

    lut = bytes(max(0, min(255, round(curve(i / 255.0) * 255))) for i in range(256))
    ch = format_channels(fmt)
    cidx = tuple(_color_idx(fmt))

    # MAIN organism fears the whole sweep but tone is CHEAP: pixel << 1
    # unlike a convolution. Workers self-arm on their strips too
    # (overlapping insurance, not a split).
    org.stress(1 + (w * h) // 4096)
    full_sero = int(org.serotonin) if org.serotonin is not None else int(Limits().step_budget)
    full_cap = int(org._cort_cap) if org._cort_cap is not None else int(Limits().max_output_bytes)
    rowbytes = w * bytes_per_pixel(fmt)

    def make_tasks(nn):
        strips = _slice_rows(data, w, h, nn, 0, rowbytes)   # halo=0 (per-pixel)
        return [(s[0], s[1], s[2], cidx, ch, lut, full_sero, full_cap) for s in strips]

    results = _run_pool(n, make_tasks, _worker_lut8_strip, config)
    return (w, h, fmt, b"".join(results))


# --------------------------------------------------------------------------
# Adaptive threshold on strips. Heavy per-pixel COMPUTE (integral image + a local
# window per pixel, pure Python loops) -> parallelizes like a convolution. The
# window has radius r, so a strip needs halo = r on each side (clipped at the image
# edges). Each worker: luma of its strip+halo -> a LOCAL integral image of the
# strip+halo -> local threshold for its CORE rows -> _write_binary on the core.
# Byte-identical to serial because the strip+halo contains every pixel any core
# window can reach.
# --------------------------------------------------------------------------

def _worker_adaptive_strip(args):
    strip, sw, sh, halo_top, core_h, fmt, radius, c, sero, cap = args
    luma = _pixel_luma_norm
    write_binary = _write_binary
    org = Homeostasis(Limits(step_budget=sero, max_output_bytes=cap))
    org.stress(1 + sw * sh)                        # self-arm: integral is heavy (pixel~1)

    lum, _npix = luma((sw, sh, fmt, strip))
    iw = sw + 1
    integ = [0.0] * (iw * (sh + 1))
    for y in range(sh):
        rowsum = 0.0
        base = (y + 1) * iw
        prow = y * iw
        for x in range(sw):
            rowsum += lum[y * sw + x]
            integ[base + x + 1] = integ[prow + x + 1] + rowsum

    r = max(0, int(radius))
    cc = float(c)
    bpp = bytes_per_pixel(fmt)
    core = strip[halo_top * sw * bpp: (halo_top + core_h) * sw * bpp]
    mask = [False] * (sw * core_h)
    for yy in range(core_h):
        y = halo_top + yy                          # row within strip+halo
        y0 = 0 if y - r < 0 else y - r
        y1 = sh - 1 if y + r > sh - 1 else y + r
        mrow = yy * sw
        lrow = y * sw
        for x in range(sw):
            x0 = 0 if x - r < 0 else x - r
            x1 = sw - 1 if x + r > sw - 1 else x + r
            area = (x1 - x0 + 1) * (y1 - y0 + 1)
            s = (integ[(y1 + 1) * iw + (x1 + 1)] - integ[y0 * iw + (x1 + 1)]
                 - integ[(y1 + 1) * iw + x0] + integ[y0 * iw + x0])
            mask[mrow + x] = lum[lrow + x] >= (s / area - cc)
    _w, _h, _f, out = write_binary((sw, core_h, fmt, core), mask)
    return out


def parallel_threshold_adaptive(img, radius, c, org, config=PARALLEL_DEFAULT):
    w, h, fmt, data = img
    core = _threshold_adaptive_core
    r = max(0, int(radius))

    def serial():
        return core((w, h, fmt, data), radius, c, org)[3]

    n = strip_count(w, h, config)
    if n <= 1 or worker_cap(config) < 1:
        return serial()

    org.stress(1 + w * h)                          # main fears the whole sweep
    full_sero = int(org.serotonin) if org.serotonin is not None else int(Limits().step_budget)
    full_cap = int(org._cort_cap) if org._cort_cap is not None else int(Limits().max_output_bytes)
    rowbytes = w * bytes_per_pixel(fmt)

    def make_tasks(nn):
        strips = _slice_rows(data, w, h, nn, r, rowbytes)   # halo = radius
        return [(s[0], s[1], s[2], s[3], s[4], fmt, r, c, full_sero, full_cap) for s in strips]

    results = _run_pool(n, make_tasks, _worker_adaptive_strip, config)
    return b"".join(results)


# --------------------------------------------------------------------------
# Active config. The global default; per-call ParallelConfig overrides it field
# by field (unset fields inherit). enabled defaults ON (see _DEFAULTS).
# --------------------------------------------------------------------------

def get_parallel_config():
    return _ACTIVE_CONFIG


def set_parallel_config(config):
    """Install a ParallelConfig as the global active override (None resets to the
    empty config -> everything falls through to the hard defaults)."""
    global _ACTIVE_CONFIG
    _ACTIVE_CONFIG = config if config is not None else ParallelConfig()
    return _ACTIVE_CONFIG



# --------------------------------------------------------------------------
# Downscale on strips -- a DIFFERENT shape from convolution. A box-downscale of
# integer factor n averages independent n x n blocks, so strips need NO halo, but
# their boundaries must fall on FACTOR boundaries (heights multiple of n) or a
# block would be split across strips. Output is smaller than input. The tail
# h % n rows are dropped, exactly as the monolithic downscale drops its last
# partial block.
# --------------------------------------------------------------------------

def _slice_rows_aligned(data, rowbytes, h, n_strips, align):
    """Cut into n_strips whose row-counts are MULTIPLES of `align`. Tail h % align
    rows dropped. Yields (strip_bytes, rows)."""
    units = (h // align)                               # total factor-blocks in height
    base = units // n_strips
    rem = units % n_strips
    out = []
    y = 0
    for i in range(n_strips):
        u = base + (1 if i < rem else 0)
        if u == 0:
            continue
        rows = u * align
        out.append((bytes(data[y * rowbytes: (y + rows) * rowbytes]), rows))
        y += rows
    return out


def _worker_downscale_strip(args):
    strip, sw, sh, fmt, n, gamma, bleed, alpha_floor, sero, cap = args
    swar = _swar_downscale
    ref = _downscale_reference
    org = Homeostasis(Limits(step_budget=sero, max_output_bytes=cap))
    # self-arm: fear this strip. Format-aware: a downscale
    # touches every CHANNEL, so wide formats (bgra16) are heavier per pixel than a
    # gray8 convolution -- fear channels, not bare pixels. This also catches a
    # too-slow downscale of a wide-format strip (too slow is a trouble too).
    org.stress(1 + sw * sh * format_channels(fmt))
    ow, oh = (sw // n or 1), (sh // n or 1)
    org.charge(ow * oh * bytes_per_pixel(fmt))         # cortisol: this strip's output
    if format_kind(fmt) == "float" or sw // n < 1 or sh // n < 1:
        return ref(sw, sh, fmt, strip, n, gamma, bleed, alpha_floor)
    return swar(sw, sh, fmt, strip, n, gamma, bleed, alpha_floor)


def parallel_downscale(img, n, gamma, bleed, alpha_floor, org, config=PARALLEL_DEFAULT):
    """Downscale by a fixed integer factor n across strips (n chosen once for the
    whole image by the caller). Byte-identical to the serial box-downscale; falls
    back to serial for N<=1 strips or parallelism disabled."""
    org = armed(org)   # never a free public op
    w, h, fmt, data = img
    swar = _swar_downscale
    ref = _downscale_reference

    def serial():
        # the box-downscale builds per-channel planes and scratch buffers of
        # the INPUT's size (measured ~2.5-6x the input at peak). Coarse prediction,
        # rounded toward danger: 8x the input, charged before, released after.
        with org.scope():
            org.charge(8 * len(data))
            if format_kind(fmt) == "float" or w // n < 1 or h // n < 1:
                return ref(w, h, fmt, data, n, gamma, bleed, alpha_floor)
            return swar(w, h, fmt, data, n, gamma, bleed, alpha_floor)

    nstrips = strip_count(w, h, config)
    if nstrips <= 1 or worker_cap(config) < 1:
        return serial()

    # MAIN organism fears the whole sweep, like the serial path. Workers
    # self-arm on their own strips -- overlapping insurance, full
    # serotonin each (no bookkeeping split). Format-aware:
    # fear every channel, so wide formats scare more -- but a channel-pixel is << 1
    # the same coarse price as the serial path.
    org.stress(1 + (w * h * format_channels(fmt)) // 64)
    full_sero = int(org.serotonin) if org.serotonin is not None else int(Limits().step_budget)
    full_cap = int(org._cort_cap) if org._cort_cap is not None else int(Limits().max_output_bytes)

    rowbytes = w * bytes_per_pixel(fmt)

    def make_tasks(nn):
        strips = _slice_rows_aligned(data, rowbytes, h, nn, n)
        return [(s, w, rows, fmt, n, gamma, bleed, alpha_floor, full_sero, full_cap)
                for (s, rows) in strips]

    # the main process slices the input into strips, pickles them for the
    # workers, gathers their results and joins them (measured ~5x the input at peak)
    # -- the same coarse 8x-input prediction as the serial path, released on exit.
    with org.scope():
        org.charge(8 * len(data))
        results = _run_pool(nstrips, make_tasks, _worker_downscale_strip, config)
        return b"".join(results)
