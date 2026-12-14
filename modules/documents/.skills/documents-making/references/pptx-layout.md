<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# PPTX layout

In a saved Documents script, use `doctools.create(feed_attachments_dir + "/report.pptx", html=markup)` with a `<presentation>` containing `<slide>` elements. Use a
heading and body for a text slide. For custom placement in markup, use a blank slide and give each positioned
shape `left`, `top`, `width` and `height`. Quote attributes and close each tag. Check the returned markup warnings.

For charts, links, shadows and groups see `references/pptx-objects.md`. To insert a slide with markup, call `edit_document(file_path="report.pptx", at="add-slide:#2", content=…)`.
Pass the slide body as HTML. The number selects an existing layout starting at 1. You can also use its name.
Headings and body text use the first matching placeholders of that layout. On a blank layout they become text
boxes. For pictures, include the image attachments in `objects` and use their names in `src`.

### Connecting shapes

For outlines, dashed lines, arrowheads and inherited styles, use `edge.line` and see `references/office-lines.md` or Documents section `office_lines`.

On a slide, attach each end of an editable connector to a site on a shape. Site numbers depend on the target geometry. For an oval, 0 is the top and 4 is the bottom. For a rectangle, 0 is the top and 2 is the bottom.

```python
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.util import Pt

upper = slide.shapes.add_shape(MSO_SHAPE.OVAL, Pt(40), Pt(20), Pt(40), Pt(40))
lower = slide.shapes.add_shape(MSO_SHAPE.OVAL, Pt(180), Pt(150), Pt(40), Pt(40))
edge = slide.shapes.add_connector(MSO_CONNECTOR.ELBOW, Pt(60), Pt(60), Pt(200), Pt(150))
edge.rotation = 90
edge.begin_connect(upper, 4)
edge.end_connect(lower, 0)
edge.adjustments[0] = 0.75
edge.line.tail_end = "triangle"
```

The adjustment moves a bend in the connector's local axes. Use `len(edge.adjustments)` to check the count and `edge.adjustments.reset(0)` to restore one preset default. For three independent adjustments, pass `preset="bentConnector5"` with ELBOW or `preset="curvedConnector5"` with CURVE. Moving a shape updates attached ends. To move one end independently, call `edge.begin_disconnect()` or `edge.end_disconnect()` first. Save and reopen the deck to check the result.

When a finished text frame must stay within its existing bounds, call
`shape.text_frame.fit_text(font_family="Calibri", max_size=24)` after the last text edit.
This sets one font family, size and weight throughout the frame. Check the saved slide at its
intended viewing size. If the result is too small to read, shorten the text or enlarge the frame.

## Clickable sources and optional QR codes

Give each source a descriptive clickable label. In slide markup use
`<a href="https://example.org/report">Research report</a>`. In a presentation script set
`run.hyperlink.address = url` on the text run containing the label. Reopen the saved presentation and
read the address back. A rendered slide shows the label but cannot verify the destination.

For a closing slide with resources, the `documents-qr` skill gives a standalone recipe.
For a projected or printed slide, add a QR code when someone in the audience would benefit from opening
a particular source, demo or handout on their phone. Prefer one code; use at most three per slide. For a
long source list, link the individual sources in the deck and use one QR for a verified collection URL
if available. Encode the same URL as the clickable label with `generate_qr(data=url)`. Pass the returned
SVG attachment to the slide script and place it with `add_picture` as in the image example below.

Place the square in a clear corner beside its short caption, away from charts, slide numbers and the
screen edge. On a 960 × 540 pt slide, start at 96–120 pt per side including the quiet zone. Keep at least
four modules of uninterrupted white space around the pattern, dark square modules on white, and the
original aspect ratio. Render the finished slide and scan it at the intended viewing distance. Enlarge
the code or shorten the destination URL using a known equivalent address if it is too dense.

## Editable tables

Place the native table on the slide and give it a width and position. Percentages on the frame use the slide size.
Inside it, use a column group for column widths and a row style for height. For example:

```html
<table style="left:36pt;top:80pt;width:80%;height:100pt">
  <colgroup><col style="width:25%"/><col/></colgroup>
  <tr style="height:28pt"><th>Area</th><th>Observation</th></tr>
  <tr><td>North</td><td>Demand increased</td></tr>
</table>
```

