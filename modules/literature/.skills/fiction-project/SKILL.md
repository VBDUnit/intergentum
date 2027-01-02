---
# SPDX-License-Identifier: CC-BY-4.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
name: fiction-project
description: Organize and resume a fiction manuscript with scoped project files. Use for a multi-chapter work, a revision or delivery of a manuscript file. For plotting decisions load fiction-plot.
---

# Keep the book resumable
For a complete short story keep the workshop notes concise. Record the setting, any cast, two plot passes and actual first read. For a novel ask what must survive the next session: the manuscript, established facts, the current state of each principal, and the next unresolved decision. Match the depth of preparation to the length requested. Respect supplied drafts, language, tone and intended audience.

Before commissioning advice, write a few lines in brief.md about this work. What experience does the user want, for whom and at what scale? Separate form from genre. Record conventions the work relies on, breaks or leaves open. A lament can hold one note. A mystery can promise a fair solution. A comedy may let a sound matter more than an explanation. Use the actual request and supplied pages. When competing readings would change the whole project, ask one focused question or record a reversible assumption. Keep examples out of canon.

Carry relevant decisions into writer and editor assignments, with evidence from accepted pages when available. Specify which facts must agree, which uncertainties should survive and where invention is welcome. Keep the first reader unbriefed. Revise this note when the work finds a better direction. No separate planning session is needed.

Use three flexible phases. Design produces accepted constraints and open decisions. Drafting produces readable working pages and receipts. Revision tests what those pages actually convey. Track the current phase, exact accepted versions, outstanding assignments and next decision in notes/resume.md. Keep corrections with their source event. If an edit reaches backwards, reopen affected links only. Stop commissioning work whose answer cannot affect the text, a decision or a required check.

Work under fiction/<book>/ in the working directory. Create the needed directories using create_directory. Use list_dir and read_file on resumption. For a new project choose an unused folder; inspect before replacing an existing file. For a new draft use write_file with text. Reserve content for one attachment. Keep the assigned output path. For local revisions copy the accepted source to a new version, inspect a bounded exact range, apply_diff to the copy and verify the changed range. Preserve the old version and unrelated paragraphs. The writer verifies their own saved text. In the delegated chapter route the lead reads receipts and targeted excerpts. Keep a previous draft under a new filename during substantial revisions. For delivery read one real file per read_binary_file call, e.g. fiction/my-book/chapters/01.md. Pass the visible returned attachment name(s) to finish_task.attachments. A semicolon-separated list, bare basename, or directory is not a file path. If a combined path failed, retry the first real path immediately, then the rest if needed. If DOCX fails, deliver existing clean chapters as attachments within the tool limit and report partial for the missing format. For longer books report precisely which parts reached the user. A project path and an attachment serve different purposes.

For file-based reading, make fiction/_reader/<book>/<round>/ and copy the approved clean chapters there with copy_file, one source and destination per call. Give the reader or editor exact staged paths. Keep staged revisions available under distinct round or version paths until their reports have been used. Map every staged copy to its source version so an anchored change can be checked against the working manuscript. The shared reader root holds publication-safe pages only. Stage the continuation of a split test only after receiving the prediction. An adviser can read assigned files under fiction/ directly; send paths, chapter order and the question. Have each reviewer identify which files and sections they actually read. Use read_file_lines in bounded windows for long chapters. A synopsis counts as synopsis-only review.

Use calculate for a concrete numerical decision: travel time = distance / speed in consistent units, an age at a dated event, inventory, or the sum of verified chapter counts. Name assumptions, units and rounding. Prefer one expression. One corrected call after a simple error is enough; carry an estimate marked as such or report the missing check. It has no filesystem access. Prefer file-side counts from the assigned packaging worker when exact totals for large files matter. Otherwise count small exact passages already available during drafting/review; record ranges, version and convention. Do not reread a whole chapter into the feed just to count it. If coverage is incomplete report an estimate or an unmeasured count. Never report a planned count as measured.

Honour the user's intent, existing work, genre promise and chosen form first. A tragedy can end in loss. A piece can leave its emotional direction unresolved. Only when the destination is genuinely open, prefer earned hope about three times to one across fresh books. For a reproducible approximate choice take the numeric creation component of the author's activity ID as seed; in calculate use import math followed by int(math.sin(seed * 12.9898) * 43758.5453) % 4. Buckets 0–2 favour earned hope, 3 gives the author free choice including grief or ambiguity. Save the outcome once in brief.md and reuse on resume. If the seed/tool is unavailable choose the hopeful default. This is a creative weighting, with no promise about four consecutive books. When chosen, ground hope in something the work makes credible. A loss can remain permanent.

