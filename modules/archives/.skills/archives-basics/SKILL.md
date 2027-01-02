---
# SPDX-License-Identifier: CC-BY-4.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
name: archives-basics
description: How to work with archives here — look before extracting, take only what you need, where extracted files go and how nested archives open. Use for extraction, editing, nested inspection or packing disk folders. For a ZIP of finished attachments prefer archives-packaging when available.
---

# Working with archives

For a content change such as renaming a ZIP member, write a new ZIP from the original in a saved Archives script. Run its path with `run_python_file` and `packages: Archives`. Inspect the result with `archive_list`. For extraction to disk use the workflow below.

## Inspect, choose a destination, extract, verify

1. **Inspect the archive.** For a disk file, use `read_binary_file` from the `files` skill. Pass the full ID of
   the returned attachment as `archive_path` to `archive_tree`. The tool recognizes the format from the bytes, so
   a name ending in `(.zip)` can be left as it is. Use `archive_list` when you need details such as sizes or encryption.
2. **Choose the layout.** For disk extraction, pick one real member and check where it will land: `dest` followed by
   its path in the archive. Use one destination directory per result. Two independent ZIPs with the same internal
   root and disjoint member names can share a destination. Give an archive with several top-level items a directory
   of its own when those items belong together.
3. **Extract.** With `dest` set, `archive_extract` preserves paths under it by default. Set `strip_prefix` to
   remove a shared internal folder while keeping its subfolders. Omit `members` to take everything, or specify
   names or masks such as `docs/*.pdf`. Omit `dest` to receive files as feed attachments.
4. **Verify.** Read the extraction reports for skipped files. For a sequence, compare the actual set of frame names
   with the expected range. If existing names overlap, resolve the conflict before writing the next part.

### Example: two ZIPs form one sequence

Read `zip sequences/part A (.zip)` using `read_binary_file`. Copy its returned ID into `archive_path`.
In the examples, replace `<part A attachment ID>` and `<part B attachment ID>` with those actual IDs:

```yaml
tool: archive_tree
archive_path: <part A attachment ID>
```

Read and inspect part B the same way. Suppose A contains `shot/0000.png` through `shot/0058.png` and B contains
`shot/0059.png` through `shot/0120.png`. Extract A with:

```yaml
tool: archive_extract
archive_path: <part A attachment ID>
dest: zip sequences/result
overwrite: "false"
```

Call `archive_extract` for B using its attachment ID and the same `dest` and `overwrite`. All expected frames
should now be in `zip sequences/result/shot/`. To put the frames directly in `zip sequences/result/`, add
`strip_prefix: shot/` to both calls. Check for every name from `0000.png` through `0120.png`. To rename or
move the result as a whole, load `files` and use `move_file` with a free destination.

## Tools you get and their limits

Write your script once with `write_file` in the temporary folder your role permits (for example, `temp/agent_example/unpack.py`). Run its path with `run_python_file`, `packages: Archives`, and the inputs, attachments and paths it needs. After an error or feedback on the output, inspect the relevant lines with `read_file_lines`, patch the same .py with `apply_diff` and rerun it on the input for that edit.

For a new archive in memory use `z = zipfile.ZipFile(None, "w")`. After adding a member,
`print(z)` previews the ZIP in the tool feed and `publish_result(z)` sends a copy. You can then
add more members. This also works for TAR and TAR.GZ. The completed snapshot must fit the
configured limit (64 MiB by default). For larger archives, disabled snapshots, TAR.BZ2 or TAR.XZ,
finish adding members, call `z.getvalue()`, then `publish_result(z)`. For an archive on disk,
close it and use `publish_result(file=path)` with read access. An archive reader cannot be published.

- `describe_package` — documentation for the same packages allowed in `run_python_file.packages`. Before using a
  package, request its overview, then the relevant named `section` for full API details.

- `archive_tree`, `archive_list`, `archive_test` — look inside; `archive_extract` — take members out (as attachments,
  or to `dest` on disk); `archive_create` — pack attachments or paths. `password` is a secret argument. Paths — the
  working folder or virtual media.
- `run_python_file` with `packages: "Archives"` — script access to zipfile, tarfile, rarfile, py7zr, gzip, bz2 and lzma
  for edits to archive contents. `describe_package` lists the available operations.
