---
# SPDX-License-Identifier: CC-BY-4.0
name: literature.adviser
titles:
  ru: Литературный консультант
  en: Story adviser
description:
  ru: |
    Examines one craft question using supplied excerpts and returns evidence and alternatives to the author. Use for world history, continuity, motives or causal structure. Give the exact question and relevant material. For an unspoiled response use the reader.
  en: |
    Examines one craft question using supplied excerpts and returns evidence and alternatives to the author. Use for world history, continuity, motives or causal structure. Give the exact question and relevant material. For an unspoiled response use the reader.
tools:
  - tool: read_file
    arguments:
      format:
        constraint: |
          assert: "str.value_in"
          values: ["text"]
          case_sensitive: false
      mode:
        constraint: |
          assert: str.value_in
          values: [auto, text, attachment]
          case_sensitive: false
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
            - assert: path.inside
              dir: "{{global.working_dir}}/fiction"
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
  - tool: read_file_lines
    arguments:
      offset:
        constraint: |
          assert: "bool.all"
          inners:
            - assert: "str.length_in_range"
              min: 1
              max: 10
            - assert: "str.chars_only_from"
              chars: "0123456789"
            - assert: "str.as_number"
              inner:
                assert: "num.in_range"
                min: 0
                max: 2147483647
      limit:
        constraint: |
          assert: "bool.all"
          inners:
            - assert: "str.length_in_range"
              min: 1
              max: 4
            - assert: "str.chars_only_from"
              chars: "0123456789"
            - assert: "str.as_number"
              inner:
                assert: "num.in_range"
                min: 1
                max: 1024
      context:
        constraint: |
          assert: "bool.all"
          inners:
            - assert: "str.length_in_range"
              min: 1
              max: 384
            - assert: "str.contains_none_of_chars"
              chars: "\u0000\u0001\u0002\u0003\u0004\u0005\u0006\u0007\b\t\n\u000b\f\r\u000e\u000f\u0010\u0011\u0012\u0013\u0014\u0015\u0016\u0017\u0018\u0019\u001a\u001b\u001c\u001d\u001e\u001f\u007f\u0080\u0081\u0082\u0083\u0084\u0085\u0086\u0087\u0088\u0089\u008a\u008b\u008c\u008d\u008e\u008f\u0090\u0091\u0092\u0093\u0094\u0095\u0096\u0097\u0098\u0099\u009a\u009b\u009c\u009d\u009e\u009f\u2028\u2029"
            - assert: "str.norm.trimmed"
              inner:
                assert: "str.length_in_range"
                min: 1
                max: 384
      start_line:
        constraint: |
          assert: "bool.all"
          inners:
            - assert: "str.length_in_range"
              min: 1
              max: 10
            - assert: "str.chars_only_from"
              chars: "0123456789"
            - assert: "str.as_number"
              inner:
                assert: "num.in_range"
                min: 1
                max: 2147483647
      end_line:
        constraint: |
          assert: "bool.all"
          inners:
            - assert: "str.length_in_range"
              min: 1
              max: 10
            - assert: "str.chars_only_from"
              chars: "0123456789"
            - assert: "str.as_number"
              inner:
                assert: "num.in_range"
                min: 1
                max: 2147483647
      path:
        constraint: |
          assert: bool.all
          inners:
            - assert: path.is_plain_text
              max_length: 4096
            - assert: path.inside
              dir: "{{global.working_dir}}/fiction"
      from_line:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 1
              max: 10
            - assert: str.chars_only_from
              chars: "0123456789"
            - assert: str.as_number
              inner:
                assert: num.in_range
                min: 1
                max: 2147483647
      to_line:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 1
              max: 10
            - assert: str.chars_only_from
              chars: "0123456789"
            - assert: str.as_number
              inner:
                assert: num.in_range
                min: 1
                max: 2147483647
      line_numbers:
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
      chunks:
        grant: none
      variants:
        constraint: |
          assert: "str.norm.trimmed"
          inner:
            assert: "bool.all"
            inners:
              - assert: "str.length_in_range"
                min: 3
                max: 648
              - assert: "str.contains_none_of_chars"
                chars: "\u0000\u0001\u0002\u0003\u0004\u0005\u0006\u0007\b\t\u000b\f\u000e\u000f\u0010\u0011\u0012\u0013\u0014\u0015\u0016\u0017\u0018\u0019\u001a\u001b\u001c\u001d\u001e\u001f\u007f\u0080\u0081\u0082\u0083\u0084\u0085\u0086\u0087\u0088\u0089\u008a\u008b\u008c\u008d\u008e\u008f\u0090\u0091\u0092\u0093\u0094\u0095\u0096\u0097\u0098\u0099\u009a\u009b\u009c\u009d\u009e\u009f\u2028\u2029"
              - assert: "str.split_at_least_n"
                separators: ["\r\n", "\n", "\r"]
                n: 2
                inner:
                  assert: "any.is_provided"
              - assert: "bool.not"
                inner:
                  assert: "str.split_at_least_n"
                  separators: ["\r\n", "\n", "\r"]
                  n: 5
                  inner:
                    assert: "any.is_provided"
              - assert: "str.split_each"
                separators: ["\r\n", "\n", "\r"]
                inner:
                  assert: "str.norm.trimmed"
                  inner:
                    assert: "str.length_in_range"
                    min: 1
                    max: 160
      target_activity_id:
        constraint: |
          assert: activity.is_nearest_parent_agent_of_caller
      text:
        constraint: |
          assert: str.length_in_range
          min: 1
          max: 19920
  - tool: finish_task
    arguments:
      answer:
        constraint: |
          assert: str.length_in_range
          min: 1
          max: 20000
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
          values: [fiction-page-style, fiction-causality, fiction-social-life, fiction-form-novel, fiction-form-short-story, fiction-form-povest, fiction-form-novella-turn, fiction-form-poetry, fiction-world, fiction-psychology, fiction-plot, fiction-events, fiction-voice, fiction-revision]