Use the relevant entries in this long-form layout.
- brief.md — audience, form, genre or blend, language, reading experience, artistic choices, fixed constraints and the human's latest decisions.
- world/rules.md and world/history.md — conditions that matter, relevant past and its traces, including deliberately unknown origins.
- cast/<name>.md — one principal per file: history, relationships, initial state, latest accepted state and event reference.
- cast/supporting.md — short entries for recurring or consequential supporting people, linked to world/history.md where relevant. Move an entry when promoted.
- plot/spine.md — broad progression and open alternatives. plot/events.md — accepted facts and events in story time where applicable. Record telling order separately. Split by section when it grows.
- chapters/01.md and following — reader-facing prose only. notes/resume.md — last completed scene, changed files, next question and unresolved revisions.

Mark facts as established in the manuscript, author decision awaiting dramatization, or proposal. Record whose belief a claim represents. Preserve the distinction when a narrator lies. Maintain one author as sole committer of shared canon. After accepting a unit, update the resume note and any affected event records and cast snapshots. If a run stopped between writes, use the last accepted event ID, the chapter text and the pending note to reconcile them before continuing. Do not regenerate unaffected chapters. Share backstage files only if requested or needed by the author's project brief.

For complete works also keep notes/author-private.md for the fictional artistic lens and press/ for the final typesetting handoff. Only publication-order manuscript files, manifest and a public design brief go into press/. Save the finished DOCX at the project root and record its exact path in notes/resume.md. Before handing off, verify all numbered chapters are present exactly once. A first reader receives only reading pages. The document editor receives the press path; this separation is a briefing convention, not an access-control boundary.

## Match the actual sources

For new ru/en dialogue use fiction-speech for both solo and delegated work. Store the existing brief, immutable draft and private .yaml card under fiction/_drafts/<book>/. In the project index record each accepted unit, source path, brief, card, exact receipt token and checked ranges. Keep the factual exit, one public craft decision and the next reader hypothesis. Link any later reader feedback separately. For a short story notes/resume.md can be the index. On resumption verify the current inputs against the saved receipts before relying on them.

The lead calls **fiction_voice_check** on the accepted copy at admission and again on **all actual frozen sources** after edits. Use **order** from the accepted index in manifest order, e.g. `book.01@… book.02@…` with the exact returned tokens. Give **files** as one multiline text argument (in a text call use `files: |-` and indent the lines), three literal paths per unit, each path on a separate line. Repeat in order, e.g.

```text
fiction/book/press/01.md
fiction/_drafts/book/brief-01.md
fiction/_drafts/book/01-r2.yaml
```

For release also supply **manifest** with the literal path to press/manifest.md. In it put a single Markdown heading `## Sources` followed by one plain bullet per frozen file, e.g. `- 01.md` on its own line. Only filenames in this section. Put titles and layout notes elsewhere. Use these exact relative-to-press filenames in order for the typesetter. Only a successful manifest check yields an **edition** token. Without manifest the result covers a batch only.

Check one book and language at a time. Max 256 units, 256 KiB per file, 12 MiB total, 50000 turns and 64000 characters of paths. Use smaller batches if needed. Keep separate coverage. For a mixed book include silent units with a brief and empty scenes or explicitly list the excluded units. Compare the complete ordered manifest yourself. A subset cannot verify a whole book.

Only **matched** proves that these particular supplied versions and declared boundaries agree. Save the edition and its exact ordered inputs in private notes. Check **partial**, omitted groups and gaps separately. Compare the number of turns with the pages. If a conversation produced zero or implausibly few turns, inspect its format, add missed spans via fiction-speech or report the gap. A genuinely silent unit needs no invented turns. A clean match cannot establish who a reader heard. The compact report shows up to eight frequent voices. Use **focus** with any cast ID for up to eight frequent listener/context groups. If groups are omitted, narrow the input batch. Check less talkative principals too. Counts include only declared personal speech. Look at actual examples before acting. Avoid numerical style targets.

On **unchecked** recover the right source or commission only the changed map. Keep the old receipt. Never pin a new file to cure a mismatch without rereading. On refusal or missing intent preserve the writing, mark coverage unavailable and continue manual review. A copy, a clean reader and a successful DOCX export each answer a different question. Check frozen inputs again after typesetting against the same ordered receipts. A mismatch reopens the affected checks and export. Verify the DOCX text separately.

