<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# Edit a shape outline or connector

Save one example in a .py file and use `run_python_file` with `packages: Documents`. Request `describe_package` for section `office_lines` to see the properties. Set `source` to the current file path and `output` to a new path in the same format. In `paths` use separate lines such as `diagram.pptx r` and `"edited diagram.pptx" rw` so you can reopen the copy.

Find the target before editing. The examples assume the first drawing object is the connector. On a slide inspect `shape_id` and `name`, then use the matching index. For a group use its child in `group.shapes`. On a Word canvas or Excel worksheet inspect `shape_id` and `preset`. Use the table or cell API for cell borders. A table or chart frame cannot take a shape outline.

## PowerPoint

```python
from pptx import Presentation
from pptx.util import Pt
from pptx.enum.dml import MSO_LINE
deck = Presentation(source)
edge = deck.slides[0].shapes[0]
line = edge.line
line.width = Pt(4)
line.compound = "dbl"
line.dash_style = MSO_LINE.DASH
line.cap = "rnd"
line.tail_end = "triangle"
deck.save(output)
check = Presentation(output).slides[0].shapes[0].line
assert check.dash_style == MSO_LINE.DASH and check.compound == "dbl"
publish_result("Verified", check.width.pt, check.tail_end)
```

## Word

```python
from docx import Document
doc = Document(source)
edge = doc.drawing_canvases[0][0]
line = edge.line
line.width = 38100
line.color.rgb = "1B4265"
line.dash_style = "dash"
line.join = "round"
doc.save(output)
check = Document(output).drawing_canvases[0][0].line
assert check.join == "round" and check.width.pt == 3
publish_result("Verified", check.width.pt, check.join)
```

## Excel

```python
from openpyxl import load_workbook
book = load_workbook(source)
edge = book.active.drawing_shapes[0]
line = edge.line
line.custom_dash = [(2, 1), (1, 1)]
line.tail_end = "stealth"
line.tail_width = "lg"
book.save(output)
check = load_workbook(output).active.drawing_shapes[0].line
assert check.custom_dash == [(2, 1), (1, 1)] and check.tail_width == "lg"
publish_result("Verified", check.custom_dash, check.tail_width)
```

## Choose what changes

- `width` takes integer EMU (12700 per point) or a length. `width = None` restores inheritance. An explicit zero requests a hairline. Both read back as zero. Check the effective appearance with `render_page`.
- `dash_style` takes a preset such as `"solid"`, `"dash"` or `"lgDash"`. PowerPoint also provides `MSO_LINE_DASH_STYLE` (alias `MSO_LINE`). Reading a mapped preset returns its enum value. Other presets return the DrawingML token. A custom pattern or missing preset returns None. Each `custom_dash` pair gives dash and gap in multiples of the line width. Setting either pattern replaces the other.
- The following controls extend the familiar PowerPoint API. `compound` selects `sng`, `dbl`, `thinThick`, `thickThin` or `tri`. Use `alignment = "in"` for the inside of a closed shape or `"ctr"` to center the outline. `cap` sets the ends of each dash (`flat`, `rnd`, `sq`). `join` sets corners (`round`, `bevel`, `miter`). A `miter_limit` of at least 1 selects miter.
- On an open path `head_end` is the start, `tail_end` the finish. Choose `none`, `triangle`, `stealth`, `diamond`, `oval` or `arrow`. Set `head_width`, `head_length`, `tail_width` or `tail_length` to `sm`, `med` or `lg`. To move a bend, inspect `len(edge.adjustments)` first. If present, set `edge.adjustments[0] = 0.75` or use `edge.adjustments.reset(0)`.
- `line.fill.background()` hides the outline and arrows. Set `line.color.rgb` to show a solid color again. Use `line.reset("fill")` for inherited paint. `line.reset("dash")` restores inherited dashes. Reset `"head"` or `"tail"` to clear the entire ending, or assign None to a single property such as `tail_width`. Check the reopened object for local properties and render the changed page to check theme, routing and spacing.
