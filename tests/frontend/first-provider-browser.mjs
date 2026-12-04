// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Browser driver for tests.stand.gui.run_first_provider_browser; all credentials stay on private pipes.
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import assert from 'node:assert/strict';
const input = [];
for await (const chunk of process.stdin) input.push(chunk);
const cfg = JSON.parse(Buffer.concat(input));
assert.equal(new URL(cfg.url).hostname, '127.0.0.1');
const local = new URL(cfg.endpoint).hostname === '127.0.0.1';
assert(cfg.savedLocal ? local && !cfg.key :
  local ? cfg.key === 'loopback-test-only' : cfg.endpoint === 'https://api.deepseek.com/v1');
const chrome = spawn(cfg.chromium, ['--headless', '--no-sandbox', '--disable-dev-shm-usage',
  '--disable-background-networking', '--remote-debugging-pipe', '--window-size=1440,960',
  '--user-data-dir=' + cfg.profile, 'about:blank'], { stdio: ['ignore', 'ignore', 'ignore', 'pipe', 'pipe'] });
let buffer = '', id = 0, session;
const pending = new Map();
chrome.stdio[4].setEncoding('utf8');
chrome.stdio[4].on('data', data => {
  buffer += data;
  for (let split; (split = buffer.indexOf('\0')) >= 0;) {
    const message = JSON.parse(buffer.slice(0, split)); buffer = buffer.slice(split + 1);
    pending.get(message.id)?.(message); pending.delete(message.id);
  }
});
function command(method, params, sessionId) {
  const num = ++id;
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(Error('Timeout ' + method)), 20000);
    pending.set(num, msg => {
      clearTimeout(timer);
      if (msg.error) reject(Error(method + ' failed')); else resolve(msg.result);
    });
    chrome.stdio[3].write(JSON.stringify({ id: num, method, params, sessionId }) + '\0');
  });
}
async function evaluate(expression) {
  const result = await command('Runtime.evaluate', { expression, returnByValue: true }, session);
  if (result.exceptionDetails) throw Error('Browser action failed');
  return result.result.value;
}
async function until(label, expr) {
  for (let n = 0; n < 180; n++) {
    if (await evaluate(expr)) { console.log(label); return; }
    await new Promise(resolve => setTimeout(resolve, 200));
  }
  throw Error('Timed out at ' + label);
}
async function openWindow() {
  const { targetId } = await command('Target.createTarget', { url: 'about:blank' });
  ({ sessionId: session } = await command('Target.attachToTarget', { targetId, flatten: true }));
  await command('Page.navigate', { url: cfg.url }, session);
}
async function prepareConnection(key) {
  await openWindow();
  await until('Welcome screen opened', 'document.querySelector(".g-setup__cfg")?.getBoundingClientRect().width > 0');
  await evaluate('document.querySelector(".g-setup__cfg").click()');
  await until('Provider settings opened from welcome screen', 'document.querySelector(".sform-ents__bar > button")');
  await evaluate(`globalThis.field = (parent, label) => [...parent.querySelectorAll('.sform-field')].find(
    r => label.includes(r.querySelector('label')?.textContent));
    globalThis.fill = (input, value) => { input.focus(); input.value = value;
      input.dispatchEvent(new Event('input',{bubbles:true})); input.blur(); };
    document.querySelector('.sform-ents__bar > button').click();
    document.querySelector('.sform-name .ctrl-select').click();
    [...document.querySelectorAll('.ctrl-select__item')].find(e=>e.textContent==='DeepSeek').click();
    [...document.querySelectorAll('.sform-name button')].find(b=>['Add','Добавить'].includes(b.textContent)).click();`);
  await until('DeepSeek connection created in the form', 'document.querySelector(".sform-ent__advanced")');
  await evaluate(`globalThis.card = () => document.querySelector('.sform-ent');
    if (card().hasAttribute('data-collapsed')) card().querySelector('[aria-expanded=false]').click();
    card().querySelector('.sform-ent__advanced').open = true;`);
  const addr = "field(card(), ['Адрес сервера','Server URL']).querySelector('input')";
  assert.equal(await evaluate(addr + '.value'), 'https://api.deepseek.com/v1');
  if (local) await evaluate('fill(' + addr + ',' + JSON.stringify(cfg.endpoint) + ')');
  assert.equal(await evaluate(addr + '.value'), cfg.endpoint);
  await evaluate("card().querySelector('.sform-secret button').click()");
  await until('Password editor available before saving', 'document.querySelector(".sform-secret input[type=password]")');
  for (const width of [320, 540, 860]) {
    assert(await evaluate(`(() => {
      const secret = card().querySelector('.sform-secret'), form = secret.closest('.sform');
      form.style.width = '${width}px';
      const rect = el => el.getBoundingClientRect();
      const row = rect(secret.closest('.sform-field')), hint = rect(secret.querySelector('.sform-secret__state'));
      const input = rect(secret.querySelector('.ctrl-textfield')), buttons = [...secret.querySelectorAll('button')].map(rect);
      form.style.removeProperty('width');
      return hint.width >= row.width - 2 && hint.bottom <= input.top + 1 &&
        buttons.every(b => b.top >= input.bottom - 1 && b.left >= row.left - 1 && b.right <= row.right + 1);
    })()`), 'Secret editor layout at ' + width);
  }
  await evaluate('fill(document.querySelector(".sform-secret input[type=password]"),' + JSON.stringify(key) + ')');
  return session;
}
async function submitKey() {
  await evaluate(`[...card().querySelectorAll('.sform-secret button')].find(b=>
    ['Установить ключ','Set API key'].includes(b.textContent)).click()`);
}
async function emptyDemoScene() {
  await openWindow();
  await until('Live GUI available', 'window.__app?.mirror?.backendSource');
  await evaluate("window.__app.mirror.start({ ...window.__app.mirror.mockSource, scenario: 'empty' })");
  await until('Empty scene offers demo', 'document.querySelector(".g-prov")?.getBoundingClientRect().width > 0');
  await evaluate('document.querySelector(".g-prov").click()');
  await until('Demo task field available', 'document.querySelector(".g-ta")?.getBoundingClientRect().width > 0');
  assert.equal(await evaluate('window.__app.panel.count'), 0);
  await evaluate(`const task = document.querySelector('.g-ta');
    task.value = 'Demo task'; task.dispatchEvent(new Event('input'));
    document.querySelector('.g-create').click();`);
  await until('Demo agent appeared', '[...window.__app.mirror.byId.values()].some(slot => window.__app.mirror.A.kind[slot] === 1)');
}
async function firstConnection() {
  const first = await prepareConnection(cfg.key);
  // A second tab edits the same new card before the first one commits it.
  const second = local ? await prepareConnection('unused-racing-test-key') : null;
  session = first;
  await submitKey();
  await until('Connection and protected key saved', `[...document.querySelectorAll('.sform-secret__state')]
    .some(e=>e.textContent.includes('•••'))`);
  if (second) {
    session = second;
    await submitKey();
    await until('Other tab reported the conflicting save', `document.body.textContent.includes('Карточка не сохранена')
      || document.body.textContent.includes('Could not save the connection')
      || document.body.textContent.includes('Не записано') || document.body.textContent.includes('Not saved')`);
    session = first;
  }
}
try {
  if (cfg.savedLocal) await openWindow();
  else await firstConnection();
  await until('Agent creation available', `document.querySelector('.g-create')?.getBoundingClientRect().width > 0
    && !document.querySelector('.g-create').disabled`);
  await evaluate(`const task = document.querySelector('.g-ta');
    task.value = 'Return the three words FIRST CONNECTION OK joined with hyphens, and nothing else.';
    task.dispatchEvent(new Event('input',{bubbles:true}));
    document.querySelector('.g-create').click();`);
  if (!cfg.ambiguous) {
    await until('Agent reply received', 'document.body.textContent.includes(' + JSON.stringify(cfg.answer) + ')');
  } else await until('Agent task submitted', 'document.querySelector(".g-ta")?.value === ""');
  if (local && !cfg.savedLocal) await emptyDemoScene();
} finally {
  if (chrome.exitCode === null) { const closed = once(chrome, 'exit'); chrome.kill(); await closed; }
}
