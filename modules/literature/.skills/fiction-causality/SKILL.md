---
# SPDX-License-Identifier: CC-BY-4.0
name: fiction-causality
description: Replay hard story facts and event dependencies with TyphonLight. Use for continuity across chapters, time jumps, parallel viewpoints and edits to established causes.
---

# Check an accepted sequence
Author owns the ledger. For a novel with dependent events load this skill during the detailed plot pass; use calculate before drafting the affected chapters and again after a retcon. For shorter works use it if causality is difficult. Store the event data and last accepted checkpoint under plot/. Resolve in story time. Keep presentation order separate. Each id must be unique. Order the events consistently with their prerequisites. For simultaneous beats read the same prior state; if actions depend on one another split them; conflicting writes require an author decision. Branches start from independent copies of the same checkpoint. Merge only the branch the author accepts.

Track concrete facts as flat, namespaced scalar keys, e.g. world.berths, loc.mira, knows.mira.letter, believes.mira.exile. A character can believe a falsehood. Absence of a key means unknown; declare false explicitly when justified. An event's needs are preconditions; writes are accepted effects. For a scarce resource record the old and new quantity and check arithmetic and bounds separately. A knowledge transfer needs a source and an event on the page or already accepted offstage. A dependency cycle cannot be satisfied by a single forward order; review the missing predecessor to distinguish a cycle from an omission or incorrect ordering.

Pass the following as the inputs mapping to calculate. In real work derive inputs from the accepted text/notes. Keep the expression fixed and vary the data.

```yaml
initial: {knows.mira.order: false, world.permit: pending}
completed: []
events:
  - id: E11
    after: []
    needs: {world.permit: pending}
    writes: {knows.mira.order: true}
  - id: E12
    after: [E11]
    needs: {knows.mira.order: true}
    writes: {world.permit: issued}
```

Expression (the last value is the result):

```python
facts = dict(initial)
past = list(completed)
issue = []
for e in events:
    eid = e["id"]
    if eid in past:
        issue = [eid, "duplicate id"]
        break
    for dep in e["after"]:
        if dep not in past:
            issue = [eid, "missing predecessor", dep]
            break
    if issue:
        break
    for key in e["needs"]:
        if key not in facts:
            issue = [eid, "unknown fact", key]
            break
        if facts[key] != e["needs"][key]:
            issue = [eid, key, "expected", e["needs"][key], "found", facts[key]]
            break
    if issue:
        break
    for key in e["writes"]:
        facts[key] = e["writes"][key]
    past.append(eid)
[issue, past, facts]
```

An empty issue means this batch satisfies the supplied preconditions. For a failure retain the last good state, cite the first blocked event and ask what must change: the event, its placement or the earlier evidence. Never silently grant a missing fact. Try delaying E11 past E12: E12 must fail. Verify key spelling and required fields; an invalid input or interrupted run is unverified. Replay dependent chapters from a checkpoint strictly before the earliest edit; old downstream checkpoints are stale. Use small batches that fit the tool inputs and work budget. Save partial progress separately; promote a checkpoint only for accepted events. If the tool is unavailable report the missing mechanical check.

An omitted precondition will not be caught. Ask a continuity adviser to inspect whether prerequisites themselves match the manuscript. A machine may confirm someone has read a letter. It cannot conclude how that person ought to forgive, love or grieve. Keep those choices and alternative explanations with the author and character stewards.

```tool-grants
tools:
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
deny: []
```
