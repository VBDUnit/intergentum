// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
import assert from 'node:assert/strict';
import test from 'node:test';
import { saveValue } from '../../modules/gui/frontend/src/core/local-store.js';
import { createFilesState } from '../../modules/gui/frontend/src/files/files-state.js';
import { INTENT } from '../../modules/gui/frontend/src/stream/command/schema.js';

test('a new page lists the root and leaves previously expanded folders collapsed', () => {
  const previousStorage = globalThis.localStorage;
  const storage = new Map();
  globalThis.localStorage = {
    getItem: (key) => storage.get(key),
    setItem: (key, value) => storage.set(key, value),
  };
  saveValue('fmaos.files.open', { '/work': { open: [2, 3], closedRoots: [], extraOpen: [] } });
  const legacy = storage.get('fmaos.files.open');
  assert.ok(legacy);

  const root = { id: 1, parent: 0, kind: 'w', name: '/work', dir: true };
  const folder = { id: 2, parent: 1, kind: 'd', name: 'folder', dir: true };
  const nested = { id: 3, parent: 2, kind: 'd', name: 'nested', dir: true };
  const watchers = new Set();
  const listed = [];
  const subscriptions = [];
  const mirror = {
    files: { roots: [root], dirs: new Map([[1, { entries: [folder] }], [2, { entries: [nested] }]]) },
    watch(fn) { watchers.add(fn); return () => watchers.delete(fn); },
    fsWatch(ids) { subscriptions.push(ids); },
  };
  const commands = {
    async send(intent, args) {
      if (intent === INTENT.FS_LIST) listed.push(args.id);
      return { status: 'done', value: { entries: [] } };
    },
  };
  const frame = () => { for (const fn of watchers) fn({ fs: { reset: true, roots: true, dirs: [1, 2], gone: [] } }); };
  const state = createFilesState(mirror, commands);
  try {
    frame();
    assert.deepEqual(listed, [1]);
    assert.deepEqual(subscriptions, [[1]]);
    assert.equal(state.isOpen(2), false);
    assert.equal(state.isOpen(3), false);

    state.toggle(2);
    assert.equal(state.isOpen(2), true);
    assert.deepEqual(listed, [1, 2]);
    assert.deepEqual(subscriptions.at(-1), [1, 2]);
    assert.equal(storage.get('fmaos.files.open'), legacy);

    frame();
    assert.equal(state.isOpen(2), true, 'a fresh frame for the same root keeps the folder open');
  } finally {
    state.destroy();
    if (previousStorage === undefined) delete globalThis.localStorage;
    else globalThis.localStorage = previousStorage;
  }
});
