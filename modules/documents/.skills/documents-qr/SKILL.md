---
# SPDX-License-Identifier: CC-BY-4.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
name: documents-qr
description: Creates a scannable QR image for a link or short text. Use for handouts, slides, posters or a standalone QR attachment. To decode an existing image, load documents-reading.
---
# Make a QR code

If also designing the page, poster or slide around the code, use `documents-design` if available. For a standalone code continue here.

Call `generate_qr(data="https://example.org/report")` with the exact destination. The result is an SVG image attachment. Copy its full attach_ reference into a document tool or the script’s `attachments` argument. In document markup, use its displayed filename. In TyphonHeavy, pass the SVG first and open `attachments[0]["path"]`. Pair a link with a short clickable caption so the digital document also works on the device displaying it.

If a saved script already has access to Codes, call `publish_result(qr.make_image())` to send
the finished image. A raster factory produces PNG and an SVG factory produces SVG.
Use `print(image)` to preview a finished image locally. The QR builder itself is still editable.

Keep the code square, dark on white and surrounded by a quiet zone at least four modules wide. For a projected slide, prefer one code. Use up to three when the audience needs separate destinations, each with a distinct caption. On a 960 × 540 pt slide start at 96–120 pt per side. Scan the finished slide or print at the intended distance and compare the decoded destination with the caption’s link.

```tool-grants
tools:
  - tool: generate_qr
    arguments:
      data:
        constraint: |
          assert: bool.at_least_n
          n: 1
          inners:
            - assert: str.length_in_range
              min: 1
              max: 2953
            - assert: bool.all
              inners:
                - assert: str.length_in_range
                  min: 1
                  max: 4296
                - assert: str.chars_only_from
                  chars: "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ $%*+-./:"
            - assert: bool.all
              inners:
                - assert: str.length_in_range
                  min: 1
                  max: 7089
                - assert: str.chars_only_from
                  chars: "0123456789"
      error_correction:
        constraint: |
          assert: str.value_in
          values: [l, m, q, h]
          case_sensitive: false
      version:
        constraint: |
          assert: bool.at_least_n
          n: 1
          inners:
            - assert: str.length_in_range
              min: 0
              max: 0
            - assert: bool.all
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
                    max: 40
      module_shape:
        constraint: |
          assert: str.value_in
          values: [square, rounded, dot, connected]
          case_sensitive: true
      eye_shape:
        constraint: |
          assert: bool.at_least_n
          n: 1
          inners:
            - assert: str.length_in_range
              min: 0
              max: 0
            - assert: str.value_in
              values: [square, rounded, circle]
              case_sensitive: true
      gradient:
        constraint: |
          assert: bool.at_least_n
          n: 1
          inners:
            - assert: str.length_in_range
              min: 0
              max: 0
            - assert: str.value_in
              values: [amberblue, aurora, copper, dusk, forest, graphite, midnight, ocean, plum, slate, tealrust, wine]
              case_sensitive: false
      logo:
        constraint: |
          assert: bool.at_least_n
          n: 1
          inners:
            - assert: str.length_in_range
              min: 0
              max: 0
            - assert: bool.all
              inners:
                - assert: str.length_in_range
                  min: 1
                  max: 6
                - assert: str.chars_only_from
                  chars: "0123456789."
                - assert: bool.not
                  inner:
                    assert: str.split_at_least_n
                    separators: ["."]
                    n: 3
                    inner:
                      assert: any.is_provided
                - assert: str.as_number
                  inner:
                    assert: num.is_finite_in_range
                    min: 0.01
                    max: 0.39
      frame:
        constraint: |
          assert: bool.at_least_n
          n: 1
          inners:
            - assert: str.length_in_range
              min: 0
              max: 0
            - assert: bool.at_least_n
              n: 1
              inners:
                - assert: str.value_in
                  values: [black, white, red, lime, blue, yellow, cyan, aqua, magenta, fuchsia, silver, gray, grey, maroon, olive, green, purple, teal, navy, orange, pink, brown, gold, indigo, violet, crimson, salmon, coral, tomato, orchid, khaki, beige, ivory, lavender, turquoise, darkblue, darkred, darkgreen, darkcyan, darkorange, darkviolet, darkslategray, midnightblue, steelblue, royalblue, seagreen, forestgreen, whitesmoke, lightgray, lightgrey, dimgray, dimgrey]
                  case_sensitive: false
                - assert: bool.all
                  inners:
                    - assert: str.starts_with
                      prefix: "#"
                    - assert: str.chars_only_from
                      chars: "#0123456789abcdefABCDEF"
                    - assert: bool.not
                      inner:
                        assert: str.split_at_least_n
                        separators: ["#"]
                        n: 3
                        inner:
                          assert: any.is_provided
                    - assert: bool.at_least_n
                      n: 1
                      inners:
                        - assert: str.length_in_range
                          min: 4
                          max: 4
                        - assert: str.length_in_range
                          min: 7
                          max: 7
deny: []
```
