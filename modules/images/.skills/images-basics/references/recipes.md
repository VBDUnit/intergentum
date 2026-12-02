<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->

# Recipes

## Make a picture fit a size limit

1. Use `image_info` for width and height.
2. Open the original in the saved Pillow script and call `img.thumbnail((1024, 1024))` to shrink it proportionally.
3. Check the result at delivery size. If needed, crop to the important part of the original and resize that crop. For a square deliverable, select a square crop around the subject before resizing.

## Put a readable label on a busy photo

1. If the label may move, try a quieter part of the photo. Keep it clear of the subject. If the task allows extra height, add a caption area below the photo in your Pillow script.
2. For text that must stay over the photo, draw a backing rectangle and the label with ImageDraw in the same script. The composite is the background the reader will see.
3. Compare the actual export at delivery size. Use a thin outline if it helps. If it closes the openings of small letters, use the backing or move the label. Check a formal contrast requirement on the foreground and background of the actual label.

## Mark several areas

Draw each box with `ImageDraw.Draw(img).rectangle(box, outline="red")`. Check edges and corner positions so the marks point without covering the subject.

## Cut out several pieces

For each box, save `img.crop(box)` under a distinct filename in `output_dir`. Adjust a box in the same script and rerun on the original.
