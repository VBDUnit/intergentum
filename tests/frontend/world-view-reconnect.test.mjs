// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
import assert from 'node:assert/strict';
import { setTimeout as sleep } from 'node:timers/promises';
import { createCore } from '../../modules/gui/frontend/src/world/core.js';
import { decodeCommand, encodeReply, encodeNotice } from '../../modules/gui/frontend/src/stream/command/codec.js';
import { CMD } from '../../modules/gui/frontend/src/stream/command/schema.js';
import { encodeBlock } from '../../modules/gui/frontend/src/stream/codec078/writer.js';
import { T } from '../../modules/gui/frontend/src/stream/codec078/format.js';
import { header, activity } from '../../modules/gui/frontend/src/stream/frame/build.js';

const origin = 'http://test.invalid';
const frame = (id) => encodeBlock([
  header({ kind: 'I', number: 1, timeUs: 1, contextId: id }),
  activity({ id, kind: 'agent', createdUs: 1 }),
]);
const snapshot = (id) => new Response(encodeBlock([{ t: T.RECORD, label: CMD.SNAPSHOT.label,
  fields: [CMD.SNAPSHOT.version, 0, frame(id)] }]));
const announce = (stream, kind, value) => stream.enqueue(encodeNotice({ kind, value }));
const oldView = { module: 'recorder', source: 'trace', position: { at: 43, epoch: 0 }, revision: 7, intent: 0 };
let oldStream, newStream, streams = 0, snapshots = 0;
let sendLateSnapshot, sendLateReply;
globalThis.fetch = async (url, opts = {}) => {
  const path = new URL(url).pathname;
  if (path === '/api/stream') {
    return new Response(new ReadableStream({ start(stream) {
      const first = ++streams === 1;
      if (first) oldStream = stream; else newStream = stream;
      announce(stream, 'hello', { session: first ? 'old' : 'new', world_view: { revision: 0, intent: 0 } });
    } }));
  }
  if (path === '/api/snapshot') {
    if (++snapshots === 2) {
      // Ответ старого сервера уже в браузере, но чтение тела ещё не закончилось к смене сессии.
      return new Promise((resolve) => { sendLateSnapshot = () => resolve(snapshot('late-old')); });
    }
    return snapshot(streams === 1 ? 'live-old' : 'live-new');
  }
  if (path === '/api/command') {
    const c = await decodeCommand(opts.body);
    const done = (value) => new Response(encodeReply({ requestId: c.requestId, status: 'done', value }));
    if (c.intent === 'world_view_frames') return done({ reset: true, frames: [frame('historical')], revision: 7, more: false });
    if (c.intent === 'world_view_shown') return done({});
    return new Promise((resolve) => { sendLateReply = () => resolve(done({ world_view: oldView })); });
  }
  throw new Error(path);
};

const outputs = [];
const core = createCore((msg) => {
  outputs.push(msg);
  if (msg.type === 'pack') queueMicrotask(() => core.onMessage({ type: 'ack', seq: msg.seq, accepted: true }));
});
const shown = (id) => outputs.some((msg) => msg.type === 'pack' && msg.rows.id.includes(id));

async function until(predicate, description) {
  const deadline = performance.now() + 5000;
  while (!predicate() && performance.now() < deadline) await sleep(10);
  assert.ok(predicate(), description);
}

core.onMessage({ type: 'start', source: { kind: 'backend', origin } });
await until(() => shown('live-old'), 'живой кадр старой сессии');
announce(oldStream, 'world_view', oldView);
await until(() => outputs.some((m) => m.type === 'world_view_status' && m.phase === 'ready'), 'просмотр записи');
core.onMessage({ type: 'resync' });
core.onMessage({ type: 'command', req: 1, intent: 'custom_tab_call' });
await until(() => sendLateSnapshot && sendLateReply, 'есть незавершённые запросы старой сессии');
oldStream.close();

await until(() => shown('live-new'), 'новый живой кадр показан');
assert.deepEqual(outputs.filter((m) => m.kind === 'hello').map((m) => m.value.session), ['old', 'new']);
assert.equal(outputs.filter((m) => m.type === 'world_view_status').at(-1).phase, 'idle');
sendLateSnapshot();
sendLateReply();
announce(newStream, 'world_view', { ...oldView, revision: -1 });
await until(() => outputs.some((m) => m.type === 'reply' && m.req === 1), 'старая команда завершилась');
assert.equal(outputs.find((m) => m.type === 'reply' && m.req === 1).reason, 'session_changed');
assert.equal(shown('late-old'), false);
assert.equal(outputs.filter((m) => m.kind === 'world_view').length, 1);
process.exit(0);
