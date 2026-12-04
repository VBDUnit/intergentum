// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
import assert from 'node:assert/strict';
import test from 'node:test';
import { createPreviewTransfers } from '../../modules/gui/frontend/src/viewers/preview-transfer.js';

const descriptor = { version: 1, mode: 'stream', transfer_bytes: null, decoded_bytes: null,
  operation: 'segment', part_bytes: 8, buffer_bytes: 16, bytes_per_s: 1000000 };
function fixture(begin) {
  let serial = 0;
  const calls = [];
  const budget = createPreviewTransfers({ async send(name, args) {
    calls.push([name, args]);
    if (name === 'content_preview_begin') return { status: 'done', value: { token: 'view', limit: 64 } };
    if (name === 'content_preview_part_begin') return begin ? begin(args) :
      { status: 'done', value: { part: `part-${++serial}`, limit: args.bytes } };
    return { status: 'done', value: {} };
  } });
  budget.configure({ auto_bytes: 64, manual_bytes: 128, window_bytes: 256, decoded_bytes: 512 });
  const scope = budget.scope('200GB source');
  return { budget, scope, calls };
}

test('known representation size rejects before body; source size does not decide', async () => {
  const { scope, budget } = fixture();
  await scope.open();
  let known;
  scope.onLimit = bytes => { known = bytes; };
  await assert.rejects(scope.describe(async () => ({ version: 1, mode: 'finite', transfer_bytes: 65 })), { code: 'too-large' });
  assert.equal(known, 65);
  scope.close(); assert.equal(budget.counts().reserved, 0);
});

test('a refused lease releases the window reservation while the frame stays open', async () => {
  let busy = true;
  const budget = createPreviewTransfers({ async send(name) {
    if (name !== 'content_preview_begin') return { status: 'done' };
    return busy ? { status: 'refused', reason: 'busy' } : { status: 'done', value: { token: 'view', limit: 64 } };
  } });
  budget.configure({ auto_bytes: 64, window_bytes: 64 });
  const scope = budget.scope('source');
  await assert.rejects(scope.open(), { code: 'busy' });
  assert.equal(budget.counts().reserved, 0);
  busy = false;
  assert.equal(await scope.open(), 'view');
  scope.close();
});

test('a configured viewer can reserve the window for a confirmed large preview', async () => {
  const calls = [];
  const entry = { viewer: 'module.viewer', preview_limits: [64, 256] };
  const budget = createPreviewTransfers({ async send(name, args) {
    calls.push([name, args]);
    if (name === 'content_preview_begin') {
      const limit = args.viewer ? (args.manual ? 256 : 64) : 16;
      return { status: 'done', value: { token: args.source, limit } };
    }
    return { status: 'done' };
  } });
  budget.configure({ auto_bytes: 16, manual_bytes: 64, window_bytes: 128 });
  const page = budget.scope('page', entry);
  const other = budget.scope('other');
  await other.open();
  await page.open();
  assert.equal(page.limit, 64);
  assert.equal(other.limit, 16);
  page.promote();
  await assert.rejects(page.open(), { code: 'busy' });
  other.close();
  await page.open();
  assert.equal(page.limit, 256);
  assert.deepEqual(calls.at(-1), ['content_preview_begin', { source: 'page', manual: true, viewer: entry.viewer }]);
  const waiting = budget.scope('another');
  await assert.rejects(waiting.open(), { code: 'busy' });
  page.close();
  await waiting.open();
  assert.equal(waiting.limit, 16);
  waiting.close();
  assert.equal(budget.counts().reserved, 0);
});

