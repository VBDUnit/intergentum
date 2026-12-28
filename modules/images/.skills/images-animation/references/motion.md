<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# Motion studies

Start with a small export and a labeled strip of key poses and times. Keep size, framing and timing fixed when comparing two ways to draw the movement.

## Revise a frame in memory

Save this as `temp/agent_example/animation.py` where your role permits it. Use `run_python_file` with `packages: Pillow`. This example holds each color for 400 ms. The tool preview shows the original pair. Only the revised pair goes to the caller.

~~~python
from PIL import Image, ImageSequence, ImageDraw
ink = "green"
first = Image.new("RGB", (48, 32), "red")
second = Image.new("RGB", first.size, "blue")
im = ImageSequence.build([first, second], duration=400, loop=3)
first.close()
second.close()

im.seek(1)
print(im)
ImageDraw.Draw(im).rectangle((0, 0, 47, 31), fill=ink)
assert im.tell() == 1 and im.total_duration == 800
publish_result(im)
im.close()
~~~

Check both frames in the returned attachment. To revise the second color, patch `ink` with `apply_diff` and rerun the saved script. Earlier attachments keep their original pixels.

## Weight

For five equally spaced times in a falling ball, compare vertical center offsets `0, 16, 32, 48, 64` with `0, 4, 16, 36, 64`. The second ball travels farther in each later interval. Draw the final contact with the ball's bottom at the floor. Compare the two versions before adding squash. If the ball squashes, widen it and keep the contact point grounded.

## Intention

A goose sees a seed, draws its head back, pecks and returns. Hold the pose that gives the viewer time to recognize the intention. Let the neck lead the peck if that makes the action clearer. Mark a foot contact on the canvas and track it across the poses. Correct accidental sliding before adding frames.

## Loop

For a uniform revolution in 12 frames, draw 0°, 30°, …, 330°. The seam to 0° continues the same step. Adding 360° gives the shared pose an extra interval. In a swing that slows at the turn, draw smaller increments near the extremes. If the brief asks for a clock's discrete tick, use a steady hold and a distinct jump for each tick.

For an indicator changing color, hold the panel stable if the brief only calls for a local change. Compare the same part of the panel across key frames. Check whether a label, shape or position can make the change recognizable under the intended viewing conditions.
