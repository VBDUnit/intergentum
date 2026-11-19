<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->

# How to read an Intergentum trace or instant snapshot

The archive contains frames of the state of Intergentum's agents, tools, feeds, and metadata. A full trace comes as
`.tar.xz`. An instant snapshot comes as `.zip` and contains one full I-frame of the live world or the I/P chain through
the selected frame of a recording. The `reader/` directory sits next to the frames. It only requires Python 3.11+.

## What is inside

```
<recording>/                 the recording frames
  <YYYYMMDD_HHMMSS_mmm>_<number>_<I|P>.frame
  bodies/                    bodies of binary attachments (pictures, files), if any
  .folder.toml, recording.svg  how the folder looks in Intergentum (when present)
reader/
  README.md, README.en.md    this guide (Russian and English)
  stats.py                   summary of the recording
  world.py                   timeline of changes and the feeds of all activities
  feed.py                    one feed in detail
  frames.py, labels.py       frame reading (a library for the scripts above)
  serialization078/          decoder from the Intergentum build that created the archive
```

Extract a trace with `tar -xf <recording>.tar.xz` or 7-Zip. Extract a snapshot with your system's ZIP extractor or
`python3 -m zipfile -e <snapshot>.zip .`. In the commands below, substitute the extracted frame folder for `<recording>`.

## Quick start

```
python3 reader/stats.py <recording>
python3 reader/world.py <recording> timeline.txt feeds.txt
python3 reader/feed.py  <recording> <part of an activity id> [text length] [up to frame]
```

- `stats.py` — how many frames, from what time to what time, how many records of each kind. Run it first: it shows
  what happened at all (many `MESSAGE_ADDED` — a conversation, `ACTIVITY_CREATED` — agents and tools were born,
  `NOTIFICATION` — Intergentum raised notifications).
- `world.py` — rebuilds the world frame by frame and writes two files:
  - `timeline.txt` — one line per event: time, kind, what happened (`+ACT` — an activity was born, `-ACT` — it died, with
    its last message, `MSG+` / `MSG~` / `MSG-` — a message added / changed / removed, `META` — meta changed, `NOTE` — an
    Intergentum notification with its level and code);
  - `feeds.txt` — the feeds of all activities (alive and dead) with the meta of messages and chunks.
  The optional last argument is a frame number: the world at that moment.
- `feed.py` — one feed, compact: the activity by a piece of its id (`abalone`, `tool_moon`), text cut to the given
  length, an agent's role is not printed in full.

## How a recording is built

- **Frames.** An I-frame is the whole world; a P-frame is only the changes since the previous frame. Full frames come
  every so many frames (a recorder setting), P-frames in between. An empty P-frame (nothing changed) is not written to
  disk — its number is just skipped. A file of exactly 4 bytes `09 f8 2f 02` is an empty frame too.
- **Time** in a frame name is the local time of the machine that recorded, with milliseconds.
- **Format** — Intergentum's binary serialization (078): a block of labelled records. The first record of a frame is
  its header. Labels — `reader/labels.py`.
- **Activity** — an agent, a tool (tool activity) or a room. Each has an id (`agent_…`, `tool_…`, `room_…`; the tail
  after `__` is a name given by its creator, base64-encoded), an emitter (who spawned it), a room, for a tool — the tool
  name and arguments, meta and a feed of messages.
- **Message** — author, time, meta and chunks: text chunks (text) and binary chunks (type, size, a reference to the body
  in `bodies/`).
- **Meta** — "key → value" pairs; a key is an area (`global`, `semilocal` — owned by a module, `local`), a name and an
  owner. In the output: `owner.name[area]`.
- **Notifications** (`NOTE`) — what Intergentum reported to the operator: warnings, errors, info. Errors of tool bodies and
  handlers are `errors.reported` notifications with the exception text and the "who was doing what" chain.

## Finding the usual things

- **Why an agent did not answer / hung.** `feed.py` on the agent: is the last message a tool call? Under it there must be
  the tool's answer (a message with `recognizer.answer[semilocal]` meta). An empty answer — the tool was still running;
  a refusal to run the tool — `recognizer.recognizer.refused[semilocal]` (the key name itself starts with the module
  name).
- **What went wrong with a tool.** In `timeline.txt` — the tool's `-ACT` and its last message; `NOTE` of level
  `WARNING` / `ERROR` around that time.
- **Who wrote to whom.** Letters of the mail tools are messages with `basic_tools.letter[semilocal]` meta (the `from`
  field).
- **What the world was at moment N.** `world.py <recording> t.txt f.txt N` — the world after frame N.

## If something does not read

- `ValueError: … не заголовок кадра` (not a frame header) — the frame file is damaged or not from this recording.
- An unknown label is printed as a number (`0x0207`) — the recording is from a newer build than `labels.py`; the format
  reader itself (`serialization078/`) still parses it: the record fields are available as `record.fields`.
- Use the `reader/` from the same archive. It matches the Intergentum build that created the archive.
