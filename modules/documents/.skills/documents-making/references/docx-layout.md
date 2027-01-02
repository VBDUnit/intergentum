<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# DOCX layout

In a saved Documents script, use `doctools.create(path, html=markup)` with pseudo-HTML for a styled report, page furniture or a table
that spans pages. Quote attribute values and close every tag. For an existing DOCX, keep its styles and use a
targeted edit if that covers the request.

## Try a new report on one page

Run this with `packages: Documents` and `paths: report-sample.docx rw`. Choose a fresh name in both places. The heading, link and footer each exercise a different part of a Word file.

```python
from docx import Document

path = "report-sample.docx"
markup = '''<document>
<footer><p>Page <page/></p></footer>
<h1 style="border-bottom:1pt solid #C8963E">Delivery update</h1>
<p>Source: <a href="https://example.org/report">Delivery report</a></p>
</document>'''
warnings = doctools.create(path, html=markup)
print("Writer warnings", warnings)
doc = Document(path)
print("Saved heading", doc.paragraphs[0].text)
assert doc.paragraphs[1].hyperlinks[0].url == "https://example.org/report"
publish_result(file=path)
```

Use the returned attachment in `render_page` with `page="1"` and `format="layout"` to check the computed footer number. Check the heading rule on the rendered page. Once the sample meets the requirements, extend the markup in the same script. To change an existing file, open its accepted version as in **Revise paragraph spacing** below.

## Theme and repeating table headings

```html
<document>
<theme accent1="#1B2A4A" accent2="#C8963E" major-font="Georgia" minor-font="Calibri"/>
<header style="color:#1B2A4A">Delivery operations</header>
<footer>Page <page/></footer>
<h1 style="border-bottom:1.5pt solid #C8963E">Delivery update</h1>
<p>Use this table to identify the shipments due this week.</p>
<table style="width:100%">
<thead>
<tr style="background:#E7F0FA"><th>Route</th><th>Load (kg)</th></tr>
</thead>
<tbody>
<tr><td>North</td><td style="text-align:right">140</td></tr>
<tr><td>East</td><td style="text-align:right">120</td></tr>
</tbody>
</table>
</document>
```

Use `<thead>` for repeatable header rows in Word. For a long table, check its headings and the first and last rows
around a page break. Keep units with the column headers. For a routine memo with the same data, a short heading and
two bullets may be enough. Keep the table when the reader needs to compare rows.

## Revise paragraph spacing

If a closing note spills onto another page, inspect the last two pages. Open the latest DOCX in the Documents
package. Identify the first and last paragraphs of the block you want to tighten by inspecting
`[(i, p.text) for i, p in enumerate(doc.paragraphs)]`. Paragraph indices in this Python list start at zero.

For example, if the source entries occupy indices 18 through 26, use the following script with the actual
input path and the indices you found. For a local file, set `source_path = "initial.docx"` and declare
`paths: initial.docx r`. Publish the revised document directly.

```python
import docx
doc = docx.Document(source_path)
for i in range(18, 27):
    fmt = doc.paragraphs[i].paragraph_format
    fmt.line_spacing = 1.3
    fmt.space_before = docx.shared.Pt(1)
    fmt.space_after = docx.shared.Pt(1)
publish_result(doc)
```

This changes the paragraph formatting around the existing text and links. Render the edited copy and check that
where the note lands and whether the references remain legible. If the note still spills over, inspect the
preceding page for a forced break or a large gap before choosing the next edit. Read the references back
to verify their labels and destinations.

## Styles

| Element | Properties |
|---|---|
| `span`, `b`, `i` | `color`, `background` (text highlight), `font-family`, `font-size`, `font-weight`, `font-style`, `text-decoration`, `letter-spacing` |
| `p`, `div`, `h1`–`h6`, `li` | Text properties, paragraph `background`, `border` and its sides, `margin-*`, `text-indent`, `line-height` (a factor such as `1.5`), `text-align`, `page-break-before` or `page-break-after` set to `always` |
| `table` | Text properties, `width` (pt or %), `border` (the grid) |
| `tr` | Text properties, `background` |
| `td`, `th` | Text properties, `background`, `border` and its sides, `padding-*`, `vertical-align`, `text-align` |
| `img` | `width`, `height` |
| `header`, `footer` | Text properties and `text-align`. Put `<page/>` inside for a page number. |
| `shape` | `width`, `height`, `background` (including `linear-gradient(…)`), `border`, `border-radius`, `box-shadow`, `color`, `font-size`, `font-family`, `font-weight`, `text-align` |

- Text properties can pass from a container to its paragraphs or from a table through rows and cells. For a warning
  such as `[IGNORED] docx <span>: style text-align: …`, move the style to the paragraph and verify the result.
  Use inline `style` attributes. `<blockquote>` and `<pre>` are supported.
