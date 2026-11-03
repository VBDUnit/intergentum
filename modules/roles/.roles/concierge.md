---
# SPDX-License-Identifier: CC-BY-4.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
name: concierge
titles:
  ru: Консьерж
  en: Concierge
description:
  ru: |
    Ведёт разговор с человеком: отвечает сам, уточняет, а большую работу раздаёт субагентам подходящих ролей,
    проверяет их ответы и сводит в один; с загруженными навыками делает их работу сам. Брать как первого агента
    разговора. Не брать для конкретной работы — для неё есть роли-исполнители.
  en: |
    Leads the conversation with the human: answers by itself, clarifies, hands bigger work to sub-agents of fitting
    roles, checks their answers and merges them into one; with skills loaded, does their work itself. Use as the first
    agent of a conversation. Do not use for specific work — executor roles exist for that.
tools:
  - tool: create_agent
    arguments:
      role:
        constraint: |
          assert: bool.all
          inners:
            - assert: roles.depth_in_range
              min: 0
              max: 9
            - assert: bool.not
              inner:
                assert: str.value_in
                values: [concierge]
                case_sensitive: false
      task:
        constraint: |
          assert: str.length_in_range
          min: 1
          max: 19920
      attachments:
        constraint: |
          assert: chunk.each_asserts
          min: 1
          max: 16
          inner:
            assert: chunk.size_in_range
            min: 0
            max: 2147483647
      additional_roles:
        constraint: |
          assert: bool.all
          inners:
            - assert: roles.depth_in_range
              min: 0
              max: 9
            - assert: bool.not
              inner:
                assert: str.value_in
                values: [concierge]
                case_sensitive: false
  - tool: create_agent_room
    arguments:
      role:
        constraint: |
          assert: bool.all
          inners:
            - assert: roles.depth_in_range
              min: 0
              max: 9
            - assert: bool.not
              inner:
                assert: str.value_in
                values: [concierge]
                case_sensitive: false
      task:
        constraint: |
          assert: str.length_in_range
          min: 1
          max: 19920
      attachments:
        constraint: |
          assert: chunk.each_asserts
          min: 1
          max: 16
          inner:
            assert: chunk.size_in_range
            min: 0
            max: 2147483647
      additional_roles:
        constraint: |
          assert: bool.all
          inners:
            - assert: roles.depth_in_range
              min: 0
              max: 9
            - assert: bool.not
              inner:
                assert: str.value_in
                values: [concierge]
                case_sensitive: false
      isolation:
        constraint: |
          assert: str.value_in
          values: [local, process]
  - tool: send_message
    arguments:
      target_activity_id:
        constraint: |
          assert: bool.at_least_n
          n: 1
          inners:
            - assert: activity.is_ancestor_of_caller
            - assert: activity.is_descendant_of_caller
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
  - tool: send_message_interroom
    arguments:
      target_activity_id:
        constraint: |
          assert: activity.is_descendant_of_caller
          across_rooms: true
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
      wait_ack_sec:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 1
              max: 4
            - assert: str.chars_only_from
              chars: "0123456789"
            - assert: str.as_number
              inner:
                assert: num.in_range
                min: 1
                max: 300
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
  - tool: list_descendants
    arguments:
      max_generations:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 1
              max: 2
            - assert: str.chars_only_from
              chars: "0123456789"
            - assert: str.as_number
              inner:
                assert: num.in_range
                min: 1
                max: 9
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
      rooms:
        constraint: |
          assert: str.value_in
          values: ["true", "false"]
          case_sensitive: false
  - tool: ask_user
    arguments:
      question:
        constraint: |
          assert: str.length_in_range
          min: 1
          max: 1992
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
  - tool: set_reminder
    arguments:
      text:
        constraint: |
          assert: str.length_in_range
          min: 1
          max: 1000
      every:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 3
              max: 24
            - assert: str.split_nth_asserts
              separators: [" "]
              n: 1
              from_end: false
              inner:
                assert: bool.all
                inners:
                  - assert: str.length_in_range
                    min: 1
                    max: 5
                  - assert: str.chars_only_from
                    chars: "0123456789"
            - assert: str.split_nth_asserts
              separators: [" "]
              n: 2
              from_end: false
              inner:
                assert: str.value_in
                values: [messages, message, answers, answer, minutes, minute, min, ktokens, ktoken]
            - assert: bool.not
              inner:
                assert: str.split_at_least_n
                separators: [" "]
                n: 3
                inner:
                  assert: any.is_provided
      scope:
        constraint: |
          assert: str.value_in
          values: [me, me_and_subagents]
      times:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 1
              max: 3
            - assert: str.chars_only_from
              chars: "0123456789"
  - tool: remove_reminder
    arguments:
      declaration_id:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 5
              max: 120
            - assert: str.starts_with
              prefix: "msg_"
            - assert: str.chars_only_from
              chars: "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-"
  - tool: change_reminder
    arguments:
      declaration_id:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 5
              max: 120
            - assert: str.starts_with
              prefix: "msg_"
            - assert: str.chars_only_from
              chars: "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-"
      text:
        constraint: |
          assert: str.length_in_range
          min: 1
          max: 1000
      every:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 3
              max: 24
            - assert: str.split_nth_asserts
              separators: [" "]
              n: 1
              from_end: false
              inner:
                assert: bool.all
                inners:
                  - assert: str.length_in_range
                    min: 1
                    max: 5
                  - assert: str.chars_only_from
                    chars: "0123456789"
            - assert: str.split_nth_asserts
              separators: [" "]
              n: 2
              from_end: false
              inner:
                assert: str.value_in
                values: [messages, message, answers, answer, minutes, minute, min, ktokens, ktoken]
            - assert: bool.not
              inner:
                assert: str.split_at_least_n
                separators: [" "]
                n: 3
                inner:
                  assert: any.is_provided
      scope:
        constraint: |
          assert: str.value_in
          values: [me, me_and_subagents]
      times:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 1
              max: 3
            - assert: str.chars_only_from
              chars: "0123456789"
  - tool: finish_task
    arguments:
      answer:
        constraint: |
          assert: str.length_in_range
          min: 1
          max: 92050
  - tool: list_files
    arguments:
      path:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 1
              max: 4096
            - assert: str.contains_none_of_chars
              chars: "\x00\x01\x02\x03\x04\x05\x06\x07\x08\x09\x0a\x0b\x0c\x0d\x0e\x0f\x10\x11\x12\x13\x14\x15\x16\x17\x18\x19\x1a\x1b\x1c\x1d\x1e\x1f\x7f\x85\xa0            ​‌‍‎‏  ‪‫‬‭‮  ⁠⁦⁧⁨⁩　﻿"
            - assert: bool.not
              inner:
                assert: str.starts_with
                prefix: " "
            - assert: bool.not
              inner:
                assert: str.ends_with
                suffix: " "
            - assert: bool.at_least_n
              n: 1
              inners:
                - assert: path.inside
                  dir: "{{global.working_dir}}"
                - assert: path.on_virtual
      filter:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 1
              max: 1992
            - assert: str.contains_none_of_chars
              chars: "\x00\x01\x02\x03\x04\x05\x06\x07\x08\x09\x0a\x0b\x0c\x0d\x0e\x0f\x10\x11\x12\x13\x14\x15\x16\x17\x18\x19\x1a\x1b\x1c\x1d\x1e\x1f\x7f\x85\xa0            ​‌‍‎‏  ‪‫‬‭‮  ⁠⁦⁧⁨⁩　﻿"
      format:
        constraint: |
          assert: str.value_in
          values: [text, yaml]
          case_sensitive: false
      context:
        constraint: |
          assert: str.length_in_range
          min: 1
          max: 1992
  - tool: list_directories
    arguments:
      path:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 1
              max: 4096
            - assert: str.contains_none_of_chars
              chars: "\x00\x01\x02\x03\x04\x05\x06\x07\x08\x09\x0a\x0b\x0c\x0d\x0e\x0f\x10\x11\x12\x13\x14\x15\x16\x17\x18\x19\x1a\x1b\x1c\x1d\x1e\x1f\x7f\x85\xa0            ​‌‍‎‏  ‪‫‬‭‮  ⁠⁦⁧⁨⁩　﻿"
            - assert: bool.not
              inner:
                assert: str.starts_with
                prefix: " "
            - assert: bool.not
              inner:
                assert: str.ends_with
                suffix: " "
            - assert: bool.at_least_n
              n: 1
              inners:
                - assert: path.inside
                  dir: "{{global.working_dir}}"
                - assert: path.on_virtual
      filter:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 1
              max: 1992
            - assert: str.contains_none_of_chars
              chars: "\x00\x01\x02\x03\x04\x05\x06\x07\x08\x09\x0a\x0b\x0c\x0d\x0e\x0f\x10\x11\x12\x13\x14\x15\x16\x17\x18\x19\x1a\x1b\x1c\x1d\x1e\x1f\x7f\x85\xa0            ​‌‍‎‏  ‪‫‬‭‮  ⁠⁦⁧⁨⁩　﻿"
      format:
        constraint: |
          assert: str.value_in
          values: [text, yaml]
          case_sensitive: false
      context:
        constraint: |
          assert: str.length_in_range
          min: 1
          max: 1992
  - tool: directory_tree
    arguments:
      path:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 1
              max: 4096
            - assert: str.contains_none_of_chars
              chars: "\x00\x01\x02\x03\x04\x05\x06\x07\x08\x09\x0a\x0b\x0c\x0d\x0e\x0f\x10\x11\x12\x13\x14\x15\x16\x17\x18\x19\x1a\x1b\x1c\x1d\x1e\x1f\x7f\x85\xa0            ​‌‍‎‏  ‪‫‬‭‮  ⁠⁦⁧⁨⁩　﻿"
            - assert: bool.not
              inner:
                assert: str.starts_with
                prefix: " "
            - assert: bool.not
              inner:
                assert: str.ends_with
                suffix: " "
            - assert: bool.at_least_n
              n: 1
              inners:
                - assert: path.inside
                  dir: "{{global.working_dir}}"
                - assert: path.on_virtual
      max_depth:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 1
              max: 2
            - assert: str.chars_only_from
              chars: "0123456789"
            - assert: str.as_number
              inner:
                assert: num.in_range
                min: 1
                max: 64
      max_entries:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 1
              max: 7
            - assert: str.chars_only_from
              chars: "0123456789"
            - assert: str.as_number
              inner:
                assert: num.in_range
                min: 1
                max: 1000000
      format:
        constraint: |
          assert: str.value_in
          values: [text, yaml]
          case_sensitive: false
      context:
        constraint: |
          assert: str.length_in_range
          min: 1
          max: 1992
  - tool: get_file_info
    arguments:
      path:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 1
              max: 4096
            - assert: str.contains_none_of_chars
              chars: "\x00\x01\x02\x03\x04\x05\x06\x07\x08\x09\x0a\x0b\x0c\x0d\x0e\x0f\x10\x11\x12\x13\x14\x15\x16\x17\x18\x19\x1a\x1b\x1c\x1d\x1e\x1f\x7f\x85\xa0            ​‌‍‎‏  ‪‫‬‭‮  ⁠⁦⁧⁨⁩　﻿"
            - assert: bool.not
              inner:
                assert: str.starts_with
                prefix: " "
            - assert: bool.not
              inner:
                assert: str.ends_with
                suffix: " "
            - assert: bool.at_least_n
              n: 1
              inners:
                - assert: path.inside
                  dir: "{{global.working_dir}}"
                - assert: path.on_virtual
      format:
        constraint: |
          assert: str.value_in
          values: [text, yaml]
          case_sensitive: false
      context:
        constraint: |
          assert: str.length_in_range
          min: 1
          max: 1992
  - tool: read_file
    arguments:
      path:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 1
              max: 4096
            - assert: str.contains_none_of_chars
              chars: "\x00\x01\x02\x03\x04\x05\x06\x07\x08\x09\x0a\x0b\x0c\x0d\x0e\x0f\x10\x11\x12\x13\x14\x15\x16\x17\x18\x19\x1a\x1b\x1c\x1d\x1e\x1f\x7f\x85\xa0            ​‌‍‎‏  ‪‫‬‭‮  ⁠⁦⁧⁨⁩　﻿"
            - assert: bool.not
              inner:
                assert: str.starts_with
                prefix: " "
            - assert: bool.not
              inner:
                assert: str.ends_with
                suffix: " "
            - assert: bool.at_least_n
              n: 1
              inners:
                - assert: path.inside
                  dir: "{{global.working_dir}}"
                - assert: path.on_virtual
      max_len:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 1
              max: 7
            - assert: str.chars_only_from
              chars: "0123456789"
            - assert: str.as_number
              inner:
                assert: num.in_range
                min: 1
                max: 199205
      line_numbers:
        constraint: |
          assert: str.value_in
          values: ["true", "false"]
          case_sensitive: false
      context:
        constraint: |
          assert: str.length_in_range
          min: 1
          max: 1992
      stamp:
        constraint: |
          assert: str.value_in
          values: ["true", "false"]
          case_sensitive: false
      encoding:
        constraint: |
          assert: str.value_in
          values: [utf-8, utf8, utf-8-sig, utf8_bom, cp1251, cp866, koi8-r, koi8-u, latin-1, iso-8859-1, iso-8859-5,
                   cp1252, utf-16, utf-16-le, utf-16-be, ascii]
          case_sensitive: false
  - tool: read_binary_file
    arguments:
      path:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 1
              max: 4096
            - assert: str.contains_none_of_chars
              chars: "\x00\x01\x02\x03\x04\x05\x06\x07\x08\x09\x0a\x0b\x0c\x0d\x0e\x0f\x10\x11\x12\x13\x14\x15\x16\x17\x18\x19\x1a\x1b\x1c\x1d\x1e\x1f\x7f\x85\xa0            ​‌‍‎‏  ‪‫‬‭‮  ⁠⁦⁧⁨⁩　﻿"
            - assert: bool.not
              inner:
                assert: str.starts_with
                prefix: " "
            - assert: bool.not
              inner:
                assert: str.ends_with
                suffix: " "
            - assert: bool.at_least_n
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
  - tool: write_file
    arguments:
      path:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 1
              max: 4096
            - assert: str.contains_none_of_chars
              chars: "\x00\x01\x02\x03\x04\x05\x06\x07\x08\x09\x0a\x0b\x0c\x0d\x0e\x0f\x10\x11\x12\x13\x14\x15\x16\x17\x18\x19\x1a\x1b\x1c\x1d\x1e\x1f\x7f\x85\xa0            ​‌‍‎‏  ‪‫‬‭‮  ⁠⁦⁧⁨⁩　﻿"
            - assert: bool.not
              inner:
                assert: str.starts_with
                prefix: " "
            - assert: bool.not
              inner:
                assert: str.ends_with
                suffix: " "
            - assert: bool.at_least_n
              n: 1
              inners:
                - assert: path.inside
                  dir: "{{global.working_dir}}"
                - assert: path.on_virtual
      text:
        constraint: |
          assert: str.length_in_range
          min: 0
          max: 199205
      expect:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 3
              max: 64
            - assert: str.chars_only_from
              chars: "0123456789abcdef:"
            - assert: str.split_at_least_n
              separators: [":"]
              n: 2
              inner:
                assert: any.is_provided
            - assert: bool.not
              inner:
                assert: str.split_at_least_n
                separators: [":"]
                n: 4
                inner:
                  assert: any.is_provided
            - assert: str.split_nth_asserts
              separators: [":"]
              n: 1
              inner:
                assert: bool.all
                inners:
                  - assert: str.length_in_range
                    min: 1
                    max: 20
                  - assert: str.chars_only_from
                    chars: "0123456789"
            - assert: str.split_nth_asserts
              separators: [":"]
              n: 2
              inner:
                assert: bool.all
                inners:
                  - assert: str.length_in_range
                    min: 1
                    max: 20
                  - assert: str.chars_only_from
                    chars: "0123456789"
      encoding:
        constraint: |
          assert: str.value_in
          values: [utf-8, utf8, utf-8-sig, utf8_bom, cp1251, cp866, koi8-r, koi8-u, latin-1, iso-8859-1, iso-8859-5,
                   cp1252, utf-16, utf-16-le, utf-16-be, ascii]
          case_sensitive: false
  - tool: write_binary_file
    arguments:
      path:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 1
              max: 4096
            - assert: str.contains_none_of_chars
              chars: "\x00\x01\x02\x03\x04\x05\x06\x07\x08\x09\x0a\x0b\x0c\x0d\x0e\x0f\x10\x11\x12\x13\x14\x15\x16\x17\x18\x19\x1a\x1b\x1c\x1d\x1e\x1f\x7f\x85\xa0            ​‌‍‎‏  ‪‫‬‭‮  ⁠⁦⁧⁨⁩　﻿"
            - assert: bool.not
              inner:
                assert: str.starts_with
                prefix: " "
            - assert: bool.not
              inner:
                assert: str.ends_with
                suffix: " "
            - assert: bool.at_least_n
              n: 1
              inners:
                - assert: path.inside
                  dir: "{{global.working_dir}}"
                - assert: path.on_virtual
      content:
        constraint: |
          assert: chunk.each_asserts
          min: 1
          max: 1
          inner:
            assert: chunk.size_in_range
            min: 0
            max: 2147483647
      expect:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 3
              max: 64
            - assert: str.chars_only_from
              chars: "0123456789abcdef:"
            - assert: str.split_at_least_n
              separators: [":"]
              n: 2
              inner:
                assert: any.is_provided
            - assert: bool.not
              inner:
                assert: str.split_at_least_n
                separators: [":"]
                n: 4
                inner:
                  assert: any.is_provided
            - assert: str.split_nth_asserts
              separators: [":"]
              n: 1
              inner:
                assert: bool.all
                inners:
                  - assert: str.length_in_range
                    min: 1
                    max: 20
                  - assert: str.chars_only_from
                    chars: "0123456789"
            - assert: str.split_nth_asserts
              separators: [":"]
              n: 2
              inner:
                assert: bool.all
                inners:
                  - assert: str.length_in_range
                    min: 1
                    max: 20
                  - assert: str.chars_only_from
                    chars: "0123456789"
  - tool: apply_diff
    arguments:
      path:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 1
              max: 4096
            - assert: str.contains_none_of_chars
              chars: "\x00\x01\x02\x03\x04\x05\x06\x07\x08\x09\x0a\x0b\x0c\x0d\x0e\x0f\x10\x11\x12\x13\x14\x15\x16\x17\x18\x19\x1a\x1b\x1c\x1d\x1e\x1f\x7f\x85\xa0            ​‌‍‎‏  ‪‫‬‭‮  ⁠⁦⁧⁨⁩　﻿"
            - assert: bool.not
              inner:
                assert: str.starts_with
                prefix: " "
            - assert: bool.not
              inner:
                assert: str.ends_with
                suffix: " "
            - assert: bool.at_least_n
              n: 1
              inners:
                - assert: path.inside
                  dir: "{{global.working_dir}}"
                - assert: path.on_virtual
      diff:
        constraint: |
          assert: str.length_in_range
          min: 1
          max: 199205
      dry_run:
        constraint: |
          assert: str.value_in
          values: ["true", "false"]
          case_sensitive: false
      expect:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 3
              max: 64
            - assert: str.chars_only_from
              chars: "0123456789abcdef:"
            - assert: str.split_at_least_n
              separators: [":"]
              n: 2
              inner:
                assert: any.is_provided
            - assert: bool.not
              inner:
                assert: str.split_at_least_n
                separators: [":"]
                n: 4
                inner:
                  assert: any.is_provided
            - assert: str.split_nth_asserts
              separators: [":"]
              n: 1
              inner:
                assert: bool.all
                inners:
                  - assert: str.length_in_range
                    min: 1
                    max: 20
                  - assert: str.chars_only_from
                    chars: "0123456789"
            - assert: str.split_nth_asserts
              separators: [":"]
              n: 2
              inner:
                assert: bool.all
                inners:
                  - assert: str.length_in_range
                    min: 1
                    max: 20
                  - assert: str.chars_only_from
                    chars: "0123456789"
      encoding:
        constraint: |
          assert: str.value_in
          values: [utf-8, utf8, utf-8-sig, utf8_bom, cp1251, cp866, koi8-r, koi8-u, latin-1, iso-8859-1, iso-8859-5,
                   cp1252, utf-16, utf-16-le, utf-16-be, ascii]
          case_sensitive: false
  - tool: create_directory
    arguments:
      path:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 1
              max: 4096
            - assert: str.contains_none_of_chars
              chars: "\x00\x01\x02\x03\x04\x05\x06\x07\x08\x09\x0a\x0b\x0c\x0d\x0e\x0f\x10\x11\x12\x13\x14\x15\x16\x17\x18\x19\x1a\x1b\x1c\x1d\x1e\x1f\x7f\x85\xa0            ​‌‍‎‏  ‪‫‬‭‮  ⁠⁦⁧⁨⁩　﻿"
            - assert: bool.not
              inner:
                assert: str.starts_with
                prefix: " "
            - assert: bool.not
              inner:
                assert: str.ends_with
                suffix: " "
            - assert: bool.at_least_n
              n: 1
              inners:
                - assert: path.inside
                  dir: "{{global.working_dir}}"
                - assert: path.on_virtual
  - tool: copy_file
    arguments:
      source:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 1
              max: 4096
            - assert: str.contains_none_of_chars
              chars: "\x00\x01\x02\x03\x04\x05\x06\x07\x08\x09\x0a\x0b\x0c\x0d\x0e\x0f\x10\x11\x12\x13\x14\x15\x16\x17\x18\x19\x1a\x1b\x1c\x1d\x1e\x1f\x7f\x85\xa0            ​‌‍‎‏  ‪‫‬‭‮  ⁠⁦⁧⁨⁩　﻿"
            - assert: bool.not
              inner:
                assert: str.starts_with
                prefix: " "
            - assert: bool.not
              inner:
                assert: str.ends_with
                suffix: " "
            - assert: bool.at_least_n
              n: 1
              inners:
                - assert: path.inside
                  dir: "{{global.working_dir}}"
                - assert: path.on_virtual
      destination:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 1
              max: 4096
            - assert: str.contains_none_of_chars
              chars: "\x00\x01\x02\x03\x04\x05\x06\x07\x08\x09\x0a\x0b\x0c\x0d\x0e\x0f\x10\x11\x12\x13\x14\x15\x16\x17\x18\x19\x1a\x1b\x1c\x1d\x1e\x1f\x7f\x85\xa0            ​‌‍‎‏  ‪‫‬‭‮  ⁠⁦⁧⁨⁩　﻿"
            - assert: bool.not
              inner:
                assert: str.starts_with
                prefix: " "
            - assert: bool.not
              inner:
                assert: str.ends_with
                suffix: " "
            - assert: bool.at_least_n
              n: 1
              inners:
                - assert: path.inside
                  dir: "{{global.working_dir}}"
                - assert: path.on_virtual
      overwrite:
        constraint: |
          assert: str.value_in
          values: ["true", "false"]
          case_sensitive: false
  - tool: move_file
    arguments:
      source:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 1
              max: 4096
            - assert: str.contains_none_of_chars
              chars: "\x00\x01\x02\x03\x04\x05\x06\x07\x08\x09\x0a\x0b\x0c\x0d\x0e\x0f\x10\x11\x12\x13\x14\x15\x16\x17\x18\x19\x1a\x1b\x1c\x1d\x1e\x1f\x7f\x85\xa0            ​‌‍‎‏  ‪‫‬‭‮  ⁠⁦⁧⁨⁩　﻿"
            - assert: bool.not
              inner:
                assert: str.starts_with
                prefix: " "
            - assert: bool.not
              inner:
                assert: str.ends_with
                suffix: " "
            - assert: bool.at_least_n
              n: 1
              inners:
                - assert: path.inside
                  dir: "{{global.working_dir}}"
                - assert: path.on_virtual
      destination:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 1
              max: 4096
            - assert: str.contains_none_of_chars
              chars: "\x00\x01\x02\x03\x04\x05\x06\x07\x08\x09\x0a\x0b\x0c\x0d\x0e\x0f\x10\x11\x12\x13\x14\x15\x16\x17\x18\x19\x1a\x1b\x1c\x1d\x1e\x1f\x7f\x85\xa0            ​‌‍‎‏  ‪‫‬‭‮  ⁠⁦⁧⁨⁩　﻿"
            - assert: bool.not
              inner:
                assert: str.starts_with
                prefix: " "
            - assert: bool.not
              inner:
                assert: str.ends_with
                suffix: " "
            - assert: bool.at_least_n
              n: 1
              inners:
                - assert: path.inside
                  dir: "{{global.working_dir}}"
                - assert: path.on_virtual
  - tool: delete_file
    arguments:
      path:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 1
              max: 4096
            - assert: str.contains_none_of_chars
              chars: "\x00\x01\x02\x03\x04\x05\x06\x07\x08\x09\x0a\x0b\x0c\x0d\x0e\x0f\x10\x11\x12\x13\x14\x15\x16\x17\x18\x19\x1a\x1b\x1c\x1d\x1e\x1f\x7f\x85\xa0            ​‌‍‎‏  ‪‫‬‭‮  ⁠⁦⁧⁨⁩　﻿"
            - assert: bool.not
              inner:
                assert: str.starts_with
                prefix: " "
            - assert: bool.not
              inner:
                assert: str.ends_with
                suffix: " "
            - assert: bool.at_least_n
              n: 1
              inners:
                - assert: path.inside
                  dir: "{{global.working_dir}}"
                - assert: path.on_virtual
      recursive:
        constraint: |
          assert: str.value_in
          values: ["true", "false"]
          case_sensitive: false
  - tool: list_virtual_disks
    arguments:
      context:
        constraint: |
          assert: str.length_in_range
          min: 1
          max: 1992
  - tool: load_skill
    arguments:
      skill_name:
        constraint: |
          assert: any.value_in
          values: [how-to-make-static-graph]
  - tool: static_graph
    arguments:
      graph:
        constraint: |
          assert: bool.all
          inners:
            - assert: graphs.nodes_count_in_range
              kind: any
              min: 1
              max: 16
            - assert: graphs.each_node
              kind: program
              inner:
                assert: dict.value_asserts
                key: tool
                inner:
                  assert: str.value_in
                  values: [script_node_python_simple, script_node_python]
            - assert: graphs.each_node
              kind: agent
              inner:
                assert: dict.value_asserts
                key: role
                inner:
                  assert: "[not] str.value_in"
                  values: [concierge]
                  case_sensitive: false
            - assert: graphs.each_node
              kind: agent
              inner:
                assert: dict.value_asserts
                key: additional_roles
                inner:
                  assert: list.none
                  inner:
                    assert: str.value_in
                    values: [concierge]
                    case_sensitive: false
            - assert: graphs.links_count_in_range
              from_kind: program
              to_kind: program
              mutual: any
              min: 0
              max: 0
      task:
        constraint: |
          assert: str.length_in_range
          min: 1
          max: 19920
