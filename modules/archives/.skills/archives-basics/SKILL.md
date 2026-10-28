---
# SPDX-License-Identifier: CC-BY-4.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
name: archives-basics
description: How to work with archives here — look before extracting, take only what you need, where extracted files go and how nested archives open. Use before listing, extracting or creating any archive.
---

# Working with archives

The archive tools are named archive_* — they are not in common agent toolkits, so read their descriptions.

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
