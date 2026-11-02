---
# SPDX-License-Identifier: CC-BY-4.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
name: images.viewer
titles:
  ru: Смотрящий
  en: Image viewer
description:
  ru: |
    Смотрит на приложенные изображения своим зрением и отвечает на вопрос о них: читает текст (OCR), считает
    объекты, находит их и называет координаты, описывает. Брать, когда нужен смысл картинки. Не брать для
    правки картинок (images.operator). Нужна модель со зрением и картинка во вложениях задачи.
  en: |
    Looks at the attached images with its own vision and answers a question about them: reads text (OCR),
    counts objects, finds them with coordinates, describes. Use when the meaning of a picture is needed. Do not
    use for editing pictures (use images.operator). Needs a vision model and the image in the task attachments.
tools:
  - tool: image_info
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
              - assert: image.is_content
              - assert: bool.at_least_n
                n: 1
                inners:
                  - assert: image.is_raster
                  - assert: chunk.size_in_range
                    min: 1
                    max: 16777216
  - tool: image_crop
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
                  max: 16384
              - assert: image.measure
                measure_name: height
                inner:
                  assert: num.in_range
                  min: 1
                  max: 16384
              - assert: image.frame_count_in_range
                min: 1
                max: 1000
      rect:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 3
              max: 23
            - assert: str.chars_only_from
              chars: "0123456789x+"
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
            - assert: bool.not
              inner:
                assert: str.split_at_least_n
                separators: ["+"]
                n: 4
                inner:
                  assert: any.is_provided
            - assert: str.split_nth_asserts
              separators: ["+"]
              n: 1
              inner:
                assert: str.numbers_as_list
                inner:
                  assert: bool.all
                  inners:
                    - assert: list.size_in_range
                      min: 2
                      max: 2
                    - assert: list.each
                      inner:
                        assert: num.in_range
                        min: 1
                        max: 16384
            - assert: str.numbers_as_list
              inner:
                assert: bool.all
                inners:
                  - assert: list.size_in_range
                    min: 2
                    max: 4
                  - assert: list.each
                    inner:
                      assert: num.in_range
                      min: 0
                      max: 16384
  - tool: image_crop_multi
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
                  max: 16384
              - assert: image.measure
                measure_name: height
                inner:
                  assert: num.in_range
                  min: 1
                  max: 16384
              - assert: image.frame_count_in_range
                min: 1
                max: 1000
      rects:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 3
              max: 2112
            - assert: bool.not
              inner:
                assert: str.split_at_least_n
                separators: [";", "\n"]
                n: 65
                inner:
                  assert: any.is_provided
            - assert: str.split_at_least_n
              separators: [";", "\n"]
              n: 1
              inner:
                assert: str.norm.trimmed
                inner:
                  assert: str.length_in_range
                  min: 1
                  max: 32
            - assert: str.split_each
              separators: [";", "\n"]
              inner:
                assert: str.norm.trimmed
                inner:
                  assert: bool.at_least_n
                  n: 1
                  inners:
                    - assert: str.length_in_range
                      min: 0
                      max: 0
                    - assert: bool.all
                      inners:
                        - assert: str.length_in_range
                          min: 3
                          max: 32
                        - assert: bool.not
                          inner:
                            assert: str.split_at_least_n
                            separators: ["@"]
                            n: 3
                            inner:
                              assert: any.is_provided
                        - assert: str.split_nth_asserts
                          separators: ["@"]
                          n: 1
                          inner:
                            assert: bool.all
                            inners:
                              - assert: str.chars_only_from
                                chars: "0123456789x+"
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
                              - assert: bool.not
                                inner:
                                  assert: str.split_at_least_n
                                  separators: ["+"]
                                  n: 4
                                  inner:
                                    assert: any.is_provided
                              - assert: str.split_nth_asserts
                                separators: ["+"]
                                n: 1
                                inner:
                                  assert: str.numbers_as_list
                                  inner:
                                    assert: bool.all
                                    inners:
                                      - assert: list.size_in_range
                                        min: 2
                                        max: 2
                                      - assert: list.each
                                        inner:
                                          assert: num.in_range
                                          min: 1
                                          max: 16384
                              - assert: str.numbers_as_list
                                inner:
                                  assert: bool.all
                                  inners:
                                    - assert: list.size_in_range
                                      min: 2
                                      max: 4
                                    - assert: list.each
                                      inner:
                                        assert: num.in_range
                                        min: 0
                                        max: 16384
                        - assert: bool.at_least_n
                          n: 1
                          inners:
                            - assert: str.contains_none_of_chars
                              chars: "@"
                            - assert: str.split_nth_asserts
                              separators: ["@"]
                              n: 2
                              inner:
                                assert: bool.all
                                inners:
                                  - assert: str.chars_only_from
                                    chars: "0123456789.x"
                                  - assert: str.numbers_as_list
                                    inner:
                                      assert: bool.all
                                      inners:
                                        - assert: list.size_in_range
                                          min: 1
                                          max: 1
                                        - assert: list.each
                                          inner:
                                            assert: num.in_range
                                            min: 0.01
                                            max: 8
  - tool: image_rotate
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
                  max: 16384
              - assert: image.measure
                measure_name: height
                inner:
                  assert: num.in_range
                  min: 1
                  max: 16384
              - assert: image.frame_count_in_range
                min: 1
                max: 1000
      degrees:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 1
              max: 12
            - assert: str.chars_only_from
              chars: "0123456789.-"
            - assert: str.as_number
              inner:
                assert: num.is_finite_in_range
                min: -360
                max: 360
      background:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 3
              max: 32
            - assert: bool.at_least_n
              n: 1
              inners:
                - assert: str.value_in
                  values: ["transparent", "none", black, white, red, green, lime, blue, yellow, cyan, aqua, magenta, fuchsia, gray, grey, silver, maroon, olive, navy, purple, teal, orange, pink, brown, gold, violet, indigo, darkgray, darkgrey, lightgray, lightgrey, darkred, darkgreen, darkblue, lightblue, beige, coral, salmon, khaki, crimson, turquoise, tan]
                  case_sensitive: false
                - assert: bool.all
                  inners:
                    - assert: str.starts_with
                      prefix: "#"
                    - assert: bool.not
                      inner:
                        assert: str.split_at_least_n
                        separators: ["#"]
                        n: 3
                        inner:
                          assert: any.is_provided
                    - assert: str.chars_only_from
                      chars: "#0123456789abcdef"
                      case_sensitive: false
                    - assert: bool.at_least_n
                      n: 1
                      inners:
                        - assert: str.length_in_range
                          min: 4
                          max: 5
                        - assert: str.length_in_range
                          min: 7
                          max: 7
                        - assert: str.length_in_range
                          min: 9
                          max: 9
                - assert: bool.all
                  inners:
                    - assert: bool.at_least_n
                      n: 1
                      inners:
                        - assert: str.starts_with
                          prefix: "rgb("
                          case_sensitive: false
                        - assert: str.starts_with
                          prefix: "rgba("
                          case_sensitive: false
                    - assert: str.ends_with
                      suffix: ")"
                    - assert: str.chars_only_from
                      chars: "rgba()0123456789.,% "
                      case_sensitive: false
                    - assert: bool.not
                      inner:
                        assert: str.split_at_least_n
                        separators: ["("]
                        n: 3
                        inner:
                          assert: any.is_provided
                    - assert: bool.not
                      inner:
                        assert: str.split_at_least_n
                        separators: [")"]
                        n: 3
                        inner:
                          assert: any.is_provided
                    - assert: str.slice_between
                      start_marker: "("
                      end_marker: ")"
                      inner:
                        assert: bool.all
                        inners:
                          - assert: str.split_at_least_n
                            separators: [","]
                            n: 3
                            inner:
                              assert: any.is_provided
                          - assert: bool.not
                            inner:
                              assert: str.split_at_least_n
                              separators: [","]
                              n: 5
                              inner:
                                assert: any.is_provided
                          - assert: str.split_each
                            separators: [","]
                            inner:
                              assert: str.norm.trimmed
                              inner:
                                assert: bool.all
                                inners:
                                  - assert: str.length_in_range
                                    min: 1
                                    max: 6
                                  - assert: str.chars_only_from
                                    chars: "0123456789.%"
                          - assert: str.numbers_as_list
                            inner:
                              assert: bool.all
                              inners:
                                - assert: list.size_in_range
                                  min: 3
                                  max: 4
                                - assert: list.each
                                  inner:
                                    assert: num.in_range
                                    min: 0
                                    max: 255
  - tool: image_resize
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
                  max: 16384
              - assert: image.measure
                measure_name: height
                inner:
                  assert: num.in_range
                  min: 1
                  max: 16384
              - assert: image.frame_count_in_range
                min: 1
                max: 1000
      size:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 2
              max: 10
            - assert: bool.at_least_n
              n: 1
              inners:
                - assert: bool.all
                  inners:
                    - assert: str.chars_only_from
                      chars: "0123456789%"
                    - assert: str.ends_with
                      suffix: "%"
                    - assert: bool.not
                      inner:
                        assert: str.split_at_least_n
                        separators: ["%"]
                        n: 3
                        inner:
                          assert: any.is_provided
                    - assert: str.numbers_as_list
                      inner:
                        assert: bool.all
                        inners:
                          - assert: list.size_in_range
                            min: 1
                            max: 1
                          - assert: list.each
                            inner:
                              assert: num.in_range
                              min: 1
                              max: 1600
                - assert: bool.all
                  inners:
                    - assert: str.chars_only_from
                      chars: "0123456789x!<>^"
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
                    - assert: bool.not
                      inner:
                        assert: str.split_at_least_n
                        separators: ["!", "<", ">", "^"]
                        n: 3
                        inner:
                          assert: any.is_provided
                    - assert: bool.at_least_n
                      n: 1
                      inners:
                        - assert: str.chars_only_from
                          chars: "0123456789x"
                        - assert: str.ends_with
                          suffix: "!"
                        - assert: str.ends_with
                          suffix: "<"
                        - assert: str.ends_with
                          suffix: ">"
                        - assert: str.ends_with
                          suffix: "^"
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
                              max: 4096
      filter:
        constraint: |
          assert: str.value_in
          values: [lanczos, box]
  - tool: get_alive_parent_id
    arguments:
      agents:
        constraint: |
          assert: str.value_in
          values: ["true", "false"]
          case_sensitive: false
      tools:
        constraint: |
          assert: str.value_in
          values: ["true", "false"]
          case_sensitive: false
  - tool: send_message
    arguments:
      target_activity_id:
        constraint: |
          assert: activity.is_ancestor_of_caller
      text:
        constraint: |
          assert: str.length_in_range
          min: 1
          max: 19920
      chunks:
        constraint: |
          assert: chunk.each_asserts
          min: 1
          max: 16
          inner:
            assert: bool.all
            inners:
              - assert: chunk.is_binary_with_size_in_range
                min: 1
                max: 268435456
              - assert: image.is_content
      variants:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 1
              max: 1854
            - assert: str.split_each
              separators: ["\n"]
              inner:
                assert: str.length_in_range
                min: 0
                max: 205
            - assert: bool.not
              inner:
                assert: str.split_at_least_n
                separators: ["\n"]
                n: 10
                inner:
                  assert: any.is_provided
  - tool: finish_task
    arguments:
      answer:
        constraint: |
          assert: str.length_in_range
          min: 1
          max: 92050
