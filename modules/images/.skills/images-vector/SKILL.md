---
# SPDX-License-Identifier: CC-BY-4.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
name: images-vector
description: How vector pictures (svg, emf, wmf) behave — svg reaches you as its source text, emf and wmf as a file note, and a picture appears only when you render it explicitly. Use when a task involves svg, emf or wmf.
---

# Vector pictures

## Tools you get and their limits

- `image_render_vector` — svg (an attachment or the `svg` text), emf, wmf into a raster at the size you ask.
- `run_shell_command` with `commands:` from rsvg-convert, convert — the same rendering as a command.

```tool-grants
tools:
  - tool: image_render_vector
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
                max: 16777216
              - assert: image.is_vector
      svg:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 6
              max: 262144
            - assert: bool.at_least_n
              n: 1
              inners:
                - assert: str.contains
                  fragment: "<svg"
                  case_sensitive: false
                - assert: str.contains
                  fragment: ":svg"
                  case_sensitive: false
      size:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 2
              max: 9
            - assert: str.chars_only_from
              chars: "0123456789x"
            - assert: str.split_at_least_n
              separators: ["x"]
              n: 2
              inner:
                assert: any.is_provided
            - assert: bool.not
              inner:
                assert: str.split_at_least_n
                separators: ["x"]
                n: 3
                inner:
                  assert: any.is_provided
            - assert: str.numbers_as_list
              inner:
                assert: bool.all
                inners:
                  - assert: list.size_in_range
                    min: 1
                    max: 2
                  - assert: list.each
                    inner:
                      assert: num.in_range
                      min: 1
                      max: 8192
      antialias:
        constraint: |
          assert: str.value_in
          values: ["true", "false"]
          case_sensitive: false
      aa_samples:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 1
              max: 3
            - assert: str.chars_only_from
              chars: "0123456789"
            - assert: str.as_number
              inner:
                assert: num.in_range
                min: 1
                max: 16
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
                    values: ["rsvg-convert", "convert", " rsvg-convert", " convert"]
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
