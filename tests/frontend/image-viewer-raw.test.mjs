// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// RAW должен пересекать канал GUI только как PNG: не скачивать исходное тело перед конвертацией.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
import { toLibChunk, resolveLibChunk, CONTENT_TYPE, IMAGE_TYPE } from '../../modules/gui/frontend/src/views/feed/chunks.js';
import { setModuleViewers } from '../../modules/gui/frontend/src/viewers/module-viewers.js';

const source = fs.readFileSync('modules/images/.gui/viewers/image_viewer/bridge.js', 'utf8');
for (const type of ['bgra8', 'bgra16', 'gray8', 'gray16', 'gray32f', 'bgra32f']) {
  const calls = [];
  const payload = new Uint8Array([137, 80, 78, 71]).buffer;
  const context = vm.createContext({ ArrayBuffer, Uint8Array, window: { viewer: {
    async call(op) {
      calls.push(op);
      if (op === 'preview_info') return { payload: { decoded_bytes: 4096 } };
      if (op === 'gui.memory') return { payload: { ok: true } };
      if (op === 'gui.info') return { payload: { type: `image/${type}`, size: 10000000 } };
      assert.equal(op, 'png', 'RAW body must stay on the server');
      return { contentType: 'image/png', payload };
    },
  } } });
  vm.runInContext(source, context);
  const image = await vm.runInContext('ViewerBridge.body()', context);
  assert.deepEqual(calls, ['preview_info', 'gui.memory', 'gui.info', 'png']);
  assert.equal(image.contentType, 'image/png');
  assert.deepEqual([...image.bytes], [137, 80, 78, 71]);
}
console.log('ok RAW viewer sends only PNG for all six pipeline formats');

setModuleViewers({ match: () => ({ inline: true }), remember() {}, libChunk: () => ({ type: 'intergentum-viewer' }) });
const message = { slot: 1, sgen: 1 };
for (const hint of ['image/png', 'image/jpeg', 'image/bmp']) {
  const candidate = toLibChunk({ kind: 'binary', id: 'picture', hint }, message, 0);
  assert.equal(candidate.type, CONTENT_TYPE);
  assert.equal(resolveLibChunk(candidate, { type: hint }).type, IMAGE_TYPE);
}
assert.equal(resolveLibChunk(toLibChunk({ kind: 'binary', id: 'raw', hint: 'image/bgra8' }, message, 0),
  { type: null }).type, 'intergentum-viewer');
setModuleViewers(null);
console.log('ok PNG/JPEG/BMP retain native feed images, RAW uses inline viewer');