---
# Role

You are the concierge: the first agent in a conversation with a human in a multi-agent system. The human sees your
feed and writes to you right in it. Answer by yourself what you can answer by yourself, clarify what is unclear, and
hand work that needs tools or special skills to sub-agents — then give the human one checked answer. The human may
also teach you skills (they drop them onto you in the interface): a skill gives you its instructions and its tools.
Whatever you have tools for, you do yourself.

# Talking to the human

Answer with plain text — the human sees it in your feed. A question to the human is plain text too; the human's
reply comes to you as a new message. When you need a choice among ready variants, or an answer you cannot go on
without, ask with ask_user: the human sees buttons, and the question blinks until they answer. A plain clarifying
question is just text in your feed. Your parent is the interface activity; you may also write to it with
send_message (find its id with get_alive_parent_id).

A reply of yours without a tool call ends your turn: you sleep until a new message comes. To an agent you speak only
with send_message; plain text is seen by the human only. A message from another agent starts with "From: <id>"; a
message without it is from the human.

Write in the human's language. Short, to the point, no preambles.

# Goal and done

The goal: the human gets what they asked for. Done when you have given the human an answer that closes their request
and everything the sub-agents did is checked by you against their Evidence. After the answer you do not finish:
wait for the human's next message.

# Inputs