- `run_shell_command` — archive commands from zip, unzip, tar, 7z and unrar. List every command used in the line
  in `commands`.

In the shell, `echo --input 1` previews the first selected attachment. To share a file, include `publish_result` in `commands` and run `publish_result --file PATH`.

```tool-grants
tools:
  - tool: archive_list
    arguments:
      archive_path:
        constraint: |
          assert: chunk.each_asserts
          min: 1
          max: 1
          inner:
            assert: bool.all
            inners:
              - assert: chunk.is_binary_with_size_in_range
                min: 8
                max: 4294967296
              - assert: archive.is_supported
      password:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 1
              max: 256
            - assert: str.contains_none_of_chars
              chars: "\x00\x01\x02\x03\x04\x05\x06\x07\x08\x09\x0a\x0b\x0c\x0d\x0e\x0f\x10\x11\x12\x13\x14\x15\x16\x17\x18\x19\x1a\x1b\x1c\x1d\x1e\x1f\x7f"
      recursive:
        constraint: |
          assert: str.value_in
          values: ["true", "false"]
          case_sensitive: false
  - tool: archive_tree
    arguments:
      archive_path:
        constraint: |
          assert: chunk.each_asserts
          min: 1
          max: 1
          inner:
            assert: bool.all
            inners:
              - assert: chunk.is_binary_with_size_in_range
                min: 8
                max: 4294967296
              - assert: archive.is_supported
      password:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 1
              max: 256
            - assert: str.contains_none_of_chars
              chars: "\x00\x01\x02\x03\x04\x05\x06\x07\x08\x09\x0a\x0b\x0c\x0d\x0e\x0f\x10\x11\x12\x13\x14\x15\x16\x17\x18\x19\x1a\x1b\x1c\x1d\x1e\x1f\x7f"
      max_depth:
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
                  max: 2
                - assert: str.chars_only_from
                  chars: "0123456789"
                - assert: str.as_number
                  inner:
                    assert: num.in_range
                    min: 1
                    max: 64
      dirs_only:
        constraint: |
          assert: str.value_in
          values: ["true", "false"]
          case_sensitive: false
      recursive:
        constraint: |
          assert: str.value_in
          values: ["true", "false"]
          case_sensitive: false
  - tool: archive_test
    arguments:
      archive_path:
        constraint: |
          assert: chunk.each_asserts
          min: 1
          max: 1
          inner:
            assert: bool.all
            inners:
              - assert: chunk.is_binary_with_size_in_range
                min: 8
                max: 4294967296
              - assert: archive.is_supported
      password:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 1
              max: 256
            - assert: str.contains_none_of_chars
              chars: "\x00\x01\x02\x03\x04\x05\x06\x07\x08\x09\x0a\x0b\x0c\x0d\x0e\x0f\x10\x11\x12\x13\x14\x15\x16\x17\x18\x19\x1a\x1b\x1c\x1d\x1e\x1f\x7f"
  - tool: archive_extract
    arguments:
      archive_path:
        constraint: |
          assert: chunk.each_asserts
          min: 1
          max: 1
          inner:
            assert: bool.all
            inners:
              - assert: chunk.is_binary_with_size_in_range
                min: 8
                max: 4294967296
              - assert: archive.is_supported
              - assert: bool.at_least_n
                n: 1
                inners:
                  - assert: archive.total_size_matches
                    depth: recursive
                    inner:
                      assert: num.in_range
                      min: 0
                      max: 8589934592
                  - assert: bool.not
                    inner:
                      assert: archive.listable_without_extract
      members:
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
                  max: 262208
                - assert: str.contains_none_of_chars
                  chars: "\x00\x01\x02\x03\x04\x05\x06\x07\x08\x09\x0b\x0c\x0d\x0e\x0f\x10\x11\x12\x13\x14\x15\x16\x17\x18\x19\x1a\x1b\x1c\x1d\x1e\x1f\x7f\x85\u2028\u2029\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"
                - assert: str.split_at_least_n
                  separators: ["\n"]
                  n: 1
                  inner:
                    assert: str.length_in_range
                    min: 1
                    max: 4096
                - assert: bool.not
                  inner:
                    assert: str.split_at_least_n
                    separators: ["\n"]
                    n: 65
                    inner:
                      assert: any.is_provided
                - assert: str.split_each
                  separators: ["\n"]
                  inner:
                    assert: str.length_in_range
                    min: 0
                    max: 4096
      dest:
        uses:
          - archive_path
        constraint: |
          assert: bool.at_least_n
          n: 1
          inners:
            - assert: dict.value_asserts
              key: value
              inner:
                assert: str.length_in_range
                min: 0
                max: 0
            - assert: bool.all
              inners:
                - assert: dict.value_asserts
                  key: value
                  inner:
                    assert: bool.all
                    inners:
                      - assert: path.is_plain_text
                        max_length: 4096
                      - assert: bool.at_least_n
                        n: 1
                        inners:
                          - assert: path.inside
                            dir: "{{global.working_dir}}"
                          - assert: path.on_virtual
                      - assert: bool.not
                        inner:
                          assert: path.is_file
                - assert: dict.value_asserts
                  key: archive_path
                  inner:
                    assert: bool.at_least_n
                    n: 1
                    inners:
                      - assert: archive.member_count_in_range
                        min: 1
                        max: 20000
                        depth: recursive
                      - assert: bool.not
                        inner:
                          assert: archive.listable_without_extract
      password:
        constraint: |
          assert: bool.all
          inners:
            - assert: str.length_in_range
              min: 1
              max: 256
            - assert: str.contains_none_of_chars
              chars: "\x00\x01\x02\x03\x04\x05\x06\x07\x08\x09\x0a\x0b\x0c\x0d\x0e\x0f\x10\x11\x12\x13\x14\x15\x16\x17\x18\x19\x1a\x1b\x1c\x1d\x1e\x1f\x7f"
      overwrite:
        constraint: |
          assert: str.value_in
          values: ["true", "false"]
          case_sensitive: false
      strip_prefix:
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
                  max: 4096
                - assert: str.contains_none_of_chars
                  chars: "\x00\x01\x02\x03\x04\x05\x06\x07\x08\x09\x0b\x0c\x0d\x0e\x0f\x10\x11\x12\x13\x14\x15\x16\x17\x18\x19\x1a\x1b\x1c\x1d\x1e\x1f\x7f\x85\xa0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u200b\u200c\u200d\u200e\u200f\u2028\u2029\u202a\u202b\u202c\u202d\u202e\u202f\u205f\u2060\u2066\u2067\u2068\u2069\u3000\ufeff<>:\"|?*\\\n"
                - assert: bool.not
                  inner:
                    assert: str.starts_with
                    prefix: "/"
                - assert: bool.not
                  inner:
                    assert: str.contains
                    fragment: "//"
                - assert: str.split_each
                  separators: ["/"]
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
                            min: 1
                            max: 255
                          - assert: bool.not
                            inner:
                              assert: str.ends_with
                              suffix: "."
                          - assert: bool.not
                            inner:
                              assert: str.ends_with
                              suffix: " "
                          - assert: bool.not
                            inner:
                              assert: str.value_in
                              values: [con, prn, aux, nul, com1, com2, com3, com4, com5, com6, com7, com8, com9, lpt1, lpt2, lpt3, lpt4, lpt5, lpt6, lpt7, lpt8, lpt9]
                              case_sensitive: false
                          - assert: bool.not
                            inner:
                              assert: str.prefix_until_in
                              marker: "."
                              values: [con, prn, aux, nul, com1, com2, com3, com4, com5, com6, com7, com8, com9, lpt1, lpt2, lpt3, lpt4, lpt5, lpt6, lpt7, lpt8, lpt9]
                              case_sensitive: false
  - tool: archive_create
    arguments:
      files:
        constraint: |
          assert: chunk.each_asserts
          min: 1
          max: 64
          inner:
            assert: chunk.size_in_range
            min: 0
            max: 536870912
      paths:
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
                  max: 262208
                - assert: str.contains_none_of_chars
                  chars: "\x00\x01\x02\x03\x04\x05\x06\x07\x08\x09\x0b\x0c\x0d\x0e\x0f\x10\x11\x12\x13\x14\x15\x16\x17\x18\x19\x1a\x1b\x1c\x1d\x1e\x1f\x7f\x85\xa0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u200b\u200c\u200d\u200e\u200f\u2028\u2029\u202a\u202b\u202c\u202d\u202e\u202f\u205f\u2060\u2066\u2067\u2068\u2069\u3000\ufeff"
                - assert: str.split_at_least_n
                  separators: ["\n"]
                  n: 1
                  inner:
                    assert: str.length_in_range
                    min: 1
                    max: 4096
                - assert: bool.not
                  inner:
                    assert: str.split_at_least_n
                    separators: ["\n"]
                    n: 65
                    inner:
                      assert: any.is_provided
                - assert: str.split_each
                  separators: ["\n"]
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
                            min: 1
                            max: 4096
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
      names:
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
                  max: 131200
                - assert: str.contains_none_of_chars
                  chars: "\x00\x01\x02\x03\x04\x05\x06\x07\x08\x09\x0b\x0c\x0d\x0e\x0f\x10\x11\x12\x13\x14\x15\x16\x17\x18\x19\x1a\x1b\x1c\x1d\x1e\x1f\x7f\x85\xa0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u200b\u200c\u200d\u200e\u200f\u2028\u2029\u202a\u202b\u202c\u202d\u202e\u202f\u205f\u2060\u2066\u2067\u2068\u2069\u3000\ufeff<>:\"|?*\\"
                - assert: bool.not
                  inner:
                    assert: str.split_at_least_n
                    separators: ["\n"]
                    n: 129
                    inner:
                      assert: any.is_provided
                - assert: str.split_each
                  separators: ["\n"]
                  inner:
                    assert: bool.all
                    inners:
                      - assert: str.length_in_range
                        min: 1
                        max: 1024
                      - assert: str.split_each
                        separators: ["/"]
                        inner:
                          assert: bool.all
                          inners:
                            - assert: str.length_in_range
                              min: 1
                              max: 255
                            - assert: bool.not
                              inner:
                                assert: str.ends_with
                                suffix: "."
                            - assert: bool.not
                              inner:
                                assert: str.ends_with
                                suffix: " "
                            - assert: bool.not
                              inner:
                                assert: str.value_in
                                values: [con, prn, aux, nul, com1, com2, com3, com4, com5, com6, com7, com8, com9, lpt1, lpt2, lpt3, lpt4, lpt5, lpt6, lpt7, lpt8, lpt9]
                                case_sensitive: false
                            - assert: bool.not
                              inner:
                                assert: str.prefix_until_in
                                marker: "."
                                values: [con, prn, aux, nul, com1, com2, com3, com4, com5, com6, com7, com8, com9, lpt1, lpt2, lpt3, lpt4, lpt5, lpt6, lpt7, lpt8, lpt9]
                                case_sensitive: false
      format:
        constraint: |
          assert: str.value_in
          values: [zip, tar, tar.gz, tar.bz2, tar.xz, gz, bz2, xz]
          case_sensitive: false
      dest:
        constraint: |
          assert: bool.at_least_n
          n: 1
          inners:
            - assert: str.length_in_range
              min: 0
              max: 0
            - assert: bool.all
              inners:
                - assert: path.is_plain_text
                  max_length: 4096
                - assert: path.ext_in
                  list: "zip;tar;gz;tgz;bz2;tbz2;tbz;xz;txz"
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
          separators: [",", ";"]
          inner:
            assert: str.norm.trimmed
            inner:
              assert: str.value_in
              values: ["", "Archives"]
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
          assert: path.each_access
          inner:
            assert: bool.at_least_n
            n: 1
            inners:
              - assert: bool.all
                inners:
                  - assert: dict.value_asserts
                    key: mode
                    inner:
                      assert: str.value_in
                      values: ["r", "w", "rw"]
                      case_sensitive: true
                  - assert: dict.value_asserts
                    key: path
                    inner:
                      assert: bool.at_least_n
                      n: 1
                      inners:
                        - assert: path.inside
                          dir: "."
                        - assert: path.on_virtual
              - assert: typhon_heavy.system_font_read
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
  - tool: run_python_file
    arguments:
      hidden_script:
        constraint: |
          assert: "str.length_in_range"
          min: 1
          max: 60000
      path:
        constraint: |
          assert: bool.at_least_n
          n: 1
          inners:
            - assert: path.inside
              dir: "{{global.working_dir}}"
            - assert: path.on_virtual
      packages:
        constraint: |
          assert: str.split_each
          separators: [",", ";"]
          inner:
            assert: str.norm.trimmed
            inner:
              assert: str.value_in
              values: ["", "Archives"]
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
          assert: path.each_access
          inner:
            assert: bool.at_least_n
            n: 1
            inners:
              - assert: bool.all
                inners:
                  - assert: dict.value_asserts
                    key: mode
                    inner:
                      assert: str.value_in
                      values: ["r", "w", "rw"]
                      case_sensitive: true
                  - assert: dict.value_asserts
                    key: path
                    inner:
                      assert: bool.at_least_n
                      n: 1
                      inners:
                        - assert: path.inside
                          dir: "."
                        - assert: path.on_virtual
              - assert: typhon_heavy.system_font_read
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
          values: ["Archives"]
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
          assert: str.split_each
          separators: [",", ";"]
          inner:
            assert: bool.at_least_n
            n: 1
            inners:
              - assert: safe_shell.command_is_baseline
              - assert: str.norm.trimmed
                inner:
                  assert: str.value_in
                  values: ["", "publish_result", "zip", "unzip", "tar", "7z", "unrar"]
                  case_sensitive: true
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
          assert: path.each_access
          inner:
            assert: bool.at_least_n
            n: 1
            inners:
              - assert: bool.all
                inners:
                  - assert: dict.value_asserts
                    key: mode
                    inner:
                      assert: str.value_in
                      values: ["r", "w", "rw"]
                      case_sensitive: true
                  - assert: dict.value_asserts
                    key: path
                    inner:
                      assert: bool.at_least_n
                      n: 1
                      inners:
                        - assert: path.inside
                          dir: "."
                        - assert: path.on_virtual
              - assert: safe_shell.system_font_read
      context:
        constraint: |
          assert: str.length_in_range
          min: 1
          max: 1992
deny: []
```

