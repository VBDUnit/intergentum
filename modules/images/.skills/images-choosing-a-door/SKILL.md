---
# SPDX-License-Identifier: CC-BY-4.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
name: images-choosing-a-door
description: Chooses between image tools, ImageMagick commands and the documented Pillow facade for an image operation. Use when several of these interfaces are available and you need to select one. Load images-basics for raster tools and typed RAW conversion.
---

# Choosing a way to work with images

The same image library sits behind three doors. Use the ones you were given; if you have several, pick by the task.

## Flat tools (`image_resize`, `image_crop`, `image_draw_text`, …)

Use for one or two plain steps: resize, crop, rotate, a caption, a rectangle, info about a picture. Nothing to get
wrong in syntax; each call returns the picture so you can look at it.

## Shell commands (`convert`, `identify`, `compare`, `montage`, `rsvg-convert`)

Use for a short pipeline in one line, the way you would write ImageMagick 6:
`convert in.png -resize 50% -rotate 90 out.png`, `identify photo.jpg`, `montage a.png b.png -tile 2x out.png`.
Unknown flags get a clear message; if a flag is not supported, do that step with a tool instead.

## Script (`run_python` with `packages: "Pillow"`)

Use for loops and logic: "for each picture…", "if wider than…", drawing many shapes from data, pixel-level work.
Write it as you would with Pillow: `from PIL import Image, ImageDraw`, `with Image.open(path) as img:`,
`img.resize`, `ImageDraw.Draw(img)`, `img.save(path)`. Everything is forbidden except what the package description
lists (`describe_package("Pillow")`).

## Color diagnostics

Load `images-color-diagnostics` for the measurement workflow. Use `image_color_diagnostics` for one attachment,
`image-scopes` to write a card or plot from a shell pipeline, or `Image.color_scope` to compare structured
readings in a script. Keep the same raster orientation, frame, region and sampling across the calls.

## Rules of thumb

- One or two operations → tool.
- A linear chain of standard operations → command.
- Loops, conditions, computed geometry → script.
- Diagrams and charts from a description or data → `image_render_diagram`, `image_render_chart` (no command or
  script equivalent needed).
- A picture from scratch → a blank canvas from `image_create_canvas` (then draw on it), or svg text in the `svg`
  argument of `image_render_vector`.
- Whatever you choose, look at the result before moving on.
