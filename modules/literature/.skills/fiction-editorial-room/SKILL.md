---
# SPDX-License-Identifier: CC-BY-4.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
name: fiction-editorial-room
description: Run an optional editorial room or delegate a character viewpoint. Use when independent readers or recurring exchanges will change an author decision. For graph syntax also load how-to-make-static-graph.
---

# Choose the size of the room
One author owns the prose. For complete prose follow the author's world, character and first-reader assignments. For lyric poetry follow its sound-and-reader route. For one independent question create one literature.adviser, literature.reader or literature.character. Supply the exact excerpt, the question and a bounded return. For a long ensemble keep one steward per important person when their incompatible perspectives matter. Reuse a live steward via send_message only at an open, consequential choice that can still change the plan. Across sessions send a compact personal update from the accepted file and event ID. The steward receives text, never just a file path. Minor characters can stay with the author.

Protect the first read. Send a clean brief with manuscript pages or exact staged reader paths from fiction-project. A graph coordinator can pass these paths along unchanged. Never put the secret ending, desired verdict or state ledger in the common graph prompt if a first reader might see it. For a truly independent first impression use a fresh reader with a clean task; after a reveal the same reader cannot become unspoiled. Give a continuity adviser the relevant facts and draft separately. Split excerpts at natural breaks when the message is too long.

For repeated rounds load how-to-make-static-graph. The following graph is a spoiler-free reading panel. Launch with static_graph using a public task containing staged source paths and a reading question (a short exact excerpt is also suitable). The coordinator has no private canon here. Keep final revision and comparison against canon in the external author's activity. Do not wrap the graph in a background tool or poll. Expect a later room result. One-off independent reads can be cheaper as individual children.

```yaml
nodes:
  - name: editor
    role: literature.adviser
    prompt: "Send staged paths and assigned ranges, or a short exact excerpt, to both readers separately. Collect both first impressions before sharing any. Ask one follow-up only if necessary. Return agreements, disagreements and quoted triggers to the graph."
  - name: opening
    role: literature.reader
    prompt: "Read as a new reader. Mark the first change in your sympathy; quote its trigger. Reply to editor."
  - name: suspense
    role: literature.reader
    prompt: "Read in order. Report where the supplied pages led you to expect something and quote the trigger. Mark retrospective judgments when the ending was already visible. Reply to editor."
links:
  - between: ["{{self}}", editor]
    direction: forward
    description: "Clean pages and reading question."
  - between: [editor, opening]
    direction: both
    description: "Pages outward; a grounded reading inward."
  - between: [editor, suspense]
    direction: both
    description: "Pages outward; expectations and their causes inward."
  - between: [editor, "{{self}}"]
    direction: forward
    description: "One combined report after both replies."
```

For an actor round prefer individually addressed briefs when hidden knowledge differs. Example to the daughter: “You paid the bills. The boy misnames the owner. Your father closes the register. What do you think he noticed? Give a choice, a cost and all three state deltas.” The boy's brief omits the bills. Treat proposals as alternatives until the author resolves the exchange. Assign one writer to a chapter revision; the lead owns the book.

```tool-grants
tools: []
deny: []
```

For the two-delivery test use one directly assigned literature.reader. Give only the opening pages and ask the reader to message back and wait. After receiving that message, send the remaining clean pages to the same activity. Keep the ordinary graph for independent responses to whole excerpts. Majority approval has no editorial authority.
