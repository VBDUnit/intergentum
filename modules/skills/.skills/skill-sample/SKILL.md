---
# SPDX-License-Identifier: CC-BY-4.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
name: skill-sample
description: A sample skill of the skills module that shows the format of a skill in this system — the frontmatter, the prose about tools, a tool-grants block and an include from the skill folder. Use it only to check that skills load; it does no real work.
---
# Sample skill

This skill exists to show the format. Real skills live in the `.skills` folder of the module that owns the topic.

## Tools this skill uses
- `read_file` — read the files of this skill folder; only inside the folder.
- `load_skill_for` — never.

```tool-grants
tools: []
deny: []
```

## Details

@references/details.md
