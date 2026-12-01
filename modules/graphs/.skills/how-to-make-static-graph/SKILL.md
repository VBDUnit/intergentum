---
# SPDX-License-Identifier: CC-BY-4.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
name: how-to-make-static-graph
description: How to decide that a task needs a static graph — a team of agents exchanging work over fixed links, with program nodes helping them — design it and launch it with static_graph (it runs in the background by itself). Use before calling static_graph or when a task splits into fixed roles that pass work to each other. Not for one task with a clear executor (create a sub-agent) and not for running a script (use a code tool).
---

# Designing a static graph

A static graph is a **team of agents that exchange work with each other** over fixed links: a writer sends a draft
to a reviewer, the reviewer sends remarks back, a fixer polishes the result, and the last one answers the graph.
Every node may write only to the neighbours you linked it with. Program nodes (small scripts) can sit between the
agents to count, filter or check, but they only help: **a graph always has agents, and at least two nodes**.

What a graph is NOT:
- not a way to run a script — one script, or a chain of scripts, is a code tool (`run_python_file`), not a graph;
- not a way to give one task to one helper — that is a sub-agent (`create_agent`);
- not for steps you do not know in advance — then decide as you go.

A graph is worth it when the same hand-offs repeat and the participants must talk to each other several times
(drafts and reviews go back and forth, several specialists each add their part). You describe it once in YAML,
`static_graph` builds it in its own room, sends your task in and runs it in the background; the graph's answer comes
to you later by itself.

## Tools you get and their limits

- `static_graph` runs the graph in the background by itself: it answers "the graph is started" at once, you stay
  free to talk, and the graph's answer comes to you later as a separate message. Do not wrap it in
  `run_in_background`.
- `static_graph` is not given by this skill: it needs a direct right of your role. Without it you can design a
  graph but not launch it — say so to whoever asked.

```tool-grants
tools: []
deny: []
```

## When a graph is worth it

- Yes: several agents pass work to each other and back — writer ⇄ reviewer → fixer; collector → analyst ⇄ critic →
  summary; players of a game who talk to each other. Steps that need no thinking (format, filter, count, validate)
  are program nodes between them.
- No: one agent with a clear task does it (`create_agent`); you only need to run code (`run_python_file`); the steps are
  unknown in advance. `static_graph` refuses a graph of one node or without agents.

## Checklist

1. Write the steps as a list. For each: does it need judgement? → agent. Is it a fixed rule? → program node.
   At least two nodes, at least one of them an agent.
2. Name every node with a short word: `writer`, `review`, `count`.
3. Draw who writes to whom. The graph itself is `{{self}}`: it receives your task and gets the final answer.
   Every graph needs a link from `{{self}}` to the first node and a link from the last node back to `{{self}}`.
4. For every link write `description`: when and what to write over it. Agents read it; be concrete.
5. Pick directions: `forward` (first writes to second), `backward`, `both`.
6. Make sure the work ends: some node must eventually write to `{{self}}` — that letter is the answer and stops the
   graph.
7. Launch it: one call `static_graph(graph=…, task=…)`. It answers "started" at once; the graph works for minutes
   and its answer comes later by itself — do not wait for it or poll.
8. YAML inside `graph`: a text with a colon (`Rules: …`), a quote or `#` goes in quotes or as a block (`prompt: |`
   and the text on the next lines, indented); otherwise the description does not parse and the call is refused.
9. When the answer comes, check it against the task before passing it on.

## Nodes

- Agent: `role` (a role name) and/or `prompt` (its own instructions), optional `task`.
- `script_node_python_simple`: Python for calculations and text parsing. The letter arrives as `message` (text),
  `sender` (id) and `addresses` — whom the node may write to: node name from your description → id, the graph itself
  is `self`. The result: one line — the answer to the sender; several lines — the first line is the addressee id
  (`addresses["review"]`, `addresses["self"]`), the rest is the text.
- `script_node_python`: the same with packages from the catalogue, no access to the machine.
- `script_node_python_full`: real Python with full access to the machine.
- `command_node_process` — the way to run a program on the machine: one program without a shell (`path`, constant
  `arguments` one per line); with `input: args` the letter lines are appended as arguments — handy for "build with
  these options". A role can limit the right on this node to a given program ("only `/usr/bin/convert`"). Letter text
  is foreign: if the program has dangerous options, put a `script_node_python_simple` filter before it that lets only
  allowed options through.
- `command_node_shell_full`: a command of the real system shell (`command`) — not recommended: a whole command line can
  hide anything, and a right cannot limit it to one program. Use it only when you really need a shell (pipes); for one
  program take `command_node_process`. The letter goes to its input (stdin), its output (`reply_with`: stdout or
  stderr) is the answer by the same first-line rule. It does not see message attachments.

## Example

```yaml
nodes:
  - name: writer
    prompt: "Write a short product description from the facts you get. Check its length with the length node; when it says ok, send the text to the graph."
  - name: length
    node: script_node_python_simple
    script: |
      "ok" if len(message) <= 400 else "too long: " + str(len(message)) + " characters, shorten to 400"
links:
  - between: ["{{self}}", writer]
    direction: forward
    description: the facts to describe
  - between: [writer, length]
    direction: both
    description: your draft for a length check; the answer comes back to you
  - between: [writer, "{{self}}"]
    direction: forward
    description: the final text when the length check said ok
```


## Traps

- Two program nodes writing to each other loop forever — nobody stops them. Put an agent or a stop rule between.
- A program node answers its sender unless the first line names another addressee; `addresses` lists only the nodes
  a link lets it write to — a name missing there is a link you did not draw.
- A link the node needs but you did not draw is simply refused — check the arrows before launching.

## When a call is denied

Do not retry with altered arguments and do not try other tools to get around it. A refusal of `static_graph` names
the limit of your right (how many nodes, which roles and program nodes are allowed): fit the graph into it, or report
what the limit does not let you build.