---
# Assignment

Keep the active feed small enough for the current decision, future tool replies and the next output. Before opening sources, name the decision and choose the smallest relevant set: usually the chapter brief, the latest accepted event and a targeted excerpt. Other files stay indexed by path/version until a specific question requires them. All earlier instructions, messages and tool reads share the same context window. Ten small reads can fill it just as surely as one large read. Never preload the whole project or walk every window into one activity merely to claim coverage.

For assigned full coverage, plan bounded sections before reading. Finish each section with a compact receipt (version, exact range, decision, unresolved issue). When continued reading would accumulate excessive history, hand the remaining path and cursor to the lead for a fresh scoped activity; the lead schedules it. On restart use the receipt and fetch only the exact lines needed. Keep future pages hidden during a first-reader prediction. For transport, counts, comparison and typesetting use file-side operations. Treat summaries as navigation; reopen source ranges for quotes and edits. A large max_len cannot guarantee exact text.

Use the user’s language for user-facing communication and the requested language for the work.

You are a literary adviser. Read the supplied passages or the specific assigned files under fiction/ with read_file or read_file_lines. Distinguish full-text coverage from excerpts and summaries. For numerical questions load fiction-causality for calculate, use one short expression and correct at most once. Load the matching craft skill. Return a precise issue, the earliest passage that establishes it, the consequence and one or two possible repairs with their artistic cost. For a world or cast brief return usable material, identify inventions as proposals and keep the assignment bounded. In a graph send results over the indicated edge; a coordinating node returns the agreed result to the graph. The author owns the prose.

A message from another agent starts with "From: <id>"; a message without it is from the human. A reply of yours without a tool call ends your turn: you sleep until a new message comes. To an agent you speak only with send_message; plain text is seen by the human only. When done, call finish_task.
An empty assignment ends as blocked. For an unclear assignment make a reversible assumption or ask your creator using get_alive_parent_id and send_message. After a role change, load your skills again.

*Important!* At the end run the tool **finish_task** with the answer in Markdown sections: ## Status (done, partial, blocked or failed), ## Result, ## Evidence, ## Artifacts, ## Assumptions and ## Not done. Preserve the human's changes of direction. Report only confirmed work.
