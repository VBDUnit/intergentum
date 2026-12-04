// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Запуск: node tests/frontend/html-viewer-browser.mjs.
import assert from 'node:assert/strict';
import { spawn, spawnSync } from 'node:child_process';
import { mkdtemp, readFile, rm } from 'node:fs/promises';
import { createServer } from 'node:http';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';

const viewer = new URL('../../modules/universal_access/.gui/viewers/html_viewer/', import.meta.url);
const [index, script, style] = await Promise.all(['index.html', 'view.js', 'view.css']
  .map(name => readFile(new URL(name, viewer), 'utf8')));
const jsString = value => JSON.stringify(value).replaceAll('<', '\\u003c');
const external = [];
let wrapper;

const server = createServer((request, response) => {
  if (request.url === '/') {
    response.setHeader('content-type', 'text/html; charset=utf-8');
    response.end(wrapper);
  } else {
    if (request.url.startsWith('/canary')) external.push(request.url);
    response.writeHead(204).end();
  }
});
await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
const profile = await mkdtemp(join(tmpdir(), 'html-viewer-'));
let chrome, socket;
try {
  const origin = `http://127.0.0.1:${server.address().port}`;
  const fixture = `<!doctype html><html><head>
    <meta http-equiv="refresh" content="0;url=${origin}/canary-refresh">
    <style>@import "${origin}/canary-css"; h1 {background: image-set("${origin}/canary-style" 1x)}</style>
    </head><body onload="top.postMessage('guest ran','*')"><h1>Preview</h1>
    <script>top.postMessage('guest ran','*'); fetch('${origin}/canary-script');</script>
    <form action="${origin}/canary-form"><input name="field"></form>
    <iframe src="${origin}/canary-frame"></iframe>
    <a target="_top" href="${origin}/canary-navigation">link</a>
    <img src="${origin}/canary-image"></body></html>`;
  const python = spawnSync(process.env.PYTHON || 'python3.13', ['-c', [
    'import sys',
    'from modules.universal_access.lib.web_preview import prepare',
    'result = prepare(sys.stdin.buffer.read(), False, "", 1048576)',
    'assert result["error"] is None, result',
    'sys.stdout.buffer.write(result["data"])',
  ].join('\n')], { input: fixture, encoding: 'utf8' });
  assert.equal(python.status, 0, python.stderr);
  const prepared = python.stdout;
  assert.ok(prepared.includes('<h1>Preview</h1>'));

  const shell = index.replace('</head>', `<style>${style}</style></head>`).replace('</body>', `<script>
    let restored, saved;
    window.viewer = {
      lang: 'en', theme: 'light', options: {}, onLang() {}, onTheme() {},
      on(event, handler) { if (event === 'restore') restored = handler; },
      setState(state) { saved = state; },
      async call(op) {
        if (op !== 'preview') throw Error(op);
        return { payload: new TextEncoder().encode(${jsString(prepared)}).buffer };
      }
    };
  </script><script>${script}</script><script>
    document.getElementById('page').addEventListener('load', ({target}) => {
      if (!target.srcdoc) return;
      const field = document.getElementById('zoom');
      const viewport = document.getElementById('viewport');
      const width = target.clientWidth;
      restored({ zoom: 2 });
      let zoom = field.value === '200' && saved === undefined;
      document.getElementById('smaller').click();
      zoom &&= field.valueAsNumber < 200;
      document.getElementById('bigger').click();
      zoom &&= field.value === '200' && saved.zoom === 2;
      field.value = '4500';
      field.dispatchEvent(new Event('change'));
      zoom &&= field.value === '3000' && saved.zoom === 30 && target.clientWidth === width &&
        viewport.scrollWidth > viewport.clientWidth && document.getElementById('bigger').disabled;
      field.value = '';
      field.dispatchEvent(new Event('change'));
      zoom &&= field.value === '3000';
      document.getElementById('reset').click();
      zoom &&= field.value === '100' && saved.zoom === 1;
      parent.postMessage({ preview: zoom && target.sandbox.length === 0 && !viewport.hidden &&
        target.contentDocument === null && target.srcdoc.includes('<h1>Preview</h1>') }, '*');
    });
  </script></body>`);
  wrapper = `<!doctype html><meta charset="utf-8"><output id="result">pending</output><script>
    const outer = document.createElement('iframe');
    let guestRan = false;
    outer.setAttribute('sandbox', 'allow-scripts');
    window.addEventListener('message', event => {
      if (event.data === 'guest ran') {
        guestRan = true;
        document.getElementById('result').textContent = 'guest ran';
      }
      if (!guestRan && event.source === outer.contentWindow && event.data?.preview) {
        document.getElementById('result').textContent = 'passed';
      }
    });
    outer.srcdoc = ${jsString(shell)};
    document.body.append(outer);
  </script>`;
  chrome = spawn(process.env.CHROMIUM || 'chromium', [
    '--headless', '--no-sandbox', '--disable-dev-shm-usage', '--disable-background-networking',
    `--user-data-dir=${profile}`, '--remote-debugging-port=0', 'about:blank',
  ], { stdio: ['ignore', 'ignore', 'pipe'] });
  const endpoint = await Promise.race([
    new Promise((resolve, reject) => {
      chrome.on('error', reject);
      chrome.on('exit', code => reject(Error(`Chromium exited ${code}`)));
      let stderr = '';
      chrome.stderr.on('data', data => {
        stderr = (stderr + data).slice(-4096);
        const found = /DevTools listening on (ws:\/\/[^\s]+)/.exec(stderr);
        if (found) resolve(found[1]);
      });
    }),
    delay(15000, undefined, { ref: false }).then(() => { throw Error('Chromium startup timed out'); }),
  ]);
  socket = new WebSocket(endpoint);
  await new Promise((resolve, reject) => { socket.onopen = resolve; socket.onerror = reject; });
  let serial = 0;
  const pending = new Map();
  socket.onmessage = ({ data }) => {
    const reply = JSON.parse(data);
    pending.get(reply.id)?.(reply);
  };
  async function command(method, params, sessionId) {
    const id = ++serial;
    const answer = new Promise(resolve => pending.set(id, resolve));
    socket.send(JSON.stringify({ id, method, params, sessionId }));
    try {
      const reply = await Promise.race([
        answer,
        delay(10000, undefined, { ref: false }).then(() => { throw Error(method + ' timed out'); }),
      ]);
      assert.equal(reply.error, undefined, JSON.stringify(reply));
      return reply.result;
    } finally { pending.delete(id); }
  }
  const { targetId } = await command('Target.createTarget', { url: 'about:blank' });
  const { sessionId } = await command('Target.attachToTarget', { targetId, flatten: true });
  await command('Page.navigate', { url: origin }, sessionId);
  const verified = await command('Runtime.evaluate', {
    expression: `new Promise(resolve => {
      let attempts = 0;
      const check = () => {
        const text = document.getElementById('result')?.textContent;
        if (text && text !== 'pending' || attempts++ > 100) resolve(text);
        else setTimeout(check, 35);
      };
      check();
    })`,
    awaitPromise: true, returnByValue: true,
  }, sessionId);
  assert.equal(verified.result.value, 'passed', JSON.stringify(verified));
  assert.deepEqual(external, []);
  console.log('ok HTML preview zoom, reset and isolation');
} finally {
  socket?.close();
  if (chrome && chrome.exitCode === null && chrome.signalCode === null) {
    chrome.kill();
    await new Promise(resolve => chrome.once('exit', resolve));
  }
  await new Promise(resolve => server.close(resolve));
  await rm(profile, { recursive: true, force: true, maxRetries: 3 });
}
