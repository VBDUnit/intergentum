---
# SPDX-License-Identifier: CC-BY-4.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
name: triad_probe.web_and_files
titles:
  ru: Роль с вебом и навыком files
  en: Triad probe web_and_files
description:
  ru: |
    Тестовая роль стенда утилиты поверхности прав и триады; ожидание: triad in role: web_search (untrusted, external) + files (confidential). Не для работы.
  en: |
    A test role of the rights surface and triad stand; expected: triad in role: web_search (untrusted, external) + files (confidential). Not for real work.
tools:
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
            assert: chunk.size_in_range
            min: 0
            max: 2147483647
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
  - tool: web_search
    arguments:
      query:
        constraint: |
          assert: str.length_in_range
          min: 1
          max: 300
      attachments:
        constraint: |
          assert: const.false
  - tool: finish_task
    arguments:
      answer:
        uses:
          - attachments
        constraint: |
          assert: bool.all
          inners:
            - assert: dict.value_asserts
              key: value
              inner:
                assert: str.length_in_range
                min: 1
                max: 92050
            - assert: recognizer.text_names_attached
      attachments:
        constraint: |
          assert: chunk.each_asserts
          min: 1
          max: 16
          inner:
            assert: chunk.size_in_range
            min: 0
            max: 2147483647
  - tool: load_skill
    arguments:
      skill_name:
        constraint: |
          assert: str.value_in
          values: [files]
---
# Role

A test role of the rights surface stand. When given a task, call finish_task at once.
