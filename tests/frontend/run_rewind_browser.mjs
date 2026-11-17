// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Оснастка CDP для отдельного тестового Chromium, не код системы.
// Сначала: python tests/frontend/serve_rewind.py; Chromium с --remote-debugging-port=9223.
const port = Number(process.argv[2] || 9223), httpPort = Number(process.argv[3] || 8766);
const tabs = await (await fetch(`http://127.0.0.1:${port}/json`)).json();
const page = tabs.find((tab) => tab.type === 'page');
if (!page) throw new Error('Тестовая вкладка Chromium не найдена');
const socket = new WebSocket(page.webSocketDebuggerUrl);
await new Promise((resolve, reject) => { socket.onopen = resolve; socket.onerror = reject; });
let serial = 0;
const pending = new Map(), errors = [];
socket.onmessage = ({ data }) => {
  const message = JSON.parse(data); // внешний протокол Chrome DevTools
  if (message.id) { pending.get(message.id)?.(message); pending.delete(message.id); }
  else if (message.method === 'Runtime.exceptionThrown') errors.push(message.params.exceptionDetails);
  else if (message.method === 'Runtime.consoleAPICalled' && ['error', 'warning'].includes(message.params.type))
    errors.push(message.params.args.map((arg) => arg.description || arg.value));
};
const call = (method, params = {}) => new Promise((resolve) => {
  const id = ++serial; pending.set(id, resolve); socket.send(JSON.stringify({ id, method, params }));
});
await call('Network.enable'); await call('Network.setCacheDisabled', { cacheDisabled: true });
await call('Runtime.enable'); await call('Page.enable');
await call('Page.navigate', { url: `http://127.0.0.1:${httpPort}/tests/frontend/rewind-browser.html` });
let result;
const deadline = performance.now() + 120000;
while (performance.now() < deadline) {
  const reply = await call('Runtime.evaluate', { expression: 'window.rewindTestDone', returnByValue: true });
  result = reply.result?.result?.value;
  if (result) break;
  await new Promise((resolve) => setTimeout(resolve, 250));
}
console.log(result || 'TIMEOUT'); console.log(JSON.stringify(errors));
await call('Browser.close'); socket.close();
process.exitCode = result?.startsWith('PASS') && errors.length === 0 ? 0 : 1;
