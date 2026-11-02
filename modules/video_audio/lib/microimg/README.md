<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->

# microimg

A dependency-free image library in pure Python (standard library only): decoders
for PNG/APNG, JPEG, GIF, BMP/DIB, ICO, TGA, QOI, PNM, PCX, TIFF, XBM/XPM; encoders
for PNG/APNG, JPEG and GIF; SVG and EMF/WMF rendering; drawing (paths, gradients,
text with built-in and system fonts), tone and channel operations, filters,
resizing, watermarks, captions and collages. An optional native core accelerates a
few hot paths with byte-identical results.

It is written as a security boundary: hostile or broken input must not hang it,
must not exhaust memory and must raise only the library's own exceptions
(`ImageError` and its subclasses). There are no size ceilings: every operation
pays for its work and its memory as it goes, and a hostile input burns out (see
Limits below), while an honest big file passes.

## The host door

The library never touches the world by itself: files, settings, the platform,
worker processes, locks and the native binary all come from a *door* the host
installs once per process:

```python
from microimg import set_host
set_host(my_door)          # before the library is used from several threads
```

The contract is `HostMethods` in `host.py` (every method with its arguments,
result, errors and thread-safety; duck-typed, optional methods marked). Without a
door of its own the library uses `host_default.py` (stdlib only), loaded lazily on
first use.

| door method | used for | without it |
|---|---|---|
| `new_lock(reentrant)` | locks around shared caches (required) | -- |
| `setting(name)` | `MICROIMG_SYSTEM_FONTS`, `MICROIMG_BACKEND` | defaults |
| `platform()` | which fallback font families to try | `"linux"` |
| `font_dirs`, `scan_dir`, `dir_mtime`, `open_file`, `real_path`, `join_path` | system fonts, `Font.from_file` | built-in fonts only (without `join_path`: folder + "/" + name) |
| `cpu_count`, `start_workers`, `shutdown_workers` | worker processes for big images | everything in this process |
| `native_core()` | the native core | pure Python |

## Switches

- Native core: return `None` from the door's `native_core()`, or call
  `set_backend("python")`. `backend_info()` tells what is in use and why.
- System fonts: `set_system_fonts(False)` (or the setting
  `MICROIMG_SYSTEM_FONTS=0`): only the built-in fonts, no folder is read.
- Worker processes: a door without `start_workers`, or
  `microimg.set_parallel_config(microimg.ParallelConfig(enabled=False))`.

## Limits

Every public call carries an organism (`Homeostasis`) that is created per call or
passed in by the caller to share one limit across calls. The host has exactly two
levers, `Limits(step_budget=500_000_000, max_output_bytes=2**30)` (the defaults):
the work reserve and the memory ceiling; `UNLIMITED` lifts one explicitly. Drawing
contexts and `render_svg` take a multiplier (0-1000, default 1) for honest giant
work. There are no ceilings on pixels, frames, chunks, input or inflated size:
a huge declared canvas, a decompression bomb, a flood of frames or operations, a
reference ring or bottomless nesting each burn out by themselves. Burning out
raises `Burnout` (work) or `CortisolOverflow` (memory), both `LimitExceededError`
and so `ImageError`; broken input raises `MalformedError` and relatives. Process-killing OS limits are never used: the library runs in its
caller's process.

## Threads

Shared caches change only under the door's locks; lazily built tables are
published whole. The library may be called from many threads at once, including
on a Python build without the GIL. It starts no threads of its own.

## Known limits

- Fonts: no hinting, no complex shaping (GSUB: ligatures, Arabic joining, Indic
  scripts), no colour emoji, variable fonts draw their default instance, no CFF2,
  WOFF/WOFF2 or Type 1.
- JPEG: baseline and progressive decode; encoding is baseline only.
- The built-in "sans" and "serif" fonts are Noto Sans and STIX Two Text (SIL Open
  Font License 1.1), stored packed in `_fontdata.py`.
