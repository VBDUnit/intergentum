<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->

# Recipes

## Make a picture fit a size limit

1. `image_info` — read width and height.
2. `image_resize` with `size` = `1024x1024>` — shrink only if larger, keep proportions.
3. Look at the result; if text became unreadable, crop to the important part first and resize again.

Bad: `image_resize size=1024x1024!` on a photo — `!` ignores proportions and stretches faces.
Good: `1024x1024>` (shrink to fit) or `1024x1024^` (cover the box, then crop).

## Put a readable label on a busy photo

1. `image_draw_text` with `stroke_width=2 stroke_fill=black fill=white` — outline keeps letters visible on any
   background.
2. Look. Still lost? Add a plate: `bg=black bg_opacity=0.6 bg_pad=6`.

Bad: plain white text over a sky.
Good: outlined text, or a caption strip with `image_caption` under the picture.

## Mark several areas

1. `image_draw_rectangle` once per area, `outline=red width=3`, no `fill`.
2. Look: rectangles must not cover what they point at.

## Cut out several pieces

`image_crop_multi` with one `WxH+X+Y` per line — you get one picture per piece and can refer to each by its name.
