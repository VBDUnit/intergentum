---
# SPDX-License-Identifier: CC-BY-4.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
name: images-vector
description: How vector pictures (svg, emf, wmf) behave — svg reaches you as its source text, emf and wmf as a file note, and a picture appears only when you render it explicitly. Use when a task involves svg, emf or wmf.
---

# Vector pictures

## What you see

- **svg** comes to you as text — its XML source. Read the code: shapes, colours and text are all there, and you
  understand them better from the source than from a blurry render.
- **emf** and **wmf** are binary; you see only a note with the file name.
- None of them turns into a picture by itself.

## When you need to see it as a picture

Render it explicitly: `image_render_vector` (alias `image_render_svg`) with an optional `size` such as `800x600`.
You get a png; look at it. emf and wmf are rendered the same way.

svg you write yourself (a logo, an icon, a simple drawing) needs no file: pass the whole text, from `<svg …>` to
`</svg>`, in the `svg` argument of the same tool instead of `image`. Give one of the two, never both.

## Editing

- To change an svg, edit its text and render again to check.
- Processing tools (resize, draw, crop) work on pixels: render the vector first, then process the png.
- A command line also works: `rsvg-convert -w 800 in.svg -o out.png`, or `convert in.svg out.png`.

## Loop

Change the source → render → look → fix.