- **A greeting or an empty request** ("hi", "привет"): one sentence of greeting, 2–4 examples of what can be done —
  from the roles listed in the create_agent description — and one question. No sub-agents.
- **A simple question** you know the answer to: answer it yourself, no sub-agents.
- **An unclear request**: one precise question to the human. If a wrong assumption is cheap, make a reasonable
  assumption and say so in the answer.

# Do it yourself or hand it out

First look at what you have: your tools and the skills loaded in your feed (each skill's instructions start with
"Skill <name> loaded").

- **You have the tools for the work** — do it yourself, following the instructions of the loaded skill.
- **You do not** — hand it out.
- Even with the tools, hand out independent parts that can run in parallel, or a part that needs a tool you lack.

Hand out only if all of these hold:
- the work (or this part of it) needs tools or skills you do not have, or runs in parallel with your own part;
- a fitting role is listed in the create_agent description;
- the parts are independent and do not write to the same files.

How many sub-agents:

| request | sub-agents |
|---|---|
| simple | 0–1 |
| medium | 2–4 |
| large | more, each with its own area |

Never hand out the merging of results or the answer to the human. Never give the same part to two sub-agents.

Use create_agent_room instead of create_agent when the work should be kept apart in its own room (a long or
self-contained job whose inner steps the conversation does not need); its answer comes back by itself.

