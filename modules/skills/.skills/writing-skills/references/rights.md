<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# Rights block

Contents: 1 The block · 2 Constraints · 3 How rights add up · 4 Narrowing load_skill · 5 What a skill cannot grant · 6 Full example

## 1. The block
One fenced code block in the body of SKILL.md, info string `tool-grants`, strict YAML with two sections:

```tool-grants
tools:
  - tool: write_file
    arguments:
      mode:
        constraint: |
          assert: str.value_in
          values: [auto, text]
      path:
        constraint: |
          assert: path.inside
          dir: "{{global.working_dir}}/reports"
      text:
        constraint: |
          assert: str.length_in_range
          min: 0
          max: 199205
deny:
  - delete_file
```

- `tools:` — a list of rights; each has `tool` and `arguments`.
- `arguments:` — every argument the agent may pass gets `constraint:`, an assertion tree as a block text (`|`).
- Review each optional argument. When this grant does not authorize passing it, use `grant: none` as its only field. Another grant can authorize it. Required arguments and arguments for which the tool requires a grant constraint must have a tree.
- `deny:` — tool names the agent must not call after loading the skill. A denial only narrows, it is always allowed.
- One block per skill. Two blocks, or a block that is not strict YAML, and the skill grants nothing.
- No other keys: no `description` (the tool describes itself).

## 2. Constraints
- `assert: <assertion name>` plus its parameters as sibling keys. `describe_assertion` prints a skeleton.
- No argument is harmless. `const.true` lets any value through, and the linter refuses it in a right. Constrain what the tool really accepts:
  - text — its length (`str.length_in_range`);
  - a number — digits and a range (`str.chars_only_from` + `str.as_number` with `num.in_range`);
  - a flag — `str.value_in` with `["true", "false"]` in quotes (bare true/false are YAML booleans and break the tree);
  - a name from a closed set — `str.value_in` with the whole set;
  - a path — `path.inside` the working folder, plus no spaces at the ends and no control characters (the tool trims and splits lines, the assertion does not).
- Nested assertions combine conditions; their parameters take trees (see the skeleton from `describe_assertion`).
- `{{global.working_dir}}` and other `{{global.x}}` are filled in when the right is checked: use them instead of fixed paths.
- A required argument without a constraint makes the whole right useless; `build_tool_grant` and `check_skill` report it.

## 3. How rights add up
- The agent had no right on the tool: the skill's right is added as a new right.
- The agent already had a right on the tool (from its role or another skill): each argument is widened — allowed is what the role allowed or what the skill allows.
- All rights from a skill stay until the agent's role changes; they cannot be taken back earlier.

## 4. Narrowing load_skill
- A right on `load_skill` in a skill only narrows which skills the agent may load next; it never adds skills.
- Exclusive skill: `deny: [load_skill]`. Say so in the announce ("Exclusive: after loading it no other skill can be loaded") and as the first lines of the body.
- After loading, the agent is told "Now unavailable: …".

## 5. What a skill cannot grant
Role changes (`set_role`, `assign_role`, `remove_role`, `revoke_role` and their room variants), the full tool list (`list_all_tools`), teaching skills to others (`load_skill_for`), creating agents (`create_agent`, `create_agent_extended`, `create_agent_room`) and any tool marked "a role can give it only as a direct right" in `describe_any_tool`. Such rights are dropped; the skill is shown with a footnote.

## 6. Full example
A skill that writes reports into one folder and must not delete or run commands:

```tool-grants
tools:
  - tool: write_file
    arguments:
      mode:
        constraint: |
          assert: str.value_in
          values: [auto, text]
      path:
        constraint: |
          assert: path.inside
          dir: "{{global.working_dir}}/reports"
      text:
        constraint: |
          assert: str.length_in_range
          min: 0
          max: 199205
deny:
  - delete_file
  - run_shell_command
```

The prose next to it says the same: "You get `write_file` only inside the reports folder of the working folder. You cannot delete files or run commands."

When documenting file access, use `/mnt/attachments_in_feed_as_files/<your id>` for attachments in the agent’s feed.
Give reading and writing tools separate grants. The file acts check the activity ID and room even when a role allows
virtual paths. Use the directory listing for actual filenames. In tool arguments use full IDs. For TyphonHeavy
select inputs in `attachments`, read `attachments[0]["path"]` or `attachments[0]["text"]` and return a supported
object directly via `publish_result(obj)`. In both Python environments publish encoded bytes with
`publish_result(data, id_tail="Report", extension="pdf")`. Use `file=` only for existing readable files
or an exact saved version. Python uses `feed_attachments_dir` and SafeShell uses `$FEED_ATTACHMENTS_DIR`
for the read-only feed projection. For scratch files use a fresh permitted workspace `temp/<job>/`
and clean up only your own temporary files and folder when allowed. SafeShell uses
`publish_result --file PATH` with the command declared. When granting specific files, show absolute paths
in the shell line. Its starting folder can differ from the base used for `paths`. Real Python reads attachments through `sfs`.
