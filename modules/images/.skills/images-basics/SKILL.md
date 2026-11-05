---
# SPDX-License-Identifier: CC-BY-4.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
name: images-basics
description: How to work with pictures here — which formats can be read and which can be written, the order of operations that keeps quality, and the make-look-fix loop. Use before processing, converting or saving any image. Not for answering what a picture shows (use `images-looking`).
---

# Working with images

## The loop: make → look → fix

Every result is a picture, and you can see it. After each step, look at what came out before the next one.

1. Make one change (resize, crop, draw, caption…).
2. Look at the result attached to the answer: is it what was asked? Is text readable, is the subject inside the frame?
3. Fix what is wrong with one more small step, then look again.

Do not chain ten operations blind and check only the end: when something is off you will not know which step broke it.

## What can be read and what can be written

- **Read:** png, apng, jpeg, gif, bmp, dib, tga, qoi, pnm, pcx, ico, tiff, xbm, xpm, and vector svg, emf, wmf.
- **Write:** png, apng, jpeg, gif — only these four.

So: a tiff, tga or bmp you received comes back as png after processing. If the user asks to "save as bmp" or "as
webp", say before you start that the result will be png (or jpeg for photos) — not after.

## Choosing the output format

- **png** — screenshots, diagrams, text, anything with sharp edges or transparency. Lossless.
- **jpeg** — photos without transparency, when size matters. Lossy; every re-save loses a little more.
- **gif** — when the user explicitly wants a gif (256 colours per frame).
- **apng** — animation in full colour; the default for motion.

## Order of operations

- Crop first, then resize: you scale fewer pixels and keep detail where it matters.
- Resize once to the final size; do not shrink and then enlarge.
- Do colour and tone (brightness, contrast, curves) before drawing text and shapes, so your overlays keep exact colours.
- Keep the source; make a new picture for each attempt instead of editing the previous result again and again — jpeg
  in particular degrades with every round.

## Coordinates and colours

- Pixels are counted from the top-left corner, x to the right, y down.
- Colours: `#RRGGBB`, `#RRGGBBAA`, names like `red`, or `transparent`.
- Do not know exact pixels? `image_info` gives the size; `image_sample_colors` reads colours at relative points
  (`0.5,0.5` is the centre).

Step-by-step recipes and good/bad examples: `references/recipes.md`.
