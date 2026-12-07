<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->

# Recipes

## Paint a contour with a brush

These fragments run inside a saved Pillow script. Here the contour is a triangle on a transparent canvas.

~~~python
from PIL import Image, ImageDraw

canvas = Image.new("RGBA", (96, 64), (0, 0, 0, 0))
brush = ImageDraw.LinearBrush([(0.0, (25, 85, 145, 255)), (1.0, (25, 85, 145, 0))],
                              (16, 32), (80, 32))
ImageDraw.Draw(canvas).polygon([(8, 8), (88, 32), (8, 56)], fill=brush)
~~~

The vertex list sets the outline. The two brush endpoints set the direction and extent of the fade. Check its appearance over the intended background.

## Apply a correction through a mask

For this example, `source` is an open 8-bit RGB image and `box` bounds the region to change.

~~~python
from PIL import Image, ImageDraw, ImageFilter

mask = Image.new("L", source.size, 0)
ImageDraw.Draw(mask).ellipse(box, fill=255)
mask = mask.filter(ImageFilter.GaussianBlur(2))
red = source.getchannel("R")
lifted = red.point([min(255, v + 30) for v in range(256)])
adjusted = source.putchannel("R", lifted)
result = source.copy()
result.paste(adjusted, (0, 0), mask)
~~~

The 256 entries describe a tone adjustment once for the whole red channel. White selects the correction, black preserves the source and gray mixes them. Check the center, the transition and a detail outside it.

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

For each box, save `img.crop(box)` under a distinct filename in `feed_attachments_dir`. Adjust a box in the same script and rerun on the original.

## Create a tiny PNG from RGB bytes

When a script constructs pixels directly, declare `Pillow` and use `Image.frombytes`. Read the
size and copy while the source is open. Close both images after checking and saving them.

~~~yaml
tool: write_file
path: temp/rgb_check.py
text: |
  from PIL import Image

  source = Image.frombytes("RGB", (2, 1), bytes([255, 0, 0, 0, 255, 0]))
  try:
      copy = source.copy()
      try:
          assert copy.size == (2, 1)
          assert copy.getpixel((0, 0)) == (255, 0, 0)
          assert copy.getpixel((1, 0)) == (0, 255, 0)
          copy.save(feed_attachments_dir + "/rgb-check.png")
      finally:
          copy.close()
          del copy
  finally:
      source.close()
      del source
~~~

~~~yaml
tool: run_python_file
path: temp/rgb_check.py
packages: Pillow
~~~
