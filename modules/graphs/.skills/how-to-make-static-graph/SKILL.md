---
# SPDX-License-Identifier: CC-BY-4.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
name: how-to-make-static-graph
description: How to design and launch a static graph — a team of several agents and program nodes that pass work to each other by letters (writer → reviewer → fixer). Use before calling static_graph, when a task splits into fixed steps done by different participants. Not for one task with a clear executor (create a sub-agent) and not for running a script or a command (a worker does that).
---

# Designing a static graph

A static graph is a team that passes work around by letters: several participants — at least one agent, often a
few agents and program nodes — each allowed to write only to its neighbours. The task goes in, a node does its part
and writes the result to the next one, and so on until some node writes the answer back to the graph. You describe
the team once in YAML, `static_graph` builds it in its own room, sends your task in and returns the answer.

A node does nothing by itself: it wakes only when a letter comes to it. A program node is a reaction to a letter
(check it, count it, reshape it, pass it on) — not a way to run a script. So:
- a graph has **at least two nodes and at least one agent**; one node, or only program nodes, is not a graph;
- one job for one executor — a sub-agent (`create_agent`), not a graph;
- a one-off script, a command line, a calculation with code — a worker with `run_python` / `run_shell_command`,
  not a graph.

## Tools you get and their limits

- `run_in_background` — runs the call written right after it in the same message in the background: you get
  "started" at once and stay free to talk; the graph's answer comes to you later by itself.
- `static_graph` is not given by this skill: it needs a direct right of your role. Without it you can design a
  graph but not launch it — say so to whoever asked.

```tool-grants
tools:
  - tool: run_in_background
deny: []
```

## When a graph is worth it

- Yes: the work is a repeatable pipeline with clear hand-offs — writer → reviewer → fixer; collector → analyst →
  summary; code → checker → build. Steps that need no thinking (format, filter, count, validate) are program nodes.
- No: one agent with a clear task does it (use `create_agent`); the steps are unknown in advance (then you decide
  as you go); a one-off script, one program, one step — a worker runs it.

## Checklist

1. Write the steps as a list. For each: does it need judgement? → agent. Is it a fixed rule? → program node.
2. Name every node with a short word: `writer`, `review`, `count`.
3. Draw who writes to whom. The graph itself is `{{self}}`: it receives your task and gets the final answer.
   Every graph needs a link from `{{self}}` to the first node and a link from the last node back to `{{self}}`.
4. For every link write `description`: when and what to write over it. Agents read it; be concrete.
5. Pick directions: `forward` (first writes to second), `backward`, `both`.
6. Make sure the work ends: some node must eventually write to `{{self}}` — that letter is the answer and stops the
   graph.
7. Launch it in the background — two flat calls in one message, `run_in_background` first, then
   `static_graph(graph=…, task=…)`. A graph works for minutes; without `run_in_background` you are frozen until it
   ends and cannot answer anyone.
8. When the answer comes, check it against the task before passing it on.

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