test('sliding buffer releases old parts and allows traffic beyond the finite cap', async () => {
  const { scope, budget, calls } = fixture();
  const original = globalThis.fetch;
  globalThis.fetch = async () => new Response(new Uint8Array(8));
  try {
    await scope.open(); await scope.describe(async () => descriptor);
    for (let i = 0; i < 32; i++) {
      const part = await scope.beginPart(8);
      const answer = await scope.fetch('/segment', {}, part);
      assert.equal(answer.payload.byteLength, 8);
      scope.releasePart(part.token);
      assert.deepEqual(scope.partCount(), { count: 0, bytes: 0 });
    }
    assert.equal(scope.used, 0, '256 bytes of stream traffic do not exhaust the 64-byte finite budget');
    assert.equal(calls.filter(([name]) => name === 'content_preview_part_end').length, 32);
    const first = await scope.beginPart(8), second = await scope.beginPart(8);
    await assert.rejects(scope.beginPart(1), { code: 'busy' });
    scope.releasePart(first.token); scope.releasePart(second.token);
    scope.close();
    assert.deepEqual(budget.counts(), { active: 0, queued: 0, reserved: 0, decoded: 0 });
  } finally { globalThis.fetch = original; scope.close(); }
});

test('pause aborts retained parts, resume continues and late reservation is returned', async () => {
  let finish, entered;
  const started = new Promise(resolve => { entered = resolve; });
  const { scope, calls } = fixture(() => new Promise(resolve => { finish = resolve; entered(); }));
  await scope.open(); await scope.describe(async () => descriptor);
  const waiting = scope.beginPart(8);
  const rejected = assert.rejects(waiting, { code: 'cancelled' });
  await started;
  scope.pause(true); scope.pause(false);
  finish({ status: 'done', value: { part: 'late', limit: 8 } });
  await rejected;
  assert.deepEqual(scope.partCount(), { count: 0, bytes: 0 });
  assert(calls.some(([name, args]) => name === 'content_preview_part_end' && args.part === 'late'));
  scope.close();
});

test('rate backpressure has a finite wait and does not leave buffer reservations', async () => {
  const { scope } = fixture(async () => ({ status: 'done', value: { wait_ms: 30000 } }));
  await scope.open(); await scope.describe(async () => descriptor);
  await assert.rejects(scope.beginPart(8), { code: 'rate_limited' });
  assert.deepEqual(scope.partCount(), { count: 0, bytes: 0 });
  scope.close();
});

test('malformed or oversized decoded estimate cannot become an unlimited buffer', async () => {
  const { scope } = fixture();
  await scope.open();
  await assert.rejects(scope.describe(async () => ({ ...descriptor, buffer_bytes: Infinity })), { code: 'failed' });
  scope.close();
  const other = fixture().scope;
  await other.open();
  await assert.rejects(other.describe(async () => ({ ...descriptor, decoded_bytes: 1000000000000 })), { code: 'too-large' });
  other.close();
});

test('description baseline cannot lower already reserved decoded resources', async () => {
  const { scope, budget } = fixture();
  scope.reserveMemory(200);
  await scope.waitForMemory(100, null, true);
  assert.equal(budget.counts().decoded, 200);
  scope.reserveMemory(50);
  await scope.waitForMemory(100, null, true);
  assert.equal(budget.counts().decoded, 100);
  scope.close();
});

test('a new archive address rotates the server lease and keeps decoded memory', async () => {
  const { scope, budget, calls } = fixture();
  await scope.readdress('archive:1:3:chunk');
  await scope.open();
  await scope.describe(async () => descriptor);
  const part = await scope.beginPart(8);
  scope.reserveMemory(200);
  await scope.readdress('archive:2:3:chunk');
  assert.deepEqual(scope.partCount(), { count: 0, bytes: 0 });
  assert.equal(scope.representation, descriptor);
  assert.equal(budget.counts().decoded, 200);
  assert.equal(budget.counts().reserved, 0);
  await scope.open();
  assert.deepEqual(calls.map(([name, args]) => [name, args.source ?? args.part ?? args.token]), [
    ['content_preview_begin', 'archive:1:3:chunk'],
    ['content_preview_part_begin', 'view'],
    ['content_preview_part_end', part.token],
    ['content_preview_end', 'view'],
    ['content_preview_begin', 'archive:2:3:chunk'],
  ]);
  scope.close();
  assert.deepEqual(budget.counts(), { active: 0, queued: 0, reserved: 0, decoded: 0 });
});
