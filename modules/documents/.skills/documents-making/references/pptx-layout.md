<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# PPTX layout

Use `create_document(format="pptx", content=…)` with a `<presentation>` containing `<slide>` elements. Use a
heading and body for a text slide. For custom placement in markup, use a blank slide and give each positioned
shape `left`, `top`, `width` and `height`. Quote attributes and close each tag. Check the returned markup warnings.

## Slide with an image

Use `run_python` with `packages="Documents"` to insert an attached PNG. Call `describe_package(package="Documents")`
and read its PPTX section before using the package. Set `image_path` in `inputs` to the full path of the attachment
under `/mnt/attachments_in_feed_as_files/<your agent id>/`. For a local input file, declare its path for reading in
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
slide.shapes.add_picture(image_path, Pt(48), Pt(104), width=Pt(560))
caption = slide.shapes.add_textbox(Pt(48), Pt(396), Pt(560), Pt(38))
caption.text = "North route, planned stops"
caption.text_frame.paragraphs[0].font.size = Pt(17)
presentation.save(output_dir + "/delivery.pptx")
```

Give the slide a clear title and keep the caption close to the image. The same information in a text-only slide
could use a heading and a short list of stops. Use a figure when its position, shape or comparison helps the reader.
For an editable data chart use a native `<chart>`. Keep its labels and units visible.

If you can see the page image, inspect the actual slide at reading size. Check title, figure, caption, clipping
and overlap. A blank or incomplete area warrants a check of the stored image and its placement, as described
in `documents-reading`.
