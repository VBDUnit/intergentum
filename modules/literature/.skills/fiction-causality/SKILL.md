---
# SPDX-License-Identifier: CC-BY-4.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
name: fiction-causality
description: Replay hard story facts and event dependencies with TyphonLight. Use for continuity across chapters, time jumps, parallel viewpoints and edits to established causes.
---

# Check an accepted sequence
Author owns the ledger. For a novel or long causal chain load this skill during the detailed pass. Use calculate before drafting dependent passages and again after changing a cause. For shorter works use it if causality is difficult. Store the event data and last accepted checkpoint under plot/. Check only actual constraints. A dream, a disputed account or a fictional law may have its own scope. Represent separate accounts with separate keys. Never invent dependencies to populate the check. Resolve in story time where known. Keep presentation order separate. Each id must be unique. Order the events consistently with their prerequisites. For simultaneous beats read the same prior state; if actions depend on one another split them; conflicting writes require an author decision. Branches start from independent copies of the same checkpoint. Merge only the branch the author accepts.

Track concrete facts as flat, namespaced scalar keys, e.g. world.daylight, loc.scout, knows.scout.path, believes.scout.safe. A character can believe a falsehood. Absence of a key means unknown; declare false explicitly when justified. An event's needs are preconditions; writes are accepted effects. For a scarce resource record the old and new quantity and check arithmetic and bounds separately. A knowledge transfer needs a source and an event on the page or already accepted offstage. A dependency cycle cannot be satisfied by a single forward order; review the missing predecessor to distinguish a cycle from an omission or incorrect ordering.

Use one key per meaning and one stable scalar type per key. A boolean differs from 0 or 1. Integers and floats differ too. Normalize each field and its units before replay. Quote string IDs and string values such as "false". Separate "has crossed before" from "is on the far side now". Record a return before a later scene relies on it. Reconcile simultaneous claims against the same prior state before creating accepted writes. Put a correction in the source event or a versioned amendment so replay can reproduce it.

Pass the following as the inputs mapping to calculate. In real work derive inputs from the accepted text/notes. Keep the expression fixed and vary the data.

```yaml
initial: {world.dusk: false, bloom.open: false}
completed: []
events:
  - id: E11
    after: []
    needs: {world.dusk: false}
    writes: {world.dusk: true}
  - id: E12
    after: [E11]
    needs: {world.dusk: true}
    writes: {bloom.open: true}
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
        if type(facts[key]) != type(e["needs"][key]) or facts[key] != e["needs"][key]:
            issue = [eid, key, "expected", e["needs"][key], "found", facts[key]]
            break
    if issue:
        break
    for key in e["writes"]:
        if key in facts and type(facts[key]) != type(e["writes"][key]):
            issue = [eid, key, "write changes type"]
            break
    if issue:
        break
    for key in e["writes"]:
        facts[key] = e["writes"][key]
    past.append(eid)
[issue, past, facts]
```

An empty issue means this batch satisfies the supplied preconditions. For a failure retain the last good state, cite the first blocked event and ask what must change: the event, its placement or the earlier evidence. Never silently grant a missing fact. Try delaying E11 past E12: E12 must fail. Verify key spelling and required fields; an invalid input or interrupted run is unverified. Replay dependent chapters from a checkpoint strictly before the earliest edit; old downstream checkpoints are stale. Use small batches that fit the tool inputs and work budget. Save partial progress separately; promote a checkpoint only for accepted events. If the tool is unavailable report the missing mechanical check.

## Fit a long history into calculate

calculate has no file access. The current grants accept up to 4,000 characters for expression and 20,000 for inputs. Keep each serialized packet comfortably below the limit, including completed IDs. Reserve room for the reply. A full checkpoint can be too large even for one event. Use compact JSON in the YAML input field or equivalent YAML.

1. Keep the complete accepted checkpoint in project files. Use a short continuous batch in story order. Select the union of keys read by its needs. Also include any already existing keys it will write, to check type stability. Carry only the selected keys that exist on entry, all completed IDs and the full events. A missing key stays absent until established. Never omit a precondition to fit.
2. On an empty issue, merge only the keys explicitly written by the batch into the full state and carry the returned completed IDs. A projected result cannot replace the full checkpoint. Keep unaffected facts. Check that the last ID is the planned one. Confirm each ID once in story order.
3. On failure discard the entire attempted batch, including successful-looking earlier effects. Correct the first cause before a retry. If even one event with its required evidence cannot fit or a reply was compressed, record the last verified ID and the unchecked range. Avoid a debugging loop. Never claim a full pass from a sample.

An omitted precondition will escape the check. Ask a continuity adviser to compare the declared conditions with the actual manuscript. A replay can verify an encoded dependency. It cannot decide how someone grieves, whether an ambiguity works or why a world follows these laws. Leave artistic choices with the author and character stewards.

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