A width on a merged cell applies to its entire span. Unspecified columns and rows share the remaining space.
When sizes conflict with an explicit table width or height, the writer fits the grid to the frame and reports the adjustment.

## Slide with an image

Use `run_python_file` with `packages="Documents"` to insert an attached PNG. Call `describe_package(package="Documents")`
and read its PPTX section before using the package. Pass the full PNG ID in `attachments` and as `image_id` in `inputs`. For a local input file, declare its path for reading in
`paths`. The layout below uses a 2:1 image. Adapt the placement to the real image and pass only the width to keep
its aspect ratio.

```python
from pptx import Presentation
from pptx.util import Pt

presentation = Presentation()
presentation.slide_width = Pt(960)
presentation.slide_height = Pt(540)
slide = presentation.slides.add_slide(presentation.slide_layouts[6])
title = slide.shapes.add_textbox(Pt(48), Pt(24), Pt(864), Pt(60))
title.text = "Delivery routes"
title.text_frame.paragraphs[0].font.size = Pt(30)
slide.shapes.add_picture(feed_attachments_dir + "/" + attachment_filenames[image_id], Pt(48), Pt(104), width=Pt(560))
caption = slide.shapes.add_textbox(Pt(48), Pt(396), Pt(560), Pt(38))
caption.text = "North route, planned stops"
caption.text_frame.paragraphs[0].font.size = Pt(17)
presentation.save(feed_attachments_dir + "/delivery.pptx")
```

Give the slide a clear title and keep the caption close to the image. The same information in a text-only slide
could use a heading and a short list of stops. Use a figure when its position, shape or comparison helps the reader.
For an editable data chart use a native `<chart>`. Keep its labels and units visible.

If you can see the page image, inspect the actual slide at reading size. Check title, figure, caption, clipping
and overlap. A blank or incomplete area warrants a check of the stored image and its placement, as described
in `documents-reading`.

## A finding followed by a comparison

Use this pattern when a reader first needs the scale of a change and then needs to see where it came from.
The sample counts are visits in two equal periods. The title, figures and labels remain editable. Use a
fresh name under `feed_attachments_dir` for each revision. Run with `packages="Documents"`.

```python
from pptx import Presentation
from pptx.util import Pt
from pptx.dml.color import RGBColor

deck = Presentation()
deck.slide_width = Pt(960)
deck.slide_height = Pt(540)
ink = RGBColor(20, 43, 69)
accent = RGBColor(0, 105, 99)
muted = RGBColor(74, 91, 112)

def label(page, x, y, width, height, text, size, color, strong=False):
    box = page.shapes.add_textbox(Pt(x), Pt(y), Pt(width), Pt(height))
    box.text = text
    font = box.text_frame.paragraphs[0].runs[0].font
    font.name = "Arial"
    font.size = Pt(size)
    font.color.rgb = color
    font.bold = strong

first = deck.slides.add_slide(deck.slide_layouts[6])
label(first, 52, 36, 840, 44, "ПОСЕЩАЕМОСТЬ    /    II квартал", 19, muted, True)
label(first, 48, 122, 840, 150, "+25 %", 104, accent, True)
label(first, 52, 298, 850, 66, "С 800 до 1 000 посещений", 42, ink, True)
label(first, 52, 394, 850, 64, "Весь прирост пришёлся на выходные.", 27, ink)

second = deck.slides.add_slide(deck.slide_layouts[6])
label(second, 52, 36, 850, 78, "В выходные посещений вдвое больше", 33, ink, True)
for x, heading in [(52, "Посещения"), (402, "I квартал"), (684, "II квартал")]:
    label(second, x, 161, 248, 48, heading, 22, muted)
for y, name, before, after, tone in [(226, "Будни", "600", "600", ink),
                                     (310, "Выходные", "200", "400", accent)]:
    for x, text in [(52, name), (402, before), (684, after)]:
        label(second, x, y, 264, 64, text, 34, tone, True)
label(second, 52, 446, 856, 56, "Источник данных для примера — учебный набор", 18, muted)
deck.save(feed_attachments_dir + "/visits.pptx")
```

Reopen the delivered attachment, verify both slides and the four counts. Inspect title widths and matching
column starts in a render. If the longest translated title wraps, reserve another line or shorten the title
without changing its claim. For a live talk you could reveal the comparison first and pause before the total.
