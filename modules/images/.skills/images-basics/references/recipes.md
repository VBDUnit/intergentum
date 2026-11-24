<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->

# Recipes

## Make a picture fit a size limit

1. Use `image_info` for width and height.
2. Use `image_resize` with `size="1024x1024>"` to shrink only a larger image and keep proportions.
3. Check the result at delivery size. If needed, crop to the important part of the original and resize that crop. Use `1024x1024^` for a crop that must cover the box.

## Put a readable label on a busy photo

1. If the label may move, try a quieter part of the photo. Keep it clear of the subject. If the task allows extra height, try a caption below the photo using `image_caption`.
2. For text that must stay over the photo, test a local backing with `image_draw_text`, for example `fill=white bg=black bg_opacity=0.6 bg_pad=6`. The composite is the background the reader will see.
3. Compare the actual export at delivery size. Use a thin outline if it helps. If it closes the openings of small letters, use the backing or move the label. Check a formal contrast requirement on the foreground and background of the actual label.

## Mark several areas

Use `image_draw_shape` with `type="rectangle"` and an outline for each area. Check edges and corner positions so the marks point without covering the subject.

## Cut out several pieces

Pass one `WxH+X+Y` per line to `image_crop_multi`. Refer to each returned crop by its name.
