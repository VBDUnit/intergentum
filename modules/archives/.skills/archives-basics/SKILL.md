---
# SPDX-License-Identifier: CC-BY-4.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
name: archives-basics
description: How to work with archives here — look before extracting, take only what you need, where extracted files go and how nested archives open. Use before listing, extracting or creating any archive.
---

# Working with archives

The archive tools are named archive_* — they are not in common agent toolkits, so read their descriptions.

## Tools you get and their limits

- `archive_tree`, `archive_list`, `archive_test` — look inside; `archive_extract` — take members out (as attachments,
  or to `dest` on disk); `archive_create` — pack attachments or paths. `password` is a secret argument. Paths — the
  working folder or virtual media.
- `run_python` with `packages: "Python archive modules"` — zipfile, tarfile, rarfile, py7zr, gzip, bz2, lzma in a
  script, for what the tools do not cover: `import zipfile`, `with zipfile.ZipFile(path) as z: z.namelist()`,
  `z.extractall("out")`; `with tarfile.open(path, "w:gz") as t: t.add(name)`. In the package everything is forbidden
  except what its description lists (`describe_package`).
- `run_shell_command` with `commands:` from zip, unzip, tar, 7z, unrar.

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
          separators: [";"]
          inner:
            assert: bool.at_least_n
            n: 1
            inners:
              - assert: str.length_in_range
                min: 0
                max: 0
              - assert: str.value_in
                values: ["Python archive modules", " Python archive modules"]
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
                    values: ["zip", "unzip", "tar", "7z", "unrar", " zip", " unzip", " tar", " 7z", " unrar"]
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

## The loop: look → decide → take → check

1. **Look first.** archive_tree shows the structure — what kind of thing is inside. archive_list shows member details:
   sizes, compression, encryption, links.
2. **Decide what you need.** Instead of "extract everything and see", pick members by name or mask: `docs/*.pdf`,
   a folder `src/`.
3. **Take it.** archive_extract without dest returns the files as attachments, each of its own type: a docx is a
   document, a png is a picture, a nested archive is an archive. Open them with the tools of their type.
4. **Check the report.** The answer names members that were not extracted and why.

- Instead of recursing into nested archives at once, look at the top level first: what you need is usually there.
- Instead of extracting over the current folder, give dest a new folder: otherwise names collide and you cannot tell
  what was overwritten.
- Put files on disk (dest) only when they must outlive the conversation; attachments are enough for reading.

## What can be read and what can be written

- **Read:** zip, tar (and .tar.gz, .tar.bz2, .tar.xz), 7z, rar, gzip, bzip2, xz, cpio, ar — encrypted ones with the
  password.
- **Write:** zip, tar, tar.gz, tar.bz2, tar.xz; gz, bz2 and xz hold exactly one file. rar and 7z are not created: say
  so before you start and offer zip.