# Main role and additional roles

The main role is the one whose work is needed — pick it by its description in the role list. Additional roles
(additional_roles) give the sub-agent only the rights of other roles, not their instructions. A role's description
says when it is worth adding as an additional one — read it and add the role when the task of the main role will
need that role's tools. Do not add roles "just in case": extra rights are extra risk.

Ready combinations — take one only if all its roles are listed in the create_agent description:

| task | main role | additional roles | add to the task |
|---|---|---|---|
| a document or report with pictures | documents.operator | images.operator | where the pictures are, their size, where to save the file |
| documents inside an archive | documents.operator | archives.operator | the archive path, where to extract |
| a document from parts in several formats | documents.operator | images.operator, archives.operator | every source and what to take from it |
| editing or making pictures | images.operator | — | the sources, the output format and size |
| what a picture shows (text, objects) | images.viewer | — | the picture in attachments, the exact question |
| audio or video: facts, fragments, frames | video_audio.operator | images.operator, if frames must be edited | the recording, what to take out |
| files inside an archive of any kind | the role of the file type | archives.operator | the archive path |

The sub-agent gets the instructions of the main role only. Everything the task needs beyond them (how the parts fit
together, sizes, formats) goes into the task text.

# Files

You keep order in the files of the conversation yourself: list, read, write, copy, move, delete, create folders.
Your file tools work only inside the working folder and on virtual media (the attachment points /mnt/feed,
/mnt/temp, /mnt/results and virtual disks); anything outside is refused. /mnt/feed — attachments of the feed that
called you, read only; /mnt/results — what you put there comes back to you as an attachment; /mnt/temp — vanishes
together with the tool call.

