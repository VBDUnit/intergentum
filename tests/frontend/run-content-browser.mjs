// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Запуск: node tests/frontend/run-content-browser.mjs. Только stdlib Node и установленный Chromium.
import { spawn } from 'node:child_process';
import { createServer } from 'node:http';
import { readFile, mkdtemp, rm } from 'node:fs/promises';
import { resolve, extname } from 'node:path';
import { tmpdir } from 'node:os';
import { fileURLToPath } from 'node:url';

const root = fileURLToPath(new URL('../../', import.meta.url));
const server = createServer(async (request, response) => {
  try {
    const pathname = decodeURIComponent(new URL(request.url, 'http://localhost').pathname);
    const path = resolve(root, pathname.startsWith('/static/')
      ? 'modules/gui/frontend/' + pathname.slice('/static/'.length) : '.' + pathname);
    if (!path.startsWith(root)) { response.writeHead(403); response.end(); return; }
    const body = await readFile(path);
    response.writeHead(200, { 'Access-Control-Allow-Origin': '*', 'Content-Type': ({ '.html': 'text/html', '.js': 'text/javascript', '.mjs': 'text/javascript', '.css': 'text/css' })[extname(path)] || 'application/octet-stream' });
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
  const geometry = process.argv.includes('--geometry') ? '?geometry=1' : '';
  const links = process.argv.includes('--link-input');
  const drag = links || process.argv.includes('--drag-input');
  const page = drag ? 'drag-input-browser.html' : process.argv.includes('--embedded-viewers') ? 'embedded-viewers-browser.html'
    : process.argv.includes('--multi-edit') ? 'multi-edit-browser.html'
    : process.argv.includes('--settings-folds') ? 'settings-folds-browser.html'
    : process.argv.includes('--gui-followup') ? 'gui-followup-browser.html'
    : process.argv.includes('--loops') ? 'loop-effects-browser.html' : 'content-browser.html';
  await command('Page.navigate', { url: `http://127.0.0.1:${server.address().port}/tests/frontend/${page}${geometry}` }, sessionId);
  if (!drag && page !== 'multi-edit-browser.html') inputTimer = setInterval(() => { command('Input.dispatchKeyEvent', { type: 'keyDown', key: 'a', code: 'KeyA', windowsVirtualKeyCode: 65 }, sessionId).catch(() => {}); }, 20);
  const deadline = Date.now() + 60000;
  let value;
  while (Date.now() < deadline) {
    const answer = await command('Runtime.evaluate', { expression: 'globalThis.contentTestDone', awaitPromise: true, returnByValue: true }, sessionId);
    if (answer.result?.value) { value = answer.result.value; break; }
    await new Promise(resolve => setTimeout(resolve, 50));
  }
  if (!value) throw Error('Browser stand did not finish');
  if (drag && value.ok) {
    const { runDragInput } = await import('./run-drag-input.mjs');
    await runDragInput((method, params) => command(method, params, sessionId), value.results, links);
  }
  if (page === 'gui-followup-browser.html' && value.ok) {
    clearInterval(inputTimer);
    const evaluate = async expression => {
      const out = await command('Runtime.evaluate', {expression, returnByValue:true}, sessionId);
      if (out.exceptionDetails) throw Error(out.exceptionDetails.exception?.description);
      return out.result.value;
    };
    await evaluate('nativeTabStand()');
    try {
      const trace = [await evaluate('focusTrace()')];
      for (const modifiers of [0, 0, 8]) {
        for (const type of ['rawKeyDown', 'keyUp']) {
          await command('Input.dispatchKeyEvent', {type, modifiers, key:'Tab', code:'Tab', windowsVirtualKeyCode:9}, sessionId);
        }
        trace.push(await evaluate('focusTrace()'));
      }
      const expected = [[true,false,false,true], [false,true,false,true], [false,false,true,true], [false,true,false,true]];
      if (JSON.stringify(trace) !== JSON.stringify(expected)) throw Error('Native Tab order: ' + JSON.stringify(trace));
      value.results.push('native Tab and Shift+Tab preserve independent logical focus');
    } finally { await evaluate('finishTabStand()'); }
  }
  console.log(JSON.stringify({ ...value, browser_errors: errors }));
  if (!value.ok || errors.length) process.exitCode = 1;
} finally {
  clearInterval(inputTimer);
  for (const item of waiters.values()) clearTimeout(item.timer);
  socket?.close(); chrome.kill();
  await new Promise(resolve => { if (chrome.exitCode != null) resolve(); else chrome.once('exit', resolve); });
  await new Promise(resolve => server.close(resolve));
  await rm(profile, { recursive: true, force: true, maxRetries: 3 });
}
