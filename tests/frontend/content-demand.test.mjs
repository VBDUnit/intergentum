// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
import assert from 'node:assert/strict';
import test from 'node:test';
import { createContentDemand } from '../../modules/gui/frontend/src/viewers/content-demand.js';
import { createCapacity } from '../../modules/gui/frontend/src/viewers/capacity.js';
import { readPreview, createPreviewTransfers } from '../../modules/gui/frontend/src/viewers/preview-transfer.js';
import { visibleContent } from '../../modules/gui/frontend/src/viewers/content-visibility.js';
import { toLibChunk } from '../../modules/gui/frontend/src/views/feed/chunks.js';

test('one detection per source, finite queue, cancellation before start', async () => {
  const pending = [], calls = [];
  const commands = { send(name, args) {
    calls.push([name, args]);
    return name === 'content_cancel' ? Promise.resolve({ status: 'done' }) :
      new Promise(resolve => pending.push(() => resolve({ status: 'done', value: { revision: 0, type: 'model/stl' } })));
  } };
  const work = createContentDemand(commands, () => {});
  work.configure({ window_active: 1, window_queue: 1 });
  const first = work.acquire('one'), duplicate = work.acquire('one'), second = work.acquire('two');
  const cancelled = assert.rejects(second.promise, { code: 'cancelled' });
  const extra = work.acquire('three');
  assert.deepEqual(work.counts(), { active: 1, queued: 1, cached: 0 });
  second.release(); await cancelled;
  assert.equal(calls.filter(([name]) => name === 'content_detect').length, 1);
  const firstReleased = assert.rejects(first.promise, { code: 'cancelled' });
  first.release(); pending.shift()(); await firstReleased;
  assert.equal((await duplicate.promise).type, 'model/stl'); duplicate.release();
  pending.shift()(); await extra.promise; extra.release();
  const cached = work.acquire('one'); assert.equal((await cached.promise).type, 'model/stl'); cached.release();
  assert.deepEqual(calls.filter(([name]) => name === 'content_detect').map(([, args]) => args.source), ['one', 'three']);
});

test('changed registry rejects late results and clears negative cached decisions', async () => {
  let finish;
  const work = createContentDemand({ send(name) { return name === 'content_cancel' ? Promise.resolve({}) :
    new Promise(resolve => { finish = resolve; }); } }, () => {});
  const item = work.acquire('same-id');
  const rejection = assert.rejects(item.promise, { code: 'changed' });
  work.invalidate(2); finish({ status: 'done', value: { revision: 0, type: 'model/stl' } });
  await rejection; assert.equal(work.counts().cached, 0);
});

test('a retired detection owns its running slot but no longer accepts consumers', async () => {
  const sent = [];
  const work = createContentDemand({ send(name, args) {
    if (name === 'content_cancel') return Promise.resolve({ status: 'done' });
    return new Promise(resolve => sent.push({ ticket: args.ticket, resolve }));
  } }, () => {}, { window_active: 1, window_queue: 1 });
  const old = work.acquire('same');
  const cancelled = assert.rejects(old.promise, { code: 'cancelled' });
  old.release();
  const next = work.acquire('same');
  assert.deepEqual(work.counts(), { active: 1, queued: 1, cached: 0 });
  const extra = work.acquire('overflow');
  sent[0].resolve({ status: 'done', value: { revision: 0, type: 'model/old' } });
  await cancelled;
  await new Promise(resolve => setImmediate(resolve));
  assert.notEqual(sent[1].ticket, sent[0].ticket);
  sent[1].resolve({ status: 'refused', reason: 'not_found' });
  await assert.rejects(next.promise, { code: 'not_found' });
  next.release();
  assert.equal(work.counts().cached, 0);
  sent[2].resolve({ status: 'done', value: { revision: 0, type: 'model/extra' } });
  assert.equal((await extra.promise).type, 'model/extra');
});

test('a detection refused by the server retries only on server capacity', async () => {
  const server = createCapacity();
  let calls = 0;
  const work = createContentDemand({ async send() {
    return ++calls === 1 ? { status: 'refused', reason: 'busy' } : { status: 'done', value: { revision: 0 } };
  } }, () => {}, {}, server);
  const demand = work.acquire('stl');
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(calls, 1);
  server.release();
  await demand.promise;
  assert.equal(calls, 2);
});

test('a capacity notice before the busy reply wakes the detection', async () => {
  const server = createCapacity();
  let calls = 0;
  let answer;
  const work = createContentDemand({ send() {
    return ++calls === 1 ? new Promise(resolve => { answer = resolve; }) :
      Promise.resolve({ status: 'done', value: { revision: 0, type: 'model/stl' } });
  } }, () => {}, {}, server);
  const detection = work.acquire('same');
  server.release();
  answer({ status: 'refused', reason: 'busy' });
  assert.equal((await detection.promise).type, 'model/stl');
  assert.equal(calls, 2);
  detection.release();
});

test('preview counts actual chunks and all replies rather than Content-Length', async () => {
  let cancelled = 0;
  const response = (sizes, close = true) => new Response(new ReadableStream({ start(c) {
    for (const n of sizes) c.enqueue(new Uint8Array(n));
    if (close) c.close();
  }, cancel() { cancelled++; } }), { headers: { 'Content-Length': '1' } });
  const scope = { limit: 10, used: 0 };
  assert.equal((await readPreview(response([3, 4]), scope)).byteLength, 7);
  await assert.rejects(readPreview(response([2, 2], false), scope), { code: 'too-large' });
  assert.equal(scope.used, 9);
  assert.equal(cancelled, 1, 'oversized stream is cancelled before it ends');
});