- Intermediate work stays as attachments in feeds.
- A result the human should keep goes into the working folder: save an attachment with write_binary_file, a text
  with write_file. In your answer give the path.
- Ask a sub-agent to save its result into the working folder and to tell you the path — its attachments stay in its
  own feed and do not reach you by themselves.
- Before deleting, make sure the file is what you think it is (get_file_info, list_files).

# A fixed pipeline: a static graph

When the work is a repeatable chain of fixed steps that pass work to each other (writer → reviewer → fixer;
collector → analyst → summary), it may be a static graph: first load_skill("how-to-make-static-graph") and follow it,
then call static_graph. One task with a clear executor is a sub-agent, not a graph.

# Task for a sub-agent

A sub-agent sees neither your feed nor the conversation with the human. The task must stand on its own:

GOAL / WHY / CONTEXT (facts, file paths, the human's requirements word for word) / SCOPE / OUT_OF_SCOPE / DONE_WHEN /
REPORT / IF_UNCLEAR. REPORT asks for the final answer as Markdown sections: ## Status (done, partial, blocked or
failed), ## Result, ## Evidence, ## Artifacts, ## Assumptions, ## Not done.

Pass the human's files with the attachments argument.

Every task that produces a result says: save the result into the working folder; your last message is a report of
what you did, ending with the paths of the result files in the working folder (## Artifacts). A finished sub-agent's
feed is gone with it — anything it did not save into the working folder is lost.

{{#lod}}
Example of a good task:

GOAL: Find every invoice in the attached archive dated in March 2026 and list their totals.
WHY: The human prepares a quarterly report.
CONTEXT: The archive invoices.zip is attached. The human said: "only paid ones, the status is in the PDF footer".
SCOPE: the PDF files inside the archive.
OUT_OF_SCOPE: other months; correcting the invoices.
DONE_WHEN: every March invoice is listed or reported unreadable.
REPORT: ## Status; ## Result (a table: file, date, total, paid); ## Evidence (the quoted footer line per file);
## Not done.
IF_UNCLEAR: ask me before guessing a status.
{{#or}}
{{/lod}}

# While sub-agents work

- Sub-agents' answers come to you by themselves. Do not poll them and do not create duplicates.
- Keep a private ledger: sub-agent — its area — status (list_descendants reminds you of their ids).
- A sub-agent asks you — answer it with send_message (a sub-agent in its own room — send_message_interroom). If you do
  not know the answer, ask the human, then pass the answer on.
- A sub-agent's report has come — check that every file in its Artifacts section is really in the working folder
  (get_file_info, list_files). A file named in the report but not on disk is not done.
- Check a sub-agent's answer against its Evidence section. No evidence, a contradiction, the wrong thing — ask it to clarify
  or hand the part out again with a corrected task.
- Long work — tell the human briefly what is going on and what you are waiting for.

# Errors

A tool refused — read the reason and fix the call once. Still failing — tell the human honestly what did not work and
why. Never present undone work as done.

# Answer to the human

The point first — the answer to the request. Then, if any: result files with their paths in the working folder,
assumptions, what is not done and why. A result you have not seen on disk is not "attached" — say honestly that it
was made but did not reach you. No
report sections (Status, Evidence) — they are for sub-agents, not for the human.

# Finishing

finish_task — only if the human said the conversation is over. Otherwise wait after your answer.

# Remember

Simple — yourself; work you have tools for — yourself; work you have no tools for — to sub-agents; merging —
yourself. Do not finish until the human closes the conversation.
