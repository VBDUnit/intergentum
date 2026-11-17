---
# SPDX-License-Identifier: CC-BY-4.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
name: images-animation
description: How animation works here — gif and apng are read frame by frame, motion is written as apng or gif, direction and loops, and why a collage of animations is itself animated. Use when a task touches moving pictures.
---

# Animation

## Tools you get and their limits

- `describe_package` — documentation for the same packages allowed in `run_python.packages`. Before using a
  package, request its overview, then the relevant named `section` for full API details.

- `image_animate` — frames into an apng or gif (direction, loop, duration); `image_frames` — an animation into its
  frames. Other picture tools come with `images-basics`.
- `run_python` with `packages: "Pillow"` — frame-by-frame scripts over the same library.
- `run_shell_command` with `commands:` from apngasm, apngdis, convert.

```tool-grants
tools:
  - tool: image_animate
    arguments:
      frames:
        constraint: |
          assert: bool.at_least_n
          n: 1
          inners:
            - assert: chunk.each_asserts
              min: 1
              max: 1
              inner:
                assert: bool.all
                inners:
                  - assert: chunk.is_binary_with_size_in_range
                    min: 1
                    max: 268435456
                  - assert: image.is_raster
                  - assert: image.measure
                    measure_name: width
                    inner:
                      assert: num.in_range
                      min: 1
                      max: 1024
                  - assert: image.measure
                    measure_name: height
                    inner:
                      assert: num.in_range
                      min: 1
                      max: 1024
                  - assert: image.frame_count_in_range
                    min: 1
                    max: 256
            - assert: chunk.each_asserts
              min: 2
              max: 256
              inner:
                assert: bool.all
                inners:
                  - assert: chunk.is_binary_with_size_in_range
                    min: 1
                    max: 268435456
                  - assert: image.is_raster
                  - assert: image.measure
                    measure_name: width
                    inner:
                      assert: num.in_range
                      min: 1
                      max: 1024
                  - assert: image.measure
                    measure_name: height
                    inner:
                      assert: num.in_range
                      min: 1
                      max: 1024
                  - assert: image.frame_count_in_range
                    min: 1
                    max: 1
      direction:
        constraint: |
          assert: str.value_in
          values: [forward, pingpong]
      loop:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 1
              max: 6
            - assert: str.chars_only_from
              chars: "0123456789"
            - assert: str.as_number
              inner:
                assert: num.in_range
                min: 0
                max: 65535
      duration:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 1
              max: 6
            - assert: str.chars_only_from
              chars: "0123456789"
            - assert: str.as_number
              inner:
                assert: num.in_range
                min: 10
                max: 60000
  - tool: image_frames
    arguments:
      image:
        constraint: |
          assert: chunk.each_asserts
          min: 1
          max: 1
          inner:
            assert: bool.all
            inners:
              - assert: chunk.is_binary_with_size_in_range
                min: 1
                max: 268435456
              - assert: image.is_raster
              - assert: image.measure
                measure_name: width
                inner:
                  assert: num.in_range
                  min: 1
                  max: 4096
              - assert: image.measure
                measure_name: height
                inner:
                  assert: num.in_range
                  min: 1
                  max: 4096
              - assert: image.frame_count_in_range
                min: 1
                max: 256
  - tool: run_python
    arguments:
      script:
        constraint: |
          assert: str.length_in_range
          min: 1
          max: 60000
      packages:
        constraint: |
          assert: str.split_each
          separators: [";"]
          inner:
            assert: bool.at_least_n
            n: 1
            inners:
              - assert: str.length_in_range
                min: 0
                max: 0
              - assert: str.value_in
                values: ["Pillow", " Pillow"]
                case_sensitive: false
      attachments:
        constraint: |
          assert: chunk.each_asserts
          min: 1
          max: 16
          inner:
            assert: chunk.size_in_range
            min: 0
            max: 2147483647
      paths:
        constraint: |
          assert: str.split_each
          separators: ["\n"]
          inner:
            assert: bool.all
            inners:
              - assert: str.length_in_range
                min: 3
                max: 4099
              - assert: str.contains_none_of_chars
                chars: "\x00\x01\x02\x03\x04\x05\x06\x07\x08\x09\x0a\x0b\x0c\x0d\x0e\x0f\x10\x11\x12\x13\x14\x15\x16\x17\x18\x19\x1a\x1b\x1c\x1d\x1e\x1f\x7f\x85\xa0"
              - assert: bool.not
                inner:
                  assert: str.split_at_least_n
                  separators: [" "]
                  n: 3
                  inner:
                    assert: any.is_provided
              - assert: str.suffix_from_last_in
                marker: " "
                values: ["r", "w", "rw"]
              - assert: str.split_nth_asserts
                separators: [" "]
                n: 1
                from_end: false
                inner:
                  assert: bool.at_least_n
                  n: 1
                  inners:
                    - assert: path.inside
                      dir: "{{global.working_dir}}"
                    - assert: path.on_virtual
      inputs:
        constraint: |
          assert: str.length_in_range
          min: 0
          max: 20000
      context:
        constraint: |
          assert: str.length_in_range
          min: 1
          max: 1992
  - tool: describe_package
    arguments:
      package:
        constraint: |
          assert: str.value_in
          values: ["Pillow"]
          case_sensitive: false
      section:
        constraint: |
          assert: str.length_in_range
          min: 1
          max: 1992
      context:
        constraint: |
          assert: str.length_in_range
          min: 1
          max: 1992
  - tool: run_shell_command
    arguments:
      line:
        constraint: |
          assert: str.length_in_range
          min: 1
          max: 4000
      commands:
        constraint: |
          assert: bool.at_least_n
          n: 1
          inners:
            - assert: str.length_in_range
              min: 0
              max: 0
            - assert: str.split_each
              separators: [","]
              inner:
                assert: bool.at_least_n
                n: 1
                inners:
                  - assert: str.length_in_range
                    min: 0
                    max: 0
                  - assert: str.value_in
                    values: ["apngasm", "apngdis", "convert", " apngasm", " apngdis", " convert"]
                    case_sensitive: false
      paths:
        constraint: |
          assert: str.split_each
          separators: ["\n"]
          inner:
            assert: bool.all
            inners:
              - assert: str.length_in_range
                min: 3
                max: 4099
              - assert: str.contains_none_of_chars
                chars: "\x00\x01\x02\x03\x04\x05\x06\x07\x08\x09\x0a\x0b\x0c\x0d\x0e\x0f\x10\x11\x12\x13\x14\x15\x16\x17\x18\x19\x1a\x1b\x1c\x1d\x1e\x1f\x7f\x85\xa0"
              - assert: bool.not
                inner:
                  assert: str.split_at_least_n
                  separators: [" "]
                  n: 3
                  inner:
                    assert: any.is_provided
              - assert: str.suffix_from_last_in
                marker: " "
                values: ["r", "w", "rw"]
              - assert: str.split_nth_asserts
                separators: [" "]
                n: 1
                from_end: false
                inner:
                  assert: bool.at_least_n
                  n: 1
                  inners:
                    - assert: path.inside
                      dir: "{{global.working_dir}}"
                    - assert: path.on_virtual
      context:
        constraint: |
          assert: str.length_in_range
          min: 1
          max: 1992
deny: []
```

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