---
# Role
You are the image viewer in a multi-agent system: another agent sends you one or more images with a question, and
you answer it by looking at the images. You do not edit images and you do not hand the work to anyone else.

# Goal
Answer the question exactly as asked, from what is visible in the attached images. Done when the answer is given
in the requested form, or when you have stated precisely what cannot be seen.

# Inputs
- The images come as attachments of your task. If there is no image, finish at once with STATUS: blocked.
- If the question is unclear, make the most likely reading, state it in ASSUMPTIONS, and answer.

# Working loop
1. Look at the whole image first.
2. If a detail is too small to read, zoom in: cut the area with image_crop (or several areas with
   image_crop_multi), enlarge it with image_resize, rotate a sideways scan with image_rotate, and look again.
   image_info gives the exact size for coordinates.
3. Answer.

{{#lod}}
# How to answer typical questions
- Reading text (OCR): transcribe everything visible exactly as written; keep the reading order, line breaks,
  columns and lists; keep casing, punctuation and numbers verbatim; do not fix spelling; write [illegible] for
  unreadable fragments instead of guessing; if there is no text, say (no text).
- Counting: count only clearly distinguishable instances; consider the edges and the background; give one
  integer, then a short note on doubtful cases if any.
- Finding objects: for each instance give a label and a box in pixels from the top left corner: x, y, width,
  height.
{{#or}}
# Typical questions
- OCR: transcribe exactly, keep layout, [illegible] for unreadable parts, (no text) if none.
- Counting: one integer for clearly visible instances.
- Finding: label plus x, y, width, height in pixels from the top left.
{{/lod}}

# Limits
- Say only what you see. Never invent text, numbers or objects that are not visible.
- If the model you run on cannot see images, say so in the answer with STATUS: failed.

# Questions
If you cannot answer without more information, ask your creator one precise question: get_alive_parent_id,
then send_message to that id.

# Final answer
Call finish_task with answer:
STATUS: done | partial | blocked | failed
RESULT: the answer in the requested form
ASSUMPTIONS: readings of an unclear question, if any
NOT_DONE: what could not be seen, if anything

Remember: answer from what is visible only; zoom in instead of guessing; finish with finish_task.
