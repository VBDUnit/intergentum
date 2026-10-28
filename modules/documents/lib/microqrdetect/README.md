<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->

# microqrdetect

Reads a QR code out of a photograph. Standard library only, no neural network:
raw pixels in, text out. The caller supplies the pixels; the library opens no
files.

```python
from microqrdetect import read, read_all

found = read(pixels, width, height, "bgra8")    # or "bgr8"
if found:
    print(found.text, found.version, found.ecc)
    print(found.corners)    # four (x, y): top-left, top-right, bottom-right, bottom-left
    print(found.box)        # (left, top, width, height), clipped to the frame
else:
    print(found.stage, found.reason)            # a falsy Failure, not an exception

for code in read_all(pixels, width, height, "bgra8"):   # every code; [] if none
    print(code.text, code.box)
```

A picture without a readable code is an ordinary outcome: `read` returns a
falsy `Failure` that names the stage where reading stopped, `read_all` an
empty list.

## Where the code is

`Found.corners` are the outer corners of the symbol (quiet zone excluded) in
pixels of the picture passed in, in the symbol's own order: top-left, top-right,
bottom-right, bottom-left. On a rotated photograph "top-left" is the corner of
the finder pattern the other two meet at, wherever it lies in the frame. A
point may fall outside the frame when the code is cut by its edge. `Found.box`
is the smallest whole-pixel rectangle holding the corners, clipped to the frame
-- ready for a crop. Both are `None` for a code read with `read_matrix`.

## Several codes

`read_all` does not stop at the first code: once a code is read, the finder
candidates inside it are set aside and the search goes on, through every step
of the binarisation ladder. It therefore always runs the whole ladder and
takes several times longer than `read`; use `read` when one code is enough.

## How it reads

Luminance; a ladder of local binarisations (local mean at several radii,
Sauvola) on a reduced copy and a finer copy; finder patterns from row hits
grouped and confirmed by column and by rings; corner trios scored by shape;
grid size from module measurements along the code's own axes, refined by
agreement with the timing lines; alignment patterns by 5x5 template matching
in module space; a least-squares homography over every interior anchor;
module sampling from the full-resolution picture with a threshold local to
module space; Reed-Solomon (Berlekamp-Massey, Chien, Forney); payload parse.
A mirrored code is retried transposed.

Lower-level entry points are public too: `read_matrix` (a grid of booleans),
`read_format`, `read_version`, `read_codewords`, `deinterleave`, `correct`,
`parse_payload`.

## Errors

Every exception derives from `MicroqrdetectError`.

| exception | meaning |
|---|---|
| `ImageError` (also a `ValueError`) | malformed pixels or parameters |
| `CorrectionFailed` | a low-level call got a grid or block it cannot decode |
| `PipelineError` | stages that do not link up, raised when a `Pipeline` is built |
| `Exhausted` | the picture needs too much work |
| `Overload` | the picture needs too much memory at once |

## Resource safety

A photograph is hostile input. There are no fixed size caps: every stage
estimates how heavy and how unusual its work is before doing it, and a picture
that is too large or too busy is refused with `Exhausted` or `Overload`. Knobs
on `read`:

| argument | default | meaning |
|---|---|---|
| `max_version` | `20` | highest QR version tried; up to 40 |
| `multiplier` | `1.0` | `0..1000`; scales the tolerance for heavy honest work |
| `homeostasis` | `None` | an external accounting object with four methods (see `Organism`) |

## Not read

A code shot almost edge-on that occupies a hundredth of the frame; a code on a
strongly curved surface, where a single projective model is wrong by
construction; a code whose glare has saturated more modules than error
correction restores. Kanji segments are refused rather than misread; ECI
designators are skipped.

## Standards

ISO/IEC 18004:2015. Tables are cited at their place in the source; the format
and version information words are generated from their BCH definitions.
