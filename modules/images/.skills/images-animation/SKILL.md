---
name: images-animation
description: How animation works here — gif and apng are read frame by frame, motion is written as apng or gif, direction and loops, and why a collage of animations is itself animated. Use when a task touches moving pictures.
---
<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->

# Animation

## Loop: make → look → fix

Build the animation, look at the result (it plays in the answer), then adjust timing or frames and build again.

## Facts

- **Read:** gif and apng with all their frames.
- **Write:** apng (full colour, the default) or gif (256 colours per frame — choose it only when a gif is asked for).
- Every processing tool keeps animation: resizing a gif gives a resized animation, not its first frame.

## Tools

- `image_frames` — split an animation into one picture per frame; each frame has its own name ("take frame 3").
- `image_animate` — build an animation from pictures in the given order:
  - `duration` — milliseconds per frame (100 ms = 10 frames per second);
  - `loop` — how many times to play, `0` = forever;
  - `direction` — `forward`, or `pingpong` to play there and back without a jump.

## Editing one frame

1. `image_frames` to split.
2. Change the frames you need with ordinary tools.
3. `image_animate` with all frames in order to rebuild.
4. Look at the result.

## Collages of animations

When old pictures in the feed are gathered into a collage, animated ones keep moving: frame N of the collage shows
frame N of every source at once. You do not need to do anything for this.
