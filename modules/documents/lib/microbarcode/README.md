<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->

# microbarcode

QR codes and linear barcodes rendered as SVG strings. Standard library only:
data in, `str` out. Nothing is rasterised, no file is opened, nothing outside
the call is touched.

```python
from microbarcode import qr, ean13, code128, QRCode

svg = qr("https://example.com", ecc="H", module_px=8)
svg = ean13("400638133393")
svg = code128("PKG-000417")

code = QRCode("hello", ecc="Q")
grid = code.matrix()        # rows of booleans
roles = code.roles()        # finder / timing / alignment / format / data per module
svg = code.to_svg()
```

## Symbologies

| | |
|---|---|
| QR | versions 1-40, levels L/M/Q/H, numeric / alphanumeric / byte (UTF-8) |
| Code 128 | sets A/B/C with automatic switching |
| EAN-13, EAN-8, UPC-A | check digit appended or verified |

## Styling (QR)

Module shapes `square`, `rounded`, `dot`, `connected`; finder ("eye") shapes
and colours; whole-code linear or radial gradients (twelve presets in
`GRADIENTS`); a cleared logo window with automatic error-correction raise;
a frame and caption outside the quiet zone; inversion on explicit request.
Every colour pair is checked for contrast (4:1 minimum by the WCAG formula),
and decoration never touches finder, timing, alignment, format or version
modules.

Linear symbologies accept colours only: no shapes, gradients or inversion.

## Batches

```python
from microbarcode import session

with session() as s:
    labels = [s.ean13(code) for code in codes]
```

## Errors

Every exception derives from `MicrobarcodeError`.

| exception | meaning |
|---|---|
| `CodeError` (also a `ValueError`) | the input is malformed or does not fit the symbology |
| `Exhausted` | the request needs too much work |
| `Overload` | the request needs too much memory at once |

`Exhausted` and `Overload` derive from `VegetativeError`.

## Resource safety

There are no fixed size caps. Every public operation estimates how heavy and
how unusual the request is before doing the work; an outsized or hostile
request is refused with `Exhausted` or `Overload`. The host has two knobs on
every entry point:

| argument | default | meaning |
|---|---|---|
| `multiplier` | `1.0` | `0..1000`; scales the tolerance for heavy honest work |
| `homeostasis` | `None` | an external accounting object with four methods (see `Organism`) used instead of the built-in one |

## Standards

ISO/IEC 18004:2015 (QR), ISO/IEC 15417:2007 (Code 128), ISO/IEC 15420:2009
(EAN/UPC). Tables are cited at their place in the source.

## Not supported

Micro QR, Kanji mode, ECI, structured append; Data Matrix, Aztec, PDF417;
raster output.
