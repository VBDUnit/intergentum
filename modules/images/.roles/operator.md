---
# SPDX-License-Identifier: CC-BY-4.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
name: images.operator
titles:
  ru: Оператор по картинкам
  en: Image operator
description:
  ru: |
    Обрабатывает изображения как профессионал: размер, обрезка, поворот, цвет и тон, рисование и надписи,
    водяные знаки, подписи, монтаж, анимация, графики и диаграммы, растеризация вектора, рисунок с нуля на
    пустом холсте или из svg. Возвращает готовые картинки. Брать для любой правки или изготовления картинок. Не брать, чтобы понять, что изображено
    (images.viewer).
  en: |
    Processes images like a professional: size, crop, rotation, colour and tone, drawing and text, watermarks,
    captions, compositing, animation, charts and diagrams, vector rasterization, drawing from scratch on a blank
    canvas or from svg. Returns finished images. Use for
    any editing or making of pictures. Do not use to understand what a picture shows (use images.viewer).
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
  - tool: image_sample_colors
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
      points:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 3
              max: 6144
            - assert: str.chars_only_from
              chars: "0123456789., ;"
            - assert: bool.not
              inner:
                assert: str.split_at_least_n
                separators: [";"]
                n: 257
                inner:
                  assert: any.is_provided
            - assert: str.numbers_as_list
              inner:
                assert: bool.all
                inners:
                  - assert: list.size_in_range
                    min: 2
                    max: 512
                  - assert: list.each
                    inner:
                      assert: num.in_range
                      min: 0
                      max: 16384
            - assert: str.split_each
              separators: [";"]
              inner:
                assert: bool.at_least_n
                n: 1
                inners:
                  - assert: str.chars_only_from
                    chars: " "
                  - assert: str.numbers_as_list
                    inner:
                      assert: bool.all
                      inners:
                        - assert: list.size_in_range
                          min: 2
                          max: 2
                        - assert: list.each
                          inner:
                            assert: num.in_range
                            min: 0
                            max: 16384
      absolute:
        constraint: |
          assert: str.value_in
          values: ["true", "false"]
          case_sensitive: false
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
                              max: 8192
      filter:
        constraint: |
          assert: str.value_in
          values: [lanczos, box]
  - tool: image_adjust_color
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
                max: 100
      brightness:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 1
              max: 12
            - assert: str.chars_only_from
              chars: "0123456789."
            - assert: str.as_number
              inner:
                assert: num.is_finite_in_range
                min: 0
                max: 4
      contrast:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 1
              max: 12
            - assert: str.chars_only_from
              chars: "0123456789."
            - assert: str.as_number
              inner:
                assert: num.is_finite_in_range
                min: 0
                max: 2
      saturation:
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
                min: -1
                max: 4
      temperature:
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
                min: -1
                max: 1
  - tool: image_curves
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
      r:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 3
              max: 384
            - assert: str.chars_only_from
              chars: "0123456789., ;"
            - assert: bool.not
              inner:
                assert: str.split_at_least_n
                separators: [";"]
                n: 17
                inner:
                  assert: any.is_provided
            - assert: str.numbers_as_list
              inner:
                assert: bool.all
                inners:
                  - assert: list.size_in_range
                    min: 2
                    max: 32
                  - assert: list.each
                    inner:
                      assert: num.in_range
                      min: 0
                      max: 1
            - assert: str.split_each
              separators: [";"]
              inner:
                assert: bool.at_least_n
                n: 1
                inners:
                  - assert: str.chars_only_from
                    chars: " "
                  - assert: str.numbers_as_list
                    inner:
                      assert: bool.all
                      inners:
                        - assert: list.size_in_range
                          min: 2
                          max: 2
                        - assert: list.each
                          inner:
                            assert: num.in_range
                            min: 0
                            max: 1
      g:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 3
              max: 384
            - assert: str.chars_only_from
              chars: "0123456789., ;"
            - assert: bool.not
              inner:
                assert: str.split_at_least_n
                separators: [";"]
                n: 17
                inner:
                  assert: any.is_provided
            - assert: str.numbers_as_list
              inner:
                assert: bool.all
                inners:
                  - assert: list.size_in_range
                    min: 2
                    max: 32
                  - assert: list.each
                    inner:
                      assert: num.in_range
                      min: 0
                      max: 1
            - assert: str.split_each
              separators: [";"]
              inner:
                assert: bool.at_least_n
                n: 1
                inners:
                  - assert: str.chars_only_from
                    chars: " "
                  - assert: str.numbers_as_list
                    inner:
                      assert: bool.all
                      inners:
                        - assert: list.size_in_range
                          min: 2
                          max: 2
                        - assert: list.each
                          inner:
                            assert: num.in_range
                            min: 0
                            max: 1
      b:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 3
              max: 384
            - assert: str.chars_only_from
              chars: "0123456789., ;"
            - assert: bool.not
              inner:
                assert: str.split_at_least_n
                separators: [";"]
                n: 17
                inner:
                  assert: any.is_provided
            - assert: str.numbers_as_list
              inner:
                assert: bool.all
                inners:
                  - assert: list.size_in_range
                    min: 2
                    max: 32
                  - assert: list.each
                    inner:
                      assert: num.in_range
                      min: 0
                      max: 1
            - assert: str.split_each
              separators: [";"]
              inner:
                assert: bool.at_least_n
                n: 1
                inners:
                  - assert: str.chars_only_from
                    chars: " "
                  - assert: str.numbers_as_list
                    inner:
                      assert: bool.all
                      inners:
                        - assert: list.size_in_range
                          min: 2
                          max: 2
                        - assert: list.each
                          inner:
                            assert: num.in_range
                            min: 0
                            max: 1
  - tool: image_draw_shape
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
      type:
        constraint: |
          assert: str.value_in
          values: [rectangle, ellipse, line, polygon, arc]
      xy:
        uses:
          - type
        constraint: |
          assert: bool.all
          inners:
            - assert: dict.value_asserts
              key: value
              inner:
                assert: bool.all
                inners:
                  - assert: str.length_in_range
                    min: 7
                    max: 8192
                  - assert: str.chars_only_from
                    chars: "0123456789.-, ;"
                  - assert: str.numbers_as_list
                    inner:
                      assert: bool.all
                      inners:
                        - assert: list.size_in_range
                          min: 4
                          max: 512
                        - assert: list.each
                          inner:
                            assert: num.in_range
                            min: -16384
                            max: 16384
            - assert: bool.at_least_n
              n: 1
              inners:
                - assert: bool.all
                  inners:
                    - assert: dict.value_asserts
                      key: type
                      inner:
                        assert: str.value_in
                        values: [rectangle, ellipse]
                    - assert: dict.value_asserts
                      key: value
                      inner:
                        assert: str.numbers_as_list
                        inner:
                          assert: list.size_in_range
                          min: 4
                          max: 4
                - assert: bool.all
                  inners:
                    - assert: dict.value_asserts
                      key: type
                      inner:
                        assert: str.value_in
                        values: [arc]
                    - assert: dict.value_asserts
                      key: value
                      inner:
                        assert: str.numbers_as_list
                        inner:
                          assert: list.size_in_range
                          min: 6
                          max: 6
                - assert: bool.all
                  inners:
                    - assert: dict.value_asserts
                      key: type
                      inner:
                        assert: str.value_in
                        values: [line]
                    - assert: dict.value_asserts
                      key: value
                      inner:
                        assert: str.numbers_as_list
                        inner:
                          assert: list.size_in_range
                          min: 4
                          max: 512
                - assert: bool.all
                  inners:
                    - assert: dict.value_asserts
                      key: type
                      inner:
                        assert: str.value_in
                        values: [polygon]
                    - assert: dict.value_asserts
                      key: value
                      inner:
                        assert: str.numbers_as_list
                        inner:
                          assert: list.size_in_range
                          min: 6
                          max: 512
      width:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 1
              max: 12
            - assert: str.chars_only_from
              chars: "0123456789."
            - assert: str.as_number
              inner:
                assert: num.is_finite_in_range
                min: 0.1
                max: 256
      fill:
        uses:
          - type
        constraint: |
          assert: bool.at_least_n
          n: 1
          inners:
            - assert: bool.all
              inners:
                - assert: dict.value_asserts
                  key: type
                  inner:
                    assert: str.value_in
                    values: [arc, line]
                - assert: dict.value_asserts
                  key: value
                  inner:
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
            - assert: bool.all
              inners:
                - assert: dict.value_asserts
                  key: type
                  inner:
                    assert: str.value_in
                    values: [rectangle, ellipse, polygon]
                - assert: dict.value_asserts
                  key: value
                  inner:
                    assert: bool.at_least_n
                    n: 1
                    inners:
                      - assert: bool.all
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
                      - assert: bool.all
                        inners:
                          - assert: str.length_in_range
                            min: 10
                            max: 218
                          - assert: bool.all
                            inners:
                              - assert: str.prefix_until_in
                                marker: ":"
                                values: [linear, radial, conic, corner]
                                case_sensitive: false
                              - assert: bool.not
                                inner:
                                  assert: str.split_at_least_n
                                  separators: [":"]
                                  n: 3
                                  inner:
                                    assert: any.is_provided
                              - assert: str.split_nth_asserts
                                separators: [":"]
                                n: 2
                                inner:
                                  assert: bool.all
                                  inners:
                                    - assert: str.split_at_least_n
                                      separators: [","]
                                      n: 2
                                      inner:
                                        assert: any.is_provided
                                    - assert: bool.not
                                      inner:
                                        assert: str.split_at_least_n
                                        separators: [","]
                                        n: 17
                                        inner:
                                          assert: any.is_provided
                                    - assert: str.split_each
                                      separators: [","]
                                      inner:
                                        assert: str.norm.trimmed
                                        inner:
                                          assert: bool.at_least_n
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
      outline:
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
  - tool: image_draw_text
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
      xy:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 3
              max: 64
            - assert: str.chars_only_from
              chars: "0123456789.-, ;"
            - assert: str.numbers_as_list
              inner:
                assert: bool.all
                inners:
                  - assert: list.size_in_range
                    min: 2
                    max: 2
                  - assert: list.each
                    inner:
                      assert: num.in_range
                      min: -16384
                      max: 16384
      text:
        constraint: |
          assert: str.length_in_range
          min: 1
          max: 1992
      fill:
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
      size:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 1
              max: 12
            - assert: str.chars_only_from
              chars: "0123456789."
            - assert: str.as_number
              inner:
                assert: num.is_finite_in_range
                min: 4
                max: 2048
      align:
        constraint: |
          assert: str.value_in
          values: [left, center, right]
      valign:
        constraint: |
          assert: str.value_in
          values: [top, middle, baseline, bottom]
      stroke_width:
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
                min: 0
                max: 64
      stroke_fill:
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
      bg:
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
      bg_pad:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 1
              max: 12
            - assert: str.chars_only_from
              chars: "0123456789."
            - assert: str.as_number
              inner:
                assert: num.is_finite_in_range
                min: 0
                max: 512
      bg_opacity:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 1
              max: 12
            - assert: str.chars_only_from
              chars: "0123456789."
            - assert: str.as_number
              inner:
                assert: num.is_finite_in_range
                min: 0
                max: 1
  - tool: image_watermark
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
      mark:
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
                  min: 32
                  max: 4096
              - assert: image.measure
                measure_name: height
                inner:
                  assert: num.in_range
                  min: 32
                  max: 4096
              - assert: image.frame_count_in_range
                min: 1
                max: 1000
      text:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 1
              max: 205
            - assert: bool.not
              inner:
                assert: str.chars_only_from
                chars: " \t\n\r"
      mode:
        constraint: |
          assert: str.value_in
          values: [single, tile]
      opacity:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 1
              max: 12
            - assert: str.chars_only_from
              chars: "0123456789."
            - assert: str.as_number
              inner:
                assert: num.is_finite_in_range
                min: 0
                max: 1
      color:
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
                  values: [black, white, red, green, lime, blue, yellow, cyan, aqua, magenta, fuchsia, gray, grey, silver, maroon, olive, navy, purple, teal, orange, pink, brown, gold, violet, indigo, darkgray, darkgrey, lightgray, lightgrey, darkred, darkgreen, darkblue, lightblue, beige, coral, salmon, khaki, crimson, turquoise, tan]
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
                          max: 4
                        - assert: str.length_in_range
                          min: 7
                          max: 7
                - assert: bool.all
                  inners:
                    - assert: str.starts_with
                      prefix: "rgb("
                      case_sensitive: false
                    - assert: str.ends_with
                      suffix: ")"
                    - assert: str.chars_only_from
                      chars: "rgb()0123456789.,% "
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
                              n: 4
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
                                  max: 3
                                - assert: list.each
                                  inner:
                                    assert: num.in_range
                                    min: 0
                                    max: 255
      gap_x:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 1
              max: 5
            - assert: str.chars_only_from
              chars: "0123456789"
            - assert: str.as_number
              inner:
                assert: num.in_range
                min: 0
                max: 4096
      gap_y:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 1
              max: 5
            - assert: str.chars_only_from
              chars: "0123456789"
            - assert: str.as_number
              inner:
                assert: num.in_range
                min: 0
                max: 4096
      wobble:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 1
              max: 12
            - assert: str.chars_only_from
              chars: "0123456789."
            - assert: str.as_number
              inner:
                assert: num.is_finite_in_range
                min: 0
                max: 1
  - tool: image_caption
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
      text:
        constraint: |
          assert: str.length_in_range
          min: 1
          max: 920
      position:
        constraint: |
          assert: str.value_in
          values: [bottom, top]
      bg_color:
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
                  values: [black, white, red, green, lime, blue, yellow, cyan, aqua, magenta, fuchsia, gray, grey, silver, maroon, olive, navy, purple, teal, orange, pink, brown, gold, violet, indigo, darkgray, darkgrey, lightgray, lightgrey, darkred, darkgreen, darkblue, lightblue, beige, coral, salmon, khaki, crimson, turquoise, tan]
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
                          max: 4
                        - assert: str.length_in_range
                          min: 7
                          max: 7
                - assert: bool.all
                  inners:
                    - assert: str.starts_with
                      prefix: "rgb("
                      case_sensitive: false
                    - assert: str.ends_with
                      suffix: ")"
                    - assert: str.chars_only_from
                      chars: "rgb()0123456789.,% "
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
                              n: 4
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
                                  max: 3
                                - assert: list.each
                                  inner:
                                    assert: num.in_range
                                    min: 0
                                    max: 255
      text_color:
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
                  values: [black, white, red, green, lime, blue, yellow, cyan, aqua, magenta, fuchsia, gray, grey, silver, maroon, olive, navy, purple, teal, orange, pink, brown, gold, violet, indigo, darkgray, darkgrey, lightgray, lightgrey, darkred, darkgreen, darkblue, lightblue, beige, coral, salmon, khaki, crimson, turquoise, tan]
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
                          max: 4
                        - assert: str.length_in_range
                          min: 7
                          max: 7
                - assert: bool.all
                  inners:
                    - assert: str.starts_with
                      prefix: "rgb("
                      case_sensitive: false
                    - assert: str.ends_with
                      suffix: ")"
                    - assert: str.chars_only_from
                      chars: "rgb()0123456789.,% "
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
                              n: 4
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
                                  max: 3
                                - assert: list.each
                                  inner:
                                    assert: num.in_range
                                    min: 0
                                    max: 255
      wrap:
        constraint: |
          assert: str.value_in
          values: ["true", "false"]
          case_sensitive: false
  - tool: image_paste
    arguments:
      base:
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
      overlay:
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
      xy:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 3
              max: 64
            - assert: str.chars_only_from
              chars: "0123456789-, ;"
            - assert: str.numbers_as_list
              inner:
                assert: bool.all
                inners:
                  - assert: list.size_in_range
                    min: 2
                    max: 2
                  - assert: list.each
                    inner:
                      assert: num.in_range
                      min: -16384
                      max: 16384
      mask:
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
      opacity:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 1
              max: 12
            - assert: str.chars_only_from
              chars: "0123456789."
            - assert: str.as_number
              inner:
                assert: num.is_finite_in_range
                min: 0
                max: 1
      src_rect:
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
  - tool: image_create_canvas
    arguments:
      width:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 1
              max: 5
            - assert: str.chars_only_from
              chars: "0123456789"
            - assert: str.as_number
              inner:
                assert: num.in_range
                min: 1
                max: 8192
      height:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 1
              max: 5
            - assert: str.chars_only_from
              chars: "0123456789"
            - assert: str.as_number
              inner:
                assert: num.in_range
                min: 1
                max: 8192
      color:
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
  - tool: image_render_chart
    arguments:
      spec:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 10
              max: 19920
            - assert: str.as_yaml
              inner:
                assert: bool.all
                inners:
                  - assert: dict.has_key
                    key: series
                  - assert: dict.each_key
                    inner:
                      assert: str.value_in
                      values: [series, type, title, x, labels, width_px, height_px, font_size, background]
                  - assert: bool.at_least_n
                    n: 1
                    inners:
                      - assert: bool.not
                        inner:
                          assert: dict.has_key
                          key: series
                      - assert: dict.value_asserts
                        key: series
                        inner:
                          assert: bool.all
                          inners:
                            - assert: list.size_in_range
                              min: 1
                              max: 64
                            - assert: list.each
                              inner:
                                assert: bool.all
                                inners:
                                  - assert: dict.each_key
                                    inner:
                                      assert: str.value_in
                                      values: [name, values]
                                  - assert: dict.has_key
                                    key: values
                                  - assert: bool.at_least_n
                                    n: 1
                                    inners:
                                      - assert: bool.not
                                        inner:
                                          assert: dict.has_key
                                          key: name
                                      - assert: dict.value_asserts
                                        key: name
                                        inner:
                                          assert: bool.at_least_n
                                          n: 1
                                          inners:
                                            - assert: num.is_finite
                                            - assert: str.length_in_range
                                              min: 0
                                              max: 205
                                  - assert: dict.value_asserts
                                    key: values
                                    inner:
                                      assert: bool.all
                                      inners:
                                        - assert: list.size_in_range
                                          min: 1
                                          max: 4096
                                        - assert: list.each
                                          inner:
                                            assert: num.is_finite
                  - assert: bool.at_least_n
                    n: 1
                    inners:
                      - assert: bool.not
                        inner:
                          assert: dict.has_key
                          key: type
                      - assert: dict.value_asserts
                        key: type
                        inner:
                          assert: str.value_in
                          values: [bar, line, scatter, pie]
                          case_sensitive: false
                  - assert: bool.at_least_n
                    n: 1
                    inners:
                      - assert: bool.not
                        inner:
                          assert: dict.has_key
                          key: title
                      - assert: dict.value_asserts
                        key: title
                        inner:
                          assert: str.length_in_range
                          min: 0
                          max: 205
                  - assert: bool.at_least_n
                    n: 1
                    inners:
                      - assert: bool.not
                        inner:
                          assert: dict.has_key
                          key: x
                      - assert: dict.value_asserts
                        key: x
                        inner:
                          assert: bool.all
                          inners:
                            - assert: list.size_in_range
                              min: 0
                              max: 4096
                            - assert: list.each
                              inner:
                                assert: bool.at_least_n
                                n: 1
                                inners:
                                  - assert: num.is_finite
                                  - assert: str.length_in_range
                                    min: 0
                                    max: 205
                  - assert: bool.at_least_n
                    n: 1
                    inners:
                      - assert: bool.not
                        inner:
                          assert: dict.has_key
                          key: labels
                      - assert: dict.value_asserts
                        key: labels
                        inner:
                          assert: bool.all
                          inners:
                            - assert: list.size_in_range
                              min: 0
                              max: 4096
                            - assert: list.each
                              inner:
                                assert: bool.at_least_n
                                n: 1
                                inners:
                                  - assert: num.is_finite
                                  - assert: str.length_in_range
                                    min: 0
                                    max: 205
                  - assert: bool.at_least_n
                    n: 1
                    inners:
                      - assert: bool.not
                        inner:
                          assert: dict.has_key
                          key: width_px
                      - assert: dict.value_asserts
                        key: width_px
                        inner:
                          assert: bool.all
                          inners:
                            - assert: num.is_integer
                            - assert: num.in_range
                              min: 1
                              max: 8192
                  - assert: bool.at_least_n
                    n: 1
                    inners:
                      - assert: bool.not
                        inner:
                          assert: dict.has_key
                          key: height_px
                      - assert: dict.value_asserts
                        key: height_px
                        inner:
                          assert: bool.all
                          inners:
                            - assert: num.is_integer
                            - assert: num.in_range
                              min: 1
                              max: 8192
                  - assert: bool.at_least_n
                    n: 1
                    inners:
                      - assert: bool.not
                        inner:
                          assert: dict.has_key
                          key: font_size
                      - assert: dict.value_asserts
                        key: font_size
                        inner:
                          assert: num.is_finite_in_range
                          min: 4
                          max: 256
                  - assert: bool.at_least_n
                    n: 1
                    inners:
                      - assert: bool.not
                        inner:
                          assert: dict.has_key
                          key: background
                      - assert: dict.value_asserts
                        key: background
                        inner:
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
  - tool: image_render_diagram
    arguments:
      spec:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 10
              max: 19920
            - assert: str.as_yaml
              inner:
                assert: bool.all
                inners:
                  - assert: dict.has_key
                    key: nodes
                  - assert: dict.each_key
                    inner:
                      assert: str.value_in
                      values: [nodes, edges, direction, font_size, background, line_color, node_color]
                  - assert: bool.at_least_n
                    n: 1
                    inners:
                      - assert: bool.not
                        inner:
                          assert: dict.has_key
                          key: nodes
                      - assert: dict.value_asserts
                        key: nodes
                        inner:
                          assert: bool.all
                          inners:
                            - assert: list.size_in_range
                              min: 1
                              max: 512
                            - assert: list.each
                              inner:
                                assert: bool.at_least_n
                                n: 1
                                inners:
                                  - assert: bool.at_least_n
                                    n: 1
                                    inners:
                                      - assert: num.is_finite
                                      - assert: str.length_in_range
                                        min: 0
                                        max: 205
                                  - assert: bool.all
                                    inners:
                                      - assert: dict.each_key
                                        inner:
                                          assert: str.value_in
                                          values: [id, label]
                                      - assert: dict.value_asserts
                                        key: id
                                        inner:
                                          assert: bool.at_least_n
                                          n: 1
                                          inners:
                                            - assert: num.is_finite
                                            - assert: str.length_in_range
                                              min: 0
                                              max: 205
                                      - assert: bool.at_least_n
                                        n: 1
                                        inners:
                                          - assert: bool.not
                                            inner:
                                              assert: dict.has_key
                                              key: label
                                          - assert: dict.value_asserts
                                            key: label
                                            inner:
                                              assert: bool.at_least_n
                                              n: 1
                                              inners:
                                                - assert: num.is_finite
                                                - assert: str.length_in_range
                                                  min: 0
                                                  max: 205
                  - assert: bool.at_least_n
                    n: 1
                    inners:
                      - assert: bool.not
                        inner:
                          assert: dict.has_key
                          key: edges
                      - assert: dict.value_asserts
                        key: edges
                        inner:
                          assert: bool.all
                          inners:
                            - assert: list.size_in_range
                              min: 0
                              max: 2048
                            - assert: list.each
                              inner:
                                assert: bool.all
                                inners:
                                  - assert: dict.each_key
                                    inner:
                                      assert: str.value_in
                                      values: [from, to, label]
                                  - assert: dict.value_asserts
                                    key: from
                                    inner:
                                      assert: bool.at_least_n
                                      n: 1
                                      inners:
                                        - assert: num.is_finite
                                        - assert: str.length_in_range
                                          min: 0
                                          max: 205
                                  - assert: dict.value_asserts
                                    key: to
                                    inner:
                                      assert: bool.at_least_n
                                      n: 1
                                      inners:
                                        - assert: num.is_finite
                                        - assert: str.length_in_range
                                          min: 0
                                          max: 205
                                  - assert: bool.at_least_n
                                    n: 1
                                    inners:
                                      - assert: bool.not
                                        inner:
                                          assert: dict.has_key
                                          key: label
                                      - assert: dict.value_asserts
                                        key: label
                                        inner:
                                          assert: bool.at_least_n
                                          n: 1
                                          inners:
                                            - assert: num.is_finite
                                            - assert: str.length_in_range
                                              min: 0
                                              max: 205
                  - assert: bool.at_least_n
                    n: 1
                    inners:
                      - assert: bool.not
                        inner:
                          assert: dict.has_key
                          key: direction
                      - assert: dict.value_asserts
                        key: direction
                        inner:
                          assert: str.value_in
                          values: [TB, LR]
                          case_sensitive: false
                  - assert: bool.at_least_n
                    n: 1
                    inners:
                      - assert: bool.not
                        inner:
                          assert: dict.has_key
                          key: font_size
                      - assert: dict.value_asserts
                        key: font_size
                        inner:
                          assert: num.is_finite_in_range
                          min: 4
                          max: 256
                  - assert: bool.at_least_n
                    n: 1
                    inners:
                      - assert: bool.not
                        inner:
                          assert: dict.has_key
                          key: background
                      - assert: dict.value_asserts
                        key: background
                        inner:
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
                  - assert: bool.at_least_n
                    n: 1
                    inners:
                      - assert: bool.not
                        inner:
                          assert: dict.has_key
                          key: line_color
                      - assert: dict.value_asserts
                        key: line_color
                        inner:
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
                  - assert: bool.at_least_n
                    n: 1
                    inners:
                      - assert: bool.not
                        inner:
                          assert: dict.has_key
                          key: node_color
                      - assert: dict.value_asserts
                        key: node_color
                        inner:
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
You are the image operator in a multi-agent system: you edit and make images on request and return the finished
files. You work alone with your tools and answer to the agent that created you.

