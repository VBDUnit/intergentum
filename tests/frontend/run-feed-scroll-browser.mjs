// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Запуск: node tests/frontend/run-feed-scroll-browser.mjs. Только stdlib Node и Chromium.
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { createServer } from 'node:http';
import { readFile, mkdtemp, rm } from 'node:fs/promises';
import { resolve, extname, sep } from 'node:path';
import { tmpdir } from 'node:os';
import { fileURLToPath } from 'node:url';

const root = fileURLToPath(new URL('../../', import.meta.url));
const baselineRoot = process.argv.includes('--baseline') ? process.env.FEED_BASELINE_ROOT : null;
if (process.argv.includes('--baseline') && !baselineRoot) throw Error('Set FEED_BASELINE_ROOT to the baseline checkout');
const input = process.argv.includes('--silent-input') ? 'silent' : process.argv.includes('--gui-input') ? 'gui' : 'standalone';
if (baselineRoot && input !== 'standalone') throw Error('Baseline has no input router');
const sourceRoot = baselineRoot ? resolve(baselineRoot) + sep : root;
const server = createServer(async (request, response) => {
  try {
    const pathname = decodeURIComponent(new URL(request.url, 'http://localhost').pathname);
    const base = pathname.startsWith('/modules/') ? sourceRoot : root;
    const path = resolve(base, '.' + pathname);
    if (!path.startsWith(base)) { response.writeHead(403); response.end(); return; }
    const body = await readFile(path);
    response.writeHead(200, { 'Content-Type': ({ '.html': 'text/html', '.js': 'text/javascript', '.mjs': 'text/javascript', '.css': 'text/css' })[extname(path)] || 'application/octet-stream' });
    response.end(body);
  } catch { response.writeHead(404); response.end(); }
});
await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
const profile = await mkdtemp(resolve(tmpdir(), 'content-browser-'));
const chrome = spawn('/usr/bin/chromium', ['--headless', '--no-sandbox', '--disable-dev-shm-usage',
  '--use-angle=swiftshader', '--enable-unsafe-swiftshader', '--remote-debugging-port=0', `--user-data-dir=${profile}`, 'about:blank'],
{ stdio: ['ignore', 'ignore', 'pipe'] });
let socket, inputTimer, serial = 0;
const waiters = new Map(), errors = [];
function command(method, params = {}, sessionId) {
  const id = ++serial;
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => { waiters.delete(id); reject(Error('CDP command deadline: ' + method)); }, 60000);
    waiters.set(id, { resolve, reject, timer });
    socket.send(JSON.stringify({ id, method, params, ...(sessionId ? { sessionId } : {}) }));
  });
}
try {
  const url = await new Promise((resolve, reject) => {
    let partial = '';
    const timer = setTimeout(() => reject(Error('Chromium startup deadline')), 20000);
    chrome.on('error', reject);
    chrome.stderr.on('data', data => {
      partial = (partial + data).slice(-8192);
      const match = /DevTools listening on (ws:\/\/[^\s]+)/.exec(partial);
      if (match) { clearTimeout(timer); resolve(match[1]); }
    });
  });
  socket = new WebSocket(url);
  await new Promise((resolve, reject) => { socket.onopen = resolve; socket.onerror = reject; });
  socket.onmessage = event => {
    const message = JSON.parse(event.data);
    if (message.id && waiters.has(message.id)) {
      const pending = waiters.get(message.id); waiters.delete(message.id); clearTimeout(pending.timer);
      if (message.error) pending.reject(Error(JSON.stringify(message.error))); else pending.resolve(message.result);
    }
    if (message.method === 'Runtime.exceptionThrown') errors.push(message.params.exceptionDetails.text);
  };
  const { targetId } = await command('Target.createTarget', { url: 'about:blank' });
  const { sessionId } = await command('Target.attachToTarget', { targetId, flatten: true });
  await command('Runtime.enable', {}, sessionId);
  await command('Browser.grantPermissions', { origin: `http://127.0.0.1:${server.address().port}`,
    permissions: ['clipboardReadWrite', 'clipboardSanitizedWrite'] });
  await command('Page.navigate', { url: `http://127.0.0.1:${server.address().port}/tests/frontend/feed-scroll-browser.html?input=${input}` }, sessionId);
  const evaluate = async expression => {
    const answer = await command('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true }, sessionId);
    if (answer.exceptionDetails) throw Error(answer.exceptionDetails.exception.description);
    return answer.result.value;
  };
  const startup = Date.now() + 5000;
  while (!await evaluate('!!globalThis.feedProbe')) {
    if (errors.length || Date.now() > startup) throw Error('probe did not load ' + JSON.stringify(errors));
    await new Promise(resolve => setTimeout(resolve, 25));
  }
  const call = (method, ...args) => evaluate(`feedProbe.${method}(...${JSON.stringify(args)})`);
  const mouse = (type, x, y, held = true) => command('Input.dispatchMouseEvent', {
    type, x, y, button: type === 'mouseMoved' && !held ? 'none' : 'left', buttons: type === 'mouseReleased' || !held ? 0 : 1,
    clickCount: 1
  }, sessionId);
  const baseline = process.argv.includes('--baseline');
  let reflow, streaming;
  if (!baseline) {
    const reading = await call('readingCase');
    assert(reading.stayedMounted && !reading.following && reading.before !== null &&
      reading.positions.every(y => y !== null && Math.abs(y - reading.before) <= 1),
      'reading across a temporary service row and snapshot: ' + JSON.stringify(reading));
    reflow = await call('reflowCase');
    assert(Math.abs(reflow.growth - reflow.before) <= 1 && Math.abs(reflow.narrow - reflow.before) <= 42 &&
      Math.abs(reflow.restored - reflow.before) <= 1, 'reading inside a resized message: ' + JSON.stringify(reflow));
    streaming = await call('streamReadingCase');
    assert(streaming.indicator && streaming.following && streaming.maxDrift <= 1,
      'reading while a second view follows generation: ' + JSON.stringify(streaming));
    const boundaries = await call('boundariesCase');
    assert(boundaries.drift <= 1 && boundaries.result.every(v => v.n === 1 ?
      v.exact && Math.abs(v.ratio - v.expected) < 0.01 : !v.exact && v.mounted < v.n && v.known < v.n),
      'viewport-sized window and mixed mutations: ' + JSON.stringify(boundaries));
  }
  let messageActions;
  if (!baseline) {
    await evaluate("import('./control-actions-browser.mjs').then(m => { window.actionProbe = m.mount(); })");
    try {
      await evaluate('actionProbe.controls()');
      await call('startMessageActions');
      await mouse('mouseMoved', 600, 5, false);
      await evaluate('actionProbe.messages()');
      await evaluate('actionProbe.shell()');
      const hover = async id => {
        const {bubble, viewport} = await call('rowActionInfo', id);
        await mouse('mouseMoved', bubble.x, (Math.max(bubble.top, viewport.top) + Math.min(bubble.bottom, viewport.bottom)) / 2, false);
        return call('rowActionInfo', id);
      };
      const click = async ({x, y}) => {
        await mouse('mouseMoved', x, y, false);
        await mouse('mousePressed', x, y);
        await mouse('mouseReleased', x, y);
        await evaluate('new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))');
      };
      const ids = ['copy', 'edit', 'delete'];
      const readClipboard = async expected => {
        let value;
        for (let i = 0; i < 10; i++) {
          value = await evaluate('navigator.clipboard.readText()');
          if (value === expected) break;
          await new Promise(resolve => setTimeout(resolve, 25));
        }
        assert.equal(value, expected);
      };
      for (const [id, text] of [['operator', '**Operator message**'], ['agent', 'Reasoning\nAgent answer\nimage.png']]) {
        const {bars} = await hover(id);
        assert.equal(bars.length, 1);
        assert.deepEqual(bars[0].actions.map(a => a.id), ids);
        assert(bars[0].actions.every(a => a.hit), 'short bubble actions are reachable');
        await click(bars[0].actions[0]);
        await readClipboard(text);
      }
      const {bars} = await hover('operator');
      await click(bars[0].actions[2]);
      assert.equal((await call('rowActionInfo', 'operator')).confirmation?.edge, 'top');
      await command('Input.dispatchKeyEvent', {type:'keyDown', key:'Escape', code:'Escape'}, sessionId);
      assert.equal((await call('rowActionInfo', 'operator')).confirmation, null);
      await click(bars[0].actions[1]);
      assert(await evaluate('!!document.querySelector(".ctrl-msg--edit [contenteditable=true]")'));
      await command('Input.dispatchKeyEvent', {type:'keyDown', key:'Escape', code:'Escape'}, sessionId);
      const sizes = await call('actionViewportSizes');
      assert.deepEqual(sizes.result, [['top'], ['top'], ['top', 'bottom']],
        'only bubbles taller than the viewport get a bottom bar');
      assert(sizes.clipped && sizes.clippedBars.length === 1,
        'scrolling a fitting bubble keeps a single bar');
      await call('scrollIntoLongMessage');
      const middle = await hover('long');
      assert(middle.bubble.top < middle.viewport.top && middle.bubble.bottom > middle.viewport.bottom);
      assert.deepEqual(middle.bars.map(b => b.actions.map(a => a.id)), [ids, ids]);
      assert(middle.bars.every(b => b.opacity === 1 && b.actions.every(a =>
        a.hit && a.top >= middle.viewport.top - 0.5 && a.bottom <= middle.viewport.bottom + 0.5)));
      await click(middle.bars[1].actions[0]);
      await readClipboard('Long message\nreport.txt');
      await click(middle.bars[1].actions[2]);
      let state = await call('rowActionInfo', 'long');
      assert.equal(state.confirmation.edge, 'bottom');
      assert.deepEqual(state.confirmed, []);
      await click(state.confirmation.yes);
      state = await call('rowActionInfo', 'long');
      assert.deepEqual(state.confirmed, [['agent', 'long']]);
      assert.equal(state.confirmation, null);
      const changed = await call('updateMessageActions');
      assert(changed.sameViewer);
      assert.deepEqual(changed.info.bars.map(b => b.actions.map(a => a.id)), [['custom'], ['custom']]);
      messageActions = {short: ids, clipped: middle.bars.map(b => b.edge), replacedInPlace: changed.sameViewer};
    } finally {
      await call('endMessageActions');
      await evaluate('actionProbe.dispose(); delete window.actionProbe');
    }
  }
  const synthetic = await call('modelCases');
  const drag = [];
  for (const warm of [false, true]) {
    const {x, y, ...initial} = await call('startDrag', warm);
    await mouse('mouseMoved', x, y, false);
    await mouse('mousePressed', x, y);
    const steps = [];
    let previewChange;
    for (const dy of [1, 2, 4, 8, 16, 32, 33, 45, 65, 85, 105, 125, 145, 165, 185, 135, 95, 55, 15]) {
      await mouse('mouseMoved', x, y + dy);
      steps.push({dy, ...await call('read')});
      if (dy === 32) {
        await call('resolvePreview');
        previewChange = await call('read');
      }
    }
    await mouse('mouseReleased', x, y + 15);
    const released = await call('read');
    const wheelStart = await call('prepareWheel');
    await command('Input.dispatchMouseEvent', {type:'mouseWheel', x:wheelStart.x, y:wheelStart.y, deltaY:72, deltaX:0}, sessionId);
    const wheelEnd = await call('read');
    drag.push({warm, initial, steps, previewChange, released, wheelStart, wheelEnd});
  }
  const structure = baseline ? null : await call('structureCases');
  const graph = baseline ? null : await call('graphCase');
  if (!baseline) {
    await evaluate("import('./input-browser.mjs').then(m => { window.inputs = m.mountInputs(feedProbe.router); })");
    try {
      await mouse('mousePressed', 80, 50);
      await mouse('mouseReleased', 80, 50);
      for (const type of ['keyDown', 'keyUp']) {
        const text = type === 'keyDown' ? '\r' : '';
        await command('Input.dispatchKeyEvent', { type, key: 'Enter', code: 'Enter', windowsVirtualKeyCode: 13,
          text, unmodifiedText: text }, sessionId);
      }
      assert.deepEqual(await evaluate('inputs.actions()'), { focused: true, reused: true, captures: 0,
        events: [['A', 'click', true], ['A', 'click', true], ['A', 'pointerup', false]] });
      assert.deepEqual(await evaluate('inputs.recycledRow()'), { log: ['down', 'binding'], held: 1, captures: 0 });
      assert.deepEqual(await evaluate('inputs.graphs()'), { held: 2, remaining: 1, dx: [-220, -50], captures: 0 });
      await mouse('mousePressed', 70, 255);
      await mouse('mouseMoved', 540, 40);
      await mouse('mouseReleased', 540, 40);
      assert.deepEqual(await evaluate('inputs.drags()'), {
        held:2, busy:false, during:false, conflict:false, stale:false, captures:0,
        log:['slider-100', 30, 'slider-100', 'slider-0', 'cancel', 'color'],
      });
    } finally { await evaluate('inputs.dispose(); delete window.inputs'); }
  }
  if (!baseline) assert.deepEqual(await call('editorSelections'), {
    selected: [['milk', 1, true], ['**', 1, true]], text: ['milk', '**milk**'],
  });
  if (!baseline) {
    await call('startComposition');
    try {
      const confirm = async code => {
        for (const type of ['rawKeyDown', 'keyUp']) {
          await command('Input.dispatchKeyEvent', {type, code: 'Enter', key: 'Enter', modifiers: 2,
            windowsVirtualKeyCode: code}, sessionId);
        }
      };
      await command('Input.imeSetComposition', {text: 'とり', selectionStart: 2, selectionEnd: 2}, sessionId);
      await confirm(229);
      assert.deepEqual(await call('compositionState'), {events: ['compositionstart'], commits: [], focused: true, rich: true});
      await command('Input.insertText', {text: '鳥'}, sessionId);
      await confirm(13);
      assert.deepEqual(await call('compositionState'), {events: ['compositionstart', 'compositionend'],
        commits: [['ime', 'milk鳥']], focused: true, rich: true});
    } finally { await call('endComposition'); }
  }
  const waiting = await call('waitingBounds');
  const editor = baseline ? null : await call('editorClipboard');
  const plain = baseline ? null : await call('editorPlain');
  if (editor) {
    assert(editor.formatting && editor.cut && editor.pasted);
    assert.equal(editor.copied, 'bold');
    assert(['cut', 'copy', 'paste'].every(item => editor.items.includes(item)));
    assert(plain.literal && plain.roundtrip && !plain.menu.includes('bold') && plain.menu.includes('paste'));
  }
  if (!baseline) {
    await command('Emulation.setTouchEmulationEnabled', {enabled: true, maxTouchPoints: 5}, sessionId);
    const input = (type, y, x = 150) => command('Input.dispatchTouchEvent', {
      type, touchPoints: y == null ? [] : [{x, y, id: 1}],
    }, sessionId);
    const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
    await call('startMessageActions');
    try {
      const {bars} = await call('rowActionInfo', 'operator');
      assert(bars[0].opacity === 1 && bars[0].actions.every(a => a.hit), 'touch actions need no hover');
      const edit = bars[0].actions.find(a => a.id === 'edit');
      await input('touchStart', edit.y, edit.x);
      await input('touchEnd');
      assert(await evaluate(`new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(() =>
        resolve(!!document.querySelector('.ctrl-msg--edit [contenteditable=true]')))))`), 'tap opens the editor');
      messageActions.touch = true;
    } finally { await call('endMessageActions'); }
    for (const kind of ['feed', 'tree', 'editor']) {
      await call('touchCase', kind);
      const initial = await call('touchPosition');
      await input('touchStart', 285);
      for (const y of [265, 245, 225, 205, 185]) {
        await input('touchMove', y);
        await pause(12);
      }
      await input('touchEnd');
      const released = await call('touchPosition');
      const glide = await call('coastAfter', released.position);
      assert(released.position > initial.position, kind + ' follows the finger');
      assert(glide.position > released.position, kind + ' coasts after release');
      await input('touchStart', 185);
      await input('touchEnd');
      const stopped = await call('touchPosition');
      assert(await evaluate('feedProbe.braking'), kind + ' still coasting at braking contact');
      assert.equal(stopped.scrolling, false, kind + ' braking contact ends inertia');
      await pause(90);
      assert.deepEqual(await call('touchPosition'), stopped, kind + ' stays stopped');
      assert(!stopped.taps && !stopped.focused, kind + ' braking tap has no action');
      await input('touchStart', 185);
      await input('touchEnd');
      if (kind === 'tree') assert.equal((await call('touchPosition')).taps, 1);
      if (kind === 'tree') {
        await input('touchStart', 185);
        await input('touchCancel');
        assert.equal((await call('touchPosition')).taps, 1, 'cancel leaves selection alone');
        await input('touchStart', 185);
        await input('touchEnd');
        assert.equal((await call('touchPosition')).taps, 2, 'selected row receives another tap');
      }
      if (kind === 'editor') assert((await call('touchPosition')).focused, 'tap focuses editor');
    }
    await call('touchCase', 'palette');
    const point = await evaluate(`(() => {
      const row = [...document.querySelectorAll('.ctrl-msg__bubble')].find(el => {
        const r = el.getBoundingClientRect();
        return r.top >= 20 && r.bottom < innerHeight && r.width > 0;
      });
      const r = row.getBoundingClientRect();
      return {x: r.left + r.width / 2, y: r.top + r.height / 2};
    })()`);
    await input('touchStart', point.y, point.x);
    await pause(500);
    await input('touchEnd');
    assert.equal((await call('touchPosition')).holds, 1, 'long press picks one palette item');
    await input('touchStart', point.y, point.x);
    await input('touchMove', point.y - 20, point.x);
    await pause(500);
    await input('touchEnd');
    assert.equal((await call('touchPosition')).holds, 1, 'swipe cancels the long press');
  }
  assert.equal(await evaluate('feedProbe.router?.captures ?? 0'), 0, 'No residual input captures');
  await evaluate('feedProbe.router?.dispose()');
  console.log(JSON.stringify({ input, messageActions, reflow, streaming, synthetic, drag, structure, graph, waiting, editor, plain, browser_errors: errors }));
  assert.deepEqual(errors, []);
  for (const run of drag) {
    assert(run.steps.every(s => s.pointer?.[4]), 'pointer captured throughout');
    assert(!run.released.requested, 'drag released');
    assert.equal(run.wheelEnd.within - run.wheelStart.within, 72, 'wheel still uses pixels');
  }
  if (!baseline) {
    for (const {side, lod, width, bubble, ring} of waiting) {
      assert(bubble[0] >= 0 && bubble[1] >= 0, `waiting bubble fits, ${side} at LOD ${lod}, width ${width}`);
      assert(ring[0] >= 0 && ring[1] >= 0 && ring[2] > 0, `waiting ring fits, ${side} at LOD ${lod}, width ${width}`);
    }
    assert.equal(synthetic.after.within, synthetic.before.within, 'same estimated fraction preserves intra-row position');
    assert.equal(synthetic.tail.thumbY + synthetic.tail.thumbH, synthetic.tail.trackTop + synthetic.tail.trackH, 'thumb reaches track end');
    assert(synthetic.tail.winH >= synthetic.tail.vh, 'tail viewport covered under brakes');
    assert(Math.abs(synthetic.lastBottom - synthetic.tail.vh) <= 1, 'last row finishes above reserved inset');
    assert(structure.shortFits, 'short feed fits without scrollbar');
    assert.equal(structure.beforeId, structure.afterId, 'insertion and compression keep the same visible row');
    assert(Math.abs(structure.beforeY - structure.afterY) < 1, 'insertion and compression keep the same position');
    const [cold,warm] = drag;
    assert(cold.steps.every(s => s.thumbH === cold.initial.thumbH), 'virtual window does not resize estimated thumb');
    const before = warm.steps.find(s=>s.dy===32), after = warm.steps.find(s=>s.dy===33);
    assert.equal(warm.previewChange.worldY, before.worldY, 'loading below viewport preserves visible rows');
    assert.equal(warm.previewChange.thumbY, before.thumbY, 'loading below viewport preserves capture point');
    assert.equal(warm.previewChange.thumbH, before.thumbH, 'loading below viewport preserves thumb height');
    assert.equal(warm.steps.at(-1).worldY, warm.released.worldY, 'release redraws thumb without scrolling');
    const rankPerPixel = (cold.initial.count - cold.initial.rankSpan) / (cold.initial.trackH - cold.initial.thumbH);
    assert(cold.steps[0].anchor === cold.initial.anchor &&
      Math.abs(cold.steps[0].rank - cold.initial.rank - rankPerPixel) < 0.002,
      'one cold drag pixel moves by one captured scale increment within the tall row');
    assert(after.worldY - before.worldY > 0 && after.worldY - before.worldY < 25, 'next pixel of drag does not reapply old motion');
  }
} finally {
  clearInterval(inputTimer);
  for (const item of waiters.values()) clearTimeout(item.timer);
  socket?.close(); chrome.kill();
  await new Promise(resolve => { if (chrome.exitCode != null) resolve(); else chrome.once('exit', resolve); });
  await new Promise(resolve => server.close(resolve));
  await rm(profile, { recursive: true, force: true, maxRetries: 3 });
}
