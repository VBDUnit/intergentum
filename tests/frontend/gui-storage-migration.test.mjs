// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { runInNewContext } from 'node:vm';

const script = readFileSync(new URL('../../modules/gui/frontend/src/app/migrate-storage.js', import.meta.url), 'utf8');
function storage(entries) {
  const values = new Map(Object.entries(entries));
  return { getItem: key => values.get(key) ?? null,
    setItem: (key, value) => values.set(key, value), removeItem: key => values.delete(key) };
}
const localStorage = storage({'fmaos.theme': 'light', 'intergentum.theme': 'dark', 'r26.engineDebug': 'off'});
const sessionStorage = storage({'fmaos.token': 'window-test', 'fmaos.window.camera': '{"k":1}'});
for (let round = 0; round < 2; round++) runInNewContext(script, { localStorage, sessionStorage });
assert.equal(localStorage.getItem('intergentum.theme'), 'dark');
assert.equal(localStorage.getItem('intergentum.engineDebug'), 'off');
assert.equal(sessionStorage.getItem('intergentum.token'), 'window-test');
assert.equal(sessionStorage.getItem('intergentum.window.camera'), '{"k":1}');
assert.equal(sessionStorage.getItem('fmaos.token'), null);