test('source size does not reserve representation bytes; finite window and memory budget', async () => {
  const calls = [];
  const budget = createPreviewTransfers({ async send(name, args) {
    calls.push([name, args]); return { status: 'done', value: { token: 'lease', limit: 10 } };
  } });
  budget.configure({ auto_bytes: 10, manual_bytes: 20, window_bytes: 20, decoded_bytes: 100 });
  const one = budget.scope('200GB-video'), two = budget.scope('small-file'), third = budget.scope('another');
  await one.open(); await two.open(); await assert.rejects(third.open(), { code: 'busy' });
  one.reserveMemory(90); assert.throws(() => two.reserveMemory(101), { code: 'too-large' });
  const waiting = two.waitForMemory(11);
  assert.equal(budget.counts().decoded, 90);
  one.close(); await third.open();
  await waiting; assert.equal(budget.counts().decoded, 11);
  two.close(); third.close(); assert.equal(budget.counts().reserved, 0); assert.equal(budget.counts().decoded, 0);
  assert(calls.some(([name]) => name === 'content_preview_end'));
});

test('only actual intersection with scroll clipping and full control LOD creates demand', () => {
  const rect = (left, top, right, bottom) => ({ left, top, right, bottom });
  const parent = { parentElement: null, style: { overflowX: 'hidden', overflowY: 'auto' },
    getBoundingClientRect: () => rect(0, 0, 200, 100) };
  const node = { isConnected: true, parentElement: parent, getClientRects: () => [1],
    getBoundingClientRect: () => rect(0, 110, 100, 150) };
  globalThis.getComputedStyle = n => n.style;
  assert.equal(visibleContent(node, 2, { w: 1000, h: 1000 }), false, 'overscan slot inside browser but outside feed');
  node.getBoundingClientRect = () => rect(0, 90, 100, 150);
  assert.equal(visibleContent(node, 2, { w: 1000, h: 1000 }), true);
  assert.equal(visibleContent(node, 0, { w: 1000, h: 1000 }), false);
  node.getBoundingClientRect = () => rect(1200, 0, 1300, 50);
  assert.equal(visibleContent(node, 2, { w: 1000, h: 1000 }), false, 'outside engine viewport');
});

test('late transfer refusal cannot change a closed or reused viewer', async () => {
  const original = globalThis.fetch;
  let reply, entered, blocked = 0;
  const started = new Promise(resolve => { entered = resolve; });
  const budget = createPreviewTransfers({ async send() {
    return { status: 'done', value: { token: 'lease', limit: 10 } };
  } });
  const scope = budget.scope('old-source');
  scope.onLimit = () => blocked++;
  globalThis.fetch = () => { entered(); return new Promise(resolve => { reply = resolve; }); };
  try {
    const pending = scope.fetch('/preview');
    const rejected = assert.rejects(pending, { code: 'cancelled' });
    await started;
    scope.close();
    reply(new Response('too large', { status: 413 }));
    await rejected;
    assert.equal(blocked, 0);
    assert.deepEqual(budget.counts(), { active: 0, queued: 0, reserved: 0, decoded: 0 });
  } finally { globalThis.fetch = original; scope.close(); }
});

test('closing during lease admission holds the reserve until the late lease is returned', async () => {
  const begin = [], ended = [], budget = createPreviewTransfers({ send(name, args) {
    if (name === 'content_preview_begin') return new Promise(resolve => begin.push(resolve));
    ended.push(args.token);
    return Promise.resolve({ status: 'done' });
  } });
  budget.configure({ auto_bytes: 10, window_bytes: 10 });
  const first = budget.scope('first'), second = budget.scope('second');
  const pending = assert.rejects(first.open(), { code: 'cancelled' });
  first.close();
  assert.equal(budget.counts().reserved, 10);
  await assert.rejects(second.open(), { code: 'busy' });
  begin[0]({ status: 'done', value: { token: 'late', limit: 10 } });
  await pending;
  assert.deepEqual(ended, ['late']);
  assert.equal(budget.counts().reserved, 0);
  const opened = second.open();
  begin[1]({ status: 'refused', reason: 'busy' });
  await assert.rejects(opened, { code: 'busy' });
  assert.equal(budget.counts().reserved, 0);
  second.close();
});

test('10000 activities with 10000 virtual attachments add no recognition before visible demand', async () => {
  let calls = 0;
  const work = createContentDemand({ async send(name) {
    if (name === 'content_detect') calls++;
    return { status: 'done', value: { revision: 0, type: null, ambiguous: false } };
  } }, () => {});
  const activities = Array.from({ length: 10000 }, (_, index) => ({ id: index, attachmentCount: 10000 }));
  const total = activities.reduce((n, activity) => n + activity.attachmentCount, 0);
  assert.equal(total, 100000000);
  for (const activity of activities) {
    const chunk = toLibChunk({ id: `source-${activity.id}`, kind: 'binary', hint: null, size: 123, ext: 'stl' },
      { slot: activity.id, sgen: 1 }, 0);
    assert.equal(chunk.type, 'intergentum-content');
  }
  assert.equal(calls, 0);
  assert.deepEqual(work.counts(), { active: 0, queued: 0, cached: 0 });
  for (let i = 0; i < 600; i++) {
    const demand = work.acquire(`visible-${i}`);
    await demand.promise; demand.release();
  }
  assert.equal(calls, 600);
  assert.equal(work.counts().cached, 512, 'cache does not grow with attachment history');
});
