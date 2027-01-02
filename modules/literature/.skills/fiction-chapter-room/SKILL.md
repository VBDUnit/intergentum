---
# SPDX-License-Identifier: CC-BY-4.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
name: fiction-chapter-room
description: "Coordinates chapter writers, adjacent pair reviews and distant checks for long fiction. Use when drafting or revising a novel in files. For an independent first impression use a clean reader through fiction-editorial-room."
---

# Keep chapters in files

The lead owns canon, author privacy, acceptance, reviews and delivery. A chapter is the unit of acceptance. One assignment may contain several separate units. Use the existing author and fiction-project rights. A solo commission keeps the same checks within its requested scope.

## Choose a batch

1. After both outlines, create fiction/_drafts/<book>/ and a compact index under fiction/<book>/notes/. Track chapter, revision, draft path, event IDs, dependencies, owner, accepted source and review status. Keep one short brief per chapter. Include viewpoint, purpose, entry, any pivotal choice, agreed exit, relevant thread, intended length and approved pilot path. A boundary can be a shift of voice, a return or a sustained state. Give public craft decisions only.
2. Actually call create_agent with role literature.chapter_author for the opening alone. Read a targeted excerpt to judge voice. Accept the opening before extending it. For subsequent work group consecutive chapters with agreed exits and a compatible voice. Start with a small group. Keep a single chapter for an unresolved hinge, a very long scene, changed viewpoint risk or a narrow context. Adjust using the last verified handoff.
3. Budget the whole activity including prior reads, the longest unbroken scene, writing, tools, checking and final handoff. When uncertain, split. Start independent tasks in parallel only where neither needs the other's outcome. No two people write one revision.
4. Send one ordered list of exact inputs and unique output paths. For each boundary supply the accepted prior ending or identify the immediately preceding draft in the same assignment. Mark what can be invented, what is a working fact, what the reader must understand and any exact words. Make the stopping condition explicit.

Put the relevant artistic decisions into that brief. Include any speaker's habits and current conditions, where the voice can linger or hurry, and what the reader just experienced. Mark what should stay unresolved. For example, “The last section asked us to follow a difficult climb. Our narrator loves the plants growing in cracks. The voices above are out of earshot.” Keep the effect open. Flag an emerging repetition only when relevant. Reserve exact endings for actual dependencies. For mapped prose use the brief under fiction/_drafts/<book>/ and the header from fiction-speech. Keep its revision with the index.

Example task for the writer, using the project's actual paths in a live run:

```text
Draft 02 then 03 in Russian. Use fiction/_drafts/book/brief-02.md and brief-03.md there, fiction/book/notes/voice.md and the last scene of fiction/book/chapters/01.md. Save fiction/_drafts/book/02-r1.md and fiction/_drafts/book/03-r1.md separately. Continue only if the group is still separated at the end of 02. If that changes, stop before 03 and report it. Verify any mapped dialogue using fiction-speech. Return each exit, version, checked range and applicable card receipt or gap.
```

## Admit results in order

Use each receipt to decide acceptance and reconcile inventions. For each chapter update the index, notes/resume.md and any affected cast or events. A saved batch confers no automatic approval. If 02 changes the agreed exit, hold 03 until its input is valid. Keep immutable draft versions. Copy accepted texts to chapters/NN.md using the project's file tools. On interruption inspect the index and actual saved draft before retrying. Continue at the first unverified unit. Never paste full chapters into the lead's feed.

At admission use fiction-project to match the receipt against the actual accepted copy. Preserve the factual exit, a line showing a choice of speech or narrative emphasis, and a short hypothesis for the next writer. Inside a batch use these provisionally. In the index keep only the current observation, a relevant distant echo and a link to earlier evidence. Label actual page, expected reader reaction, independent feedback and lead decision separately. Pass forward just what changes the next brief. If an earlier change alters expectations alone, revisit that note and the affected passage without simulating the world again.

## Verify every transition

- For N chapters list N−1 adjacent pairs with exact source revisions. Commission literature.adviser directly. Give the relevant spine, chronology, POV, promises and paths. A single assignment may contain several separate pair checks. Use consecutive windows sharing one chapter, for example 01–04 and 04–06 cover five pairs. When only two chapters fit, assign one pair. A one-chapter work has zero pairs.
- Read each window once in publication order in exact ranges. Check both sides of each boundary against canon. Look for unexplained travel, knowledge leaks, forgotten emotional residue, repeated entrances, duplicate exposition, dropped choices, missing setup and changes of voice. Respect deliberate ellipses.
- Require one verdict per pair, even within a window. Example: “03 r2 → 04 r1, both complete, clear” or “03 r2 → 04 r1, 04 line 18, ‘back in daylight’, sunrise occurs twice without a time break”. Track exact ranges. A summary or interrupted read leaves a gap. Resume only uncovered work in a fresh activity, bringing the preceding chapter needed at the seam.
- Separately commission a cross-book adviser on the compact index, arcs and open promises. Require direct inspection of the opening and closing scenes and distant setup/payoff passages. A cold reader has a different job.

## Revise and stop

Settle overlapping findings before assigning one writer per revision. For local repairs first copy the immutable prior source to a new draft path. A changed chapter invalidates both adjacent verdicts where present. Trace changed facts, motives and promises to distant passages by event ID. Recheck those passages and any newly affected pairs. Example: changing 02 reopens 01→02 and 02→03. Check a linked promise in 06. Reopen 05→06 if 06 itself changes. Retain all unaffected evidence. Finish when each current boundary and the long-range pass have real coverage and blockers are resolved, or report remaining gaps. Stage clean copies for reading and freeze accepted versions for typesetting.

```tool-grants
tools: []
deny: []
```