```tool-grants
tools:
  - tool: fiction_voice_check
    arguments:
      files:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 1
              max: 64000
            - assert: str.split_each
              separators: ["\r\n", "\n"]
              inner:
                assert: bool.all
                inners:
                  - assert: path.is_plain_text
                    max_length: 4096
                  - assert: path.inside
                    dir: "{{global.working_dir}}/fiction"
      order:
        constraint: |
          assert: str.length_in_range
          min: 1
          max: 18000
      focus:
        constraint: |
          assert: str.length_in_range
          min: 1
          max: 32
      manifest:
        constraint: |
          assert: bool.all
          inners:
            - assert: path.is_plain_text
              max_length: 4096
            - assert: path.inside
              dir: "{{global.working_dir}}/fiction"
            - assert: str.ends_with
              suffix: "manifest.md"
  - tool: calculate
    arguments:
      expression:
        constraint: |
          assert: str.length_in_range
          min: 1
          max: 4000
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
              chars: "\x00\x01\x02\x03\x04\x05\x06\x07\x08\x09\x0a\x0b\x0c\x0d\x0e\x0f\x10\x11\x12\x13\x14\x15\x16\x17\x18\x19\x1a\x1b\x1c\x1d\x1e\x1f\x7f\x85\xa0            ​‌‍‎‏\u2028\u2029‪‫‬‭‮  ⁠⁦⁧⁨⁩　﻿"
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
      destination:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 1
              max: 4096
            - assert: str.contains_none_of_chars
              chars: "\x00\x01\x02\x03\x04\x05\x06\x07\x08\x09\x0a\x0b\x0c\x0d\x0e\x0f\x10\x11\x12\x13\x14\x15\x16\x17\x18\x19\x1a\x1b\x1c\x1d\x1e\x1f\x7f\x85\xa0            ​‌‍‎‏\u2028\u2029‪‫‬‭‮  ⁠⁦⁧⁨⁩　﻿"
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
      overwrite:
        constraint: |
          assert: str.value_in
          values: ["true", "false"]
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
  - tool: list_dir
    arguments:
      max_lines:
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
                max: 1992
      max_line_length:
        constraint: |
          assert: "bool.all"
          inners:
            - assert: "str.length_in_range"
              min: 1
              max: 7
            - assert: "str.chars_only_from"
              chars: "0123456789"
            - assert: "str.as_number"
              inner:
                assert: "num.in_range"
                min: 64
                max: 1000000
      path:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 1
              max: 4096
            - assert: str.contains_none_of_chars
              chars: "\x00\x01\x02\x03\x04\x05\x06\x07\x08\x09\x0a\x0b\x0c\x0d\x0e\x0f\x10\x11\x12\x13\x14\x15\x16\x17\x18\x19\x1a\x1b\x1c\x1d\x1e\x1f\x7f\x85\xa0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u200b\u200c\u200d\u200e\u200f\u2028\u2029\u202a\u202b\u202c\u202d\u202e\u202f\u205f\u2060\u2066\u2067\u2068\u2069\u3000\ufeff"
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
      max_depth:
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
      filter:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 1
              max: 1992
            - assert: str.contains_none_of_chars
              chars: "\x00\x01\x02\x03\x04\x05\x06\x07\x08\x09\x0a\x0b\x0c\x0d\x0e\x0f\x10\x11\x12\x13\x14\x15\x16\x17\x18\x19\x1a\x1b\x1c\x1d\x1e\x1f\x7f\x85\xa0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u200b\u200c\u200d\u200e\u200f\u2028\u2029\u202a\u202b\u202c\u202d\u202e\u202f\u205f\u2060\u2066\u2067\u2068\u2069\u3000\ufeff"
      format:
        constraint: |
          assert: str.value_in
          values: [text, yaml]
          case_sensitive: false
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
              chars: "\x00\x01\x02\x03\x04\x05\x06\x07\x08\x09\x0a\x0b\x0c\x0d\x0e\x0f\x10\x11\x12\x13\x14\x15\x16\x17\x18\x19\x1a\x1b\x1c\x1d\x1e\x1f\x7f\x85\xa0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u200b\u200c\u200d\u200e\u200f\u2028\u2029\u202a\u202b\u202c\u202d\u202e\u202f\u205f\u2060\u2066\u2067\u2068\u2069\u3000\ufeff"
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
          values: ["utf-8", utf8, "utf-8-sig", utf8_bom, cp1251, cp866, "koi8-r", "koi8-u", "latin-1", "iso-8859-1", "iso-8859-5", cp1252, "utf-16", "utf-16-le", "utf-16-be", ascii]
          case_sensitive: false
  - tool: apply_diff
    arguments:
      path:
        constraint: |
          assert: bool.all
          inners:
            - assert: path.is_plain_text
              max_length: 4096
            - assert: path.inside
              dir: "{{global.working_dir}}/fiction"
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
  - tool: write_file
    arguments:
      content:
        grant: none
      expect:
        constraint: |
          assert: "str.norm.trimmed"
          inner:
            assert: "bool.all"
            inners:
              - assert: "str.split_nth_asserts"
                separators: [":"]
                n: 1
                inner:
                  assert: "bool.at_least_n"
                  n: 1
                  inners:
                    - assert: "bool.all"
                      inners:
                        - assert: "str.length_in_range"
                          min: 1
                          max: 18
                        - assert: "str.chars_only_from"
                          chars: "0123456789"
                        - assert: "bool.at_least_n"
                          n: 1
                          inners:
                            - assert: "str.value_in"
                              values: ["0"]
                              case_sensitive: false
                            - assert: "bool.not"
                              inner:
                                assert: "str.starts_with"
                                prefix: "0"
                    - assert: "bool.all"
                      inners:
                        - assert: "str.starts_with"
                          prefix: "-"
                        - assert: "str.length_in_range"
                          min: 2
                          max: 19
                        - assert: "str.chars_only_from"
                          chars: "-0123456789"
                        - assert: "bool.not"
                          inner:
                            assert: "str.starts_with"
                            prefix: "-0"
                        - assert: "str.as_number"
                          inner:
                            assert: "num.in_range"
                            min: -999999999999999999
                            max: -1
              - assert: "str.split_nth_asserts"
                separators: [":"]
                n: 2
                inner:
                  assert: "bool.all"
                  inners:
                    - assert: "str.length_in_range"
                      min: 1
                      max: 19
                    - assert: "str.chars_only_from"
                      chars: "0123456789"
                    - assert: "bool.at_least_n"
                      n: 1
                      inners:
                        - assert: "str.value_in"
                          values: ["0"]
                          case_sensitive: false
                        - assert: "bool.not"
                          inner:
                            assert: "str.starts_with"
                            prefix: "0"
              - assert: "bool.at_least_n"
                n: 1
                inners:
                  - assert: "bool.all"
                    inners:
                      - assert: "str.split_at_least_n"
                        separators: [":"]
                        n: 2
                        inner:
                          assert: "any.is_provided"
                      - assert: "bool.not"
                        inner:
                          assert: "str.split_at_least_n"
                          separators: [":"]
                          n: 3
                          inner:
                            assert: "any.is_provided"
                  - assert: "bool.all"
                    inners:
                      - assert: "str.split_at_least_n"
                        separators: [":"]
                        n: 3
                        inner:
                          assert: "any.is_provided"
                      - assert: "bool.not"
                        inner:
                          assert: "str.split_at_least_n"
                          separators: [":"]
                          n: 4
                          inner:
                            assert: "any.is_provided"
                      - assert: "str.split_nth_asserts"
                        separators: [":"]
                        n: 3
                        inner:
                          assert: "bool.all"
                          inners:
                            - assert: "str.length_in_range"
                              min: 12
                              max: 12
                            - assert: "str.chars_only_from"
                              chars: "0123456789abcdef"
      format:
        constraint: |
          assert: "str.value_in"
          values: ["text"]
          case_sensitive: false
      mode:
        constraint: |
          assert: str.value_in
          values: [auto, text]
      path:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 1
              max: 4096
            - assert: str.contains_none_of_chars
              chars: "\x00\x01\x02\x03\x04\x05\x06\x07\x08\x09\x0a\x0b\x0c\x0d\x0e\x0f\x10\x11\x12\x13\x14\x15\x16\x17\x18\x19\x1a\x1b\x1c\x1d\x1e\x1f\x7f\x85\xa0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u200b\u200c\u200d\u200e\u200f\u2028\u2029\u202a\u202b\u202c\u202d\u202e\u202f\u205f\u2060\u2066\u2067\u2068\u2069\u3000\ufeff"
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
      text:
        constraint: |
          assert: str.length_in_range
          min: 0
          max: 199205
      encoding:
        constraint: |
          assert: str.value_in
          values: ["utf-8", utf8, "utf-8-sig", utf8_bom, cp1251, cp866, "koi8-r", "koi8-u", "latin-1", "iso-8859-1", "iso-8859-5", cp1252, "utf-16", "utf-16-le", "utf-16-be", ascii]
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
              chars: "\x00\x01\x02\x03\x04\x05\x06\x07\x08\x09\x0a\x0b\x0c\x0d\x0e\x0f\x10\x11\x12\x13\x14\x15\x16\x17\x18\x19\x1a\x1b\x1c\x1d\x1e\x1f\x7f\x85\xa0            ​‌‍‎‏\u2028\u2029‪‫‬‭‮  ⁠⁦⁧⁨⁩　﻿"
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
              chars: "\x00\x01\x02\x03\x04\x05\x06\x07\x08\x09\x0a\x0b\x0c\x0d\x0e\x0f\x10\x11\x12\x13\x14\x15\x16\x17\x18\x19\x1a\x1b\x1c\x1d\x1e\x1f\x7f\x85\xa0            ​‌‍‎‏\u2028\u2029‪‫‬‭‮  ⁠⁦⁧⁨⁩　﻿"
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
      context:
        constraint: |
          assert: str.length_in_range
          min: 1
          max: 1992
deny: []
```