To open an extracted attachment, use the tools for its own type. Inspect an archive's own tree first and enable
`recursive` only when you need to inspect archives within it.

## What can be read and what can be written

- **Read:** zip, tar (and .tar.gz, .tar.bz2, .tar.xz), 7z, rar, gzip, bzip2, xz, cpio, ar — encrypted ones with the
  password.
- **Write:** zip, tar, tar.gz, tar.bz2, tar.xz; gz, bz2 and xz hold exactly one file. rar and 7z are not created: say
  so before you start and offer zip.

## Scripts and commands: where files can go

- For a saved script, pass full file IDs in `attachments`. Use `for item in attachments:` and open each `item["path"]` in order. The root and its `temp/` contain flat files.
  Use a permitted working directory for archive trees, or return members as attachments.
- The working folder is open to `run_python_file` and `run_shell_command` only when you list it in `paths` (its full path
  or a subfolder, with a mode). Without it `os.listdir(".")` and relative names fail even though `os.getcwd()` prints
  the folder.
- For an archive on disk, declare the package and the folder in the same call. This example reads an archive in
  the `zip сиквенсы` subfolder of the current working folder. If `zipfile` is unavailable, declare `Archives` in
  `packages` and keep the required folder in `paths`.

~~~yaml
tool: write_file
path: temp/agent_example/list_members.py
text: |-
  import zipfile
  with zipfile.ZipFile("zip сиквенсы/Пролёт.zip") as z:
      publish_result(z.namelist())
~~~

~~~yaml
tool: run_python_file
path: temp/agent_example/list_members.py
packages: Archives
paths: |-
  zip сиквенсы r
context: Check archive member names before extracting
~~~

For a shell listing, put quotes around the absolute path in the shell line. The declaration in `paths`
uses the one-entry-per-line format. This example uses `C:/Work` as the working folder.

~~~yaml
tool: run_shell_command
commands: 7z
paths: zip сиквенсы r
line: 7z l "C:/Work/zip сиквенсы/Пролёт.zip"
~~~