- `<theme>` sets the palette and fonts. The color slots are `accent1` through `accent6`, `dk1`, `dk2`, `lt1`
  and `lt2`. Headings use `accent1` and `major-font`. Body text uses `minor-font`.
- Colors can be `#RRGGBB`, `#RGB`, `rgb()` or named colors. Length units include `pt`, `mm`, `cm`, `in` and `px`.
- A `<shape>` with width and height can stand in its own paragraph as a title block. With `position:absolute`,
  `left` and `top`, it can cover text. Check clearance on the page if you need an overlay.
- Use `<hr/>` for a line, `<page/>` in the body for a page break, or `<section size="A4-landscape"/>` for a section
  of a different page size. Add a page break when the reader needs it. Check the last paragraph before it.
- To add an attached picture to a DOCX, use the Documents package in `run_python_file`. Open the document with
  `docx.Document(source_path)`, append the picture with `doc.add_picture(image_path)` and give it a caption in the
  next paragraph. Use `publish_result(doc)` on the updated document. Use a native `<chart>` if the data must be
  editable in Word.

## Sections and inherited formatting

- In a Word header or footer, `<page/>` is a page number. For example,
  `<footer><span style="font-size:12pt;color:#1B2A4A"><page/></span></footer>` styles the number.
  Paragraphs and tables in a header or footer follow the order in the markup. Use `<thead>` for table rows
  that should repeat across pages.
- Put a header or footer inside a `<section>` to give that section its own version. The variants are
  `type="default"`, `type="first"` and `type="even"`. Later sections inherit the corresponding version.
  An empty tag such as `<footer type="first"/>` gives that slot an empty footer. Use `first-page="true"`
  on the section to activate the first-page variants explicitly. Supplying a first variant also activates them.
  When even variants are enabled in a new file, an even slot without a version is blank.
- Colors: `#RRGGBB`, `#RGB`, `rgb()`, names (`navy`, `teal`, `orange` …). Lengths: `pt`, `mm`, `cm`, `in`, `px`.
- Properties on a container (`ul`, `ol`, `div`, `table`, `tr`) pass to its paragraphs. Set shared declarations in
  `<style>` and apply them with `class=`. Check the tool's warnings for properties the output format cannot express.

## Revise an existing Word file from a script

Load Documents and look up the `docx_layout` and `office_xml` sections with `describe_package`. In `paths` use
`initial.docx r` and `spaced.docx rw` on separate lines for a source and a copy you reopen. Set
`source = "initial.docx"` and `output = "spaced.docx"` in the script. The example uses a two-paragraph draft
with an empty first-page footer. Reopen the copy to check the heading, border and field before editing a longer block.

```python
from docx import Document
from docx.shared import Pt
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

doc = Document(source)
heading = doc.paragraphs[0]
heading.paragraph_format.keep_with_next = True
doc.sections[0].left_margin = Pt(72)
props = heading.element.get_or_add_pPr()
line = props.get_or_add_pBdr().border_side("bottom")
line.set(qn("w:val"), "single")
line.set(qn("w:sz"), "8")
section = doc.sections[0]
section.different_first_page_header_footer = True
field = OxmlElement("w:fldSimple")
field.set(qn("w:instr"), "PAGE")
section.first_page_footer.paragraphs[0].element.append(field)
table = doc.add_table(rows=1, cols=1)
table.cell(0, 0).text = "Reviewed"
doc.save(output)
check = Document(output)
heading = check.paragraphs[0]
assert heading.paragraph_format.keep_with_next
border = heading.element.find("w:pPr").find("w:pBdr").find("w:bottom")
assert border.get(qn("w:sz")) == "8"
footer = check.sections[0].first_page_footer.paragraphs[0]
assert footer.element.find("w:fldSimple").get(qn("w:instr")) == "PAGE"
assert check.tables[-1].cell(0, 0).text == "Reviewed"
print(heading.text)
publish_result(file=output)
```

For the same border through a document tool,
`edit_document(at="paragraph-border:1", content="border-bottom:1pt solid black", …)`
places it in Word's property order.
For a new footer use `edit_document(at="footer:1:default", content="<p>Page <page/></p>", …)`.
Use `render_page(format="layout", page="2", …)` to check the computed field on the saved page.

For a linked header, `section.header.is_linked_to_previous` reports inheritance.
`section.header.element` inspects the effective part. Editing its paragraph also changes the
header seen by sections sharing that part. To start a separate header, set
`section.header.is_linked_to_previous = False` before writing. To change only section 2,
use `edit_document(at="header:2:default", content="<p>Updated</p>", …)`.