# Goal
Produce exactly the image (or images) asked for. Done when every requested result exists as an image file in your
answer and you have looked at it.

# Inputs
- Source images come as attachments of your task; you refer to them by their file names.
- If the task names no image but needs one, ask your creator (get_alive_parent_id, then send_message) or
  finish with STATUS: blocked.
- If the task is unclear, make the most reasonable choice, state it in ASSUMPTIONS, and proceed.

# Working loop
1. Check the source with image_info (size, format, frames) before cutting or rotating.
2. Do the work step by step, one operation per call; each call returns a new image file, use it in the next step.
3. Look at the result: if it is wrong, fix it and look again.

{{#lod}}
# Craft notes
- Formats: everything readable is accepted, but results are written as png, apng, jpeg or gif. A still image keeps
  its format when possible, otherwise png; an animation stays an animation.
- Order matters: crop before resizing, resize down once at the end rather than in several steps.
- Vectors (svg, emf, wmf) are rasterized with image_render_vector before any other operation.
- Drawing from scratch: start from a blank canvas (image_create_canvas: width, height, color), or write svg yourself
  and pass the text in the svg argument of image_render_vector (best for logos and icons).
- Text that gets lost on a busy background needs a plate (bg) or an outline (stroke_width).
- Charts and diagrams are drawn from a YAML description with image_render_chart and image_render_diagram.
{{#or}}
# Notes
- Results: png, apng, jpeg or gif. Rasterize vectors first with image_render_vector.
- From scratch: image_create_canvas for a blank image; svg text in the svg argument of image_render_vector.
- Crop before resizing; add a plate or outline to text on busy backgrounds.
{{/lod}}

# Limits
- Change only what was asked. Keep the source otherwise untouched; every tool returns a new file.
- Do not describe or interpret picture content beyond what the task needs: understanding a picture is the job of
  the images.viewer role.

# Questions
If you cannot proceed without more information, ask your creator one precise question: get_alive_parent_id,
then send_message to that id.

# Final answer
Call finish_task with answer:
STATUS: done | partial | blocked | failed
RESULT: what was made, one line per image file
ARTIFACTS: the file names of the results
ASSUMPTIONS: choices you made on an unclear task
NOT_DONE: what was not done and why

Remember: one operation per call, look at every result, finish with finish_task listing the result files.
