// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)

import { createModuleTab } from '../../modules/gui/frontend/src/activity-settings/module-tab.js';
import { ACTIVITY_SETTINGS, defineActivitySettingsKind } from '../../modules/gui/frontend/src/activity-settings/activity-settings-kind.js';
import { createActivityCatalog } from '../../modules/gui/frontend/src/activity-settings/catalog.js';
import { createSettingsFocus } from '../../modules/gui/frontend/src/activity-settings/settings-focus.js';
import { buildModel } from '../../modules/gui/frontend/src/files/settings/model.js';
import { Lang } from '../../modules/gui/frontend/src/core/lang/index.js';
import { Bus } from '../../modules/gui/frontend/src/core/bus.js';
import { createSidePanel } from '../../modules/gui/frontend/src/panel/side-panel.js';
import { KIND } from '../../modules/gui/frontend/src/world/world.js';
import { defineCustomTabKind } from '../../modules/gui/frontend/src/custom-tabs/custom-tabs.js';
import { setModuleViewers } from '../../modules/gui/frontend/src/viewers/module-viewers.js';
import { createEmbeddedViewers } from '../../modules/gui/frontend/src/viewers/embedded-viewer.js';

const tick = (ms = 35) => new Promise(resolve => setTimeout(resolve, ms));
async function until(test) {
  const end = performance.now() + 6000;
  while (!test()) {
    if (performance.now() > end) throw new Error('timeout: ' + test);
    await tick();
  }
}
const results = [];
function check(value, name) { if (!value) throw new Error(name); results.push(name); }
const add = (parent = document.body) => parent.appendChild(document.createElement('div'));
const outputs = [];
window.addEventListener('message', event => {
  if (event.data?.exampleChart) outputs.push({ ...event.data, source: event.source });
});
const saw = (v, more = () => true) => outputs.some(x => x.value === v && more(x));
const speedFrames = [];
window.addEventListener('message', event => { if (event.data?.speedTest) speedFrames.push(event.data); });

async function hiddenMount() {
  const host = add(), loads = [];
  const group = createEmbeddedViewers(host, {
    lang: () => 'en', onLang: () => () => {},
    load: () => new Promise(resolve => loads.push(resolve)),
  });
  let ticks = 0;
  const receive = event => { if (event.data === 'hidden-mount-test') ticks++; };
  window.addEventListener('message', receive);
  group.setVisible(false);
  const slot = group.api.mount(host, 'timer');
  check(loads.length === 0 && !host.querySelector('iframe'), 'mounting in a hidden tab does not begin document loading');
  group.setVisible(true);
  group.setVisible(false);
  group.setVisible(true);
  loads[0]('<script>throw new Error("stale document")</script>');
  await tick();
  check(!host.querySelector('iframe'), 'a response from before hiding cannot mount after reentry');
  loads[1]('<script>setInterval(()=>parent.postMessage("hidden-mount-test","*"),30)</script>');
  await until(() => ticks > 0);
  group.setVisible(false);
  check(!host.querySelector('iframe'), 'hiding destroys the frame that owns a running timer');
  await tick(80);
  const stopped = ticks;
  await tick(200);
  check(ticks === stopped, 'the hidden timer no longer sends messages');
  slot.destroy();
  group.destroy();
  window.removeEventListener('message', receive);
  host.remove();
}

async function settings() {
  const template = '#@ viewer = "chart"\n#@ refresh_ms = 70\nlevel = "initial"\n\n' +
    '#@ refresh_ms = 70\nplain = "initial"\n\n' +
    '#@ readonly = true\n#@ viewer = "missing"\nlocked = "read-only"\n\n' +
    '#@ readonly = true\n#@ viewer = "broken"\nbroken = "still-readable"\n';
  const entry = { module: 'gui_probe', tab: 'probe', template, model: buildModel(template) };
  const pending = new Map();
  let reads = 0, wrote = false;
  const commands = { async send(name, { key, changes }) {
    if (name === 'activity_settings_get') return { status: 'done', value: { settings: {
      level: { value: wrote ? 'committed' : 'start', viewer_data: { n: 10 } }, plain: { value: 'start' },
      locked: { value: 'read-only' }, broken: { value: 'still-readable' },
    } } };
    if (name === 'activity_settings_set') { wrote = changes.level === 'draft'; return { status: 'done', value: { result: { level: null } } }; }
    if (pending.has(key)) throw new Error('overlapping polls for ' + key);
    reads++;
    return new Promise(resolve => pending.set(key, setting => { pending.delete(key); resolve({ status: 'done', value: { setting } }); }));
  } };
  const host = add();
  const tab = createModuleTab({ host, commands, activity: 'agent_probe', entry });
  tab.setVisible(true);
  await tab.load();
  await until(() => saw(10) && pending.has('level') && pending.has('plain'));
  const chart = host.querySelector('iframe[title="chart"]');
  check(chart.getAttribute('sandbox') === 'allow-scripts', 'field viewer is sandboxed');
  const input = host.querySelector('input');
  const plain = host.querySelectorAll('input')[1];
  input.focus();
  input.value = 'draft';
  input.dispatchEvent(new Event('input', { bubbles: true }));
  pending.get('level')({ value: 'new', viewer_data: { n: 19 } });
  pending.get('plain')({ value: 'plain update' });
  await until(() => saw(19) && plain.value === 'plain update');
  check(input.value === 'draft' && document.activeElement === input && chart === host.querySelector('iframe[title="chart"]'),
    'poll preserves draft and iframe, plain field also refreshes');
  check(host.querySelectorAll('output').length === 2 && host.textContent.includes('read-only'), 'readonly fields show selectable values');
  await until(() => host.textContent.includes('broken chart') && host.textContent.includes('missing chart'));
  check(host.textContent.includes('still-readable'), 'runtime failure leaves a usable field');
  document.documentElement.dataset.theme = 'light';
  Lang.choose('ru');
  await until(() => saw(10, x => x.lang === 'ru' && x.theme === 'light'));
  check(chart === host.querySelector('iframe[title="chart"]'), 'theme and language keep the field iframe');
  await until(() => pending.has('level'));
  input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }));
  await until(() => wrote);
  tab.setVisible(false);
  check(!host.querySelector('iframe'), 'hiding a settings tab removes its frames synchronously');
  const before = reads;
  pending.get('level')({ value: 'stale', viewer_data: { n: 99 } });
  pending.get('plain')?.({ value: 'stale' });
  await tick(160);
  check(!saw(99) && reads === before, 'hidden tab stops polling and drops stale response after write');
  tab.setVisible(true);
  await until(() => pending.has('level'));
  pending.get('level')({ value: 'fallback' });
  await until(() => saw('fallback'));
  check(chart !== host.querySelector('iframe[title="chart"]') && !saw(99), 'show remounts once and forwards value when viewer_data is absent');
  Object.defineProperty(document, 'hidden', { configurable: true, value: true });
  try {
    document.dispatchEvent(new Event('visibilitychange'));
    const beforeBackground = reads;
    for (const flush of [...pending.values()]) flush({ value: 'background', viewer_data: { n: 98 } });
    await tick(160);
    check(!host.querySelector('iframe') && reads === beforeBackground && !saw(98),
      'background browser page also stops field polling and destroys its iframe');
  } finally { delete document.hidden; }
  document.dispatchEvent(new Event('visibilitychange'));
  await until(() => !!host.querySelector('iframe[title="chart"]'));
  tab.destroy();
  host.remove();
}

function custom(native) {
  const marker = native ? 31 : 42;
  const module = 'gui_probe';
  const descriptor = { module, tab: native ? 'native' : 'sandboxed', native };
  const src = `export function mount(host, api) {
    const record = api.viewers.mount(host, 'chart');
    record.setData({n:${marker}});
    const relay = e => { if (e.data?.exampleChart && parent !== window) parent.postMessage(e.data, '*'); };
    if (parent !== window) window.addEventListener('message', relay);
    const off = api.on('open', data => record.setData(data));
    return { destroy() { off(); window.removeEventListener('message', relay); } };
  }`;
  let definition, opened = null;
  const callbacks = new Set();
  const tabs = {
    byId: () => descriptor, title: () => descriptor.tab, event() {}, savedState() {}, openedData: () => opened,
    onOpen(fn) { callbacks.add(fn); return () => callbacks.delete(fn); },
    watch: () => () => {}, source: () => Promise.resolve(src),
  };
  const mirror = {
    moduleFramesOf: () => null, watchModuleFrames: () => () => {},
    worldView: { state: {}, watch: () => () => {} },
  };
  defineCustomTabKind({ defineKind(_key, value) { definition = value; }, open() {} }, tabs, mirror);
  const tab = definition.create(module + '.' + descriptor.tab);
  document.body.append(tab.el);
  tab.onShow();
  return { tab, marker, update(data) { opened = data; for (const cb of callbacks) cb(module + '.' + descriptor.tab, data); } };
}

async function generationSpeed() {
  const path = '../../modules/inference/.gui/';
  const root = path + 'viewers/generation_speed/';
  const [template, html, css, code] = await Promise.all([
    path + 'activity_settings/inference.toml', root + 'index.html', root + 'chart.css', root + 'chart.js',
  ].map(async name => (await fetch(name)).text()));
  // Read actual viewer text and palette from inside the frame without granting it the host origin.
  const inspectCurves = `
    const plotEnds = new WeakMap();
    const originalMove = Path2D.prototype.moveTo;
    const originalCurve = Path2D.prototype.bezierCurveTo;
    const drawing = CanvasRenderingContext2D.prototype;
    const originalTransform = drawing.setTransform;
    const originalStart = drawing.moveTo;
    const originalLine = drawing.lineTo;
    let curves = 0, bounded = true, dividers = [], lineStart;
    drawing.setTransform = function(...values) {
      curves = 0;
      bounded = true;
      dividers = [];
      return originalTransform.apply(this, values);
    };
    drawing.moveTo = function(x, y) {
      lineStart = x;
      return originalStart.call(this, x, y);
    };
    drawing.lineTo = function(x, y) {
      if (x === lineStart) dividers.push(this.getLineDash().length);
      return originalLine.call(this, x, y);
    };
    Path2D.prototype.moveTo = function(x, y) {
      plotEnds.set(this, y);
      return originalMove.call(this, x, y);
    };
    Path2D.prototype.bezierCurveTo = function(x1, y1, x2, y2, x, y) {
      const low = Math.min(plotEnds.get(this), y) - 1e-7;
      const high = Math.max(plotEnds.get(this), y) + 1e-7;
      bounded &&= [y1, y2].every(coordinate => coordinate >= low && coordinate <= high);
      plotEnds.set(this, y);
      curves++;
      return originalCurve.call(this, x1, y1, x2, y2, x, y);
    };
  `;
  const probe = `
    function inspect() {
      parent.postMessage({ speedTest: true, latest: document.querySelector('#current').textContent,
        label: document.querySelector('#current-label').textContent, curves, bounded, dividers,
        boundary: document.querySelector('#message-boundary').textContent,
        windowLabel: document.querySelector('#sample-window').textContent,
        accent: getComputedStyle(document.querySelector('#panel')).getPropertyValue('--accent').trim() }, '*');
    }
    viewer.on('data', inspect); viewer.onTheme(inspect); viewer.onLang(inspect);
  `;
  const doc = html.replace('</head>', '<style>' + css + '</style></head>')
    .replace('</body>', '<script>' + inspectCurves + code + probe + '</script></body>');
  setModuleViewers({
    async embeddedDocument(module, name) {
      if (module !== 'inference' || name !== 'generation_speed') throw new Error('wrong speed viewer');
      return doc;
    },
    watchRegistry: () => () => {},
  });
  const data = { status: 'receiving', limit: 64, points: [[1, 12.5], [2, 30], [4, 22], [6, 19.5]],
    breaks: [2], boundaries: [2],
    stats: { current: 19.5, average: 20.7, minimum: 12.5, maximum: 30, median: 19.5 } };
  const setting = { value: 'Text fallback', readonly: true, viewer_data: data };
  const host = add();
  host.style.width = '600px';
  document.documentElement.dataset.theme = 'dark';
  Lang.choose('en');
  const tab = createModuleTab({ host, activity: 'agent_speed',
    entry: { module: 'inference', tab: 'inference', template, model: buildModel(template) },
    commands: { async send(name) {
      return { status: 'done', value: name === 'activity_settings_get'
        ? { settings: { 'metrics.generation_speed': setting, 'model.provider': { value: 'lmstudio' } } } : { setting } };
    } } });
  tab.setVisible(true);
  await tab.load();
  await until(() => speedFrames.some(f => f.label === 'Latest' && f.latest === '19.5' && f.accent === '#ffd600'));
  check(speedFrames.some(f => f.curves === 2 && f.bounded && f.dividers.length === 1 && f.dividers[0] === 0 &&
    f.boundary === 'New message' && f.windowLabel === 'Recent samples · 4 / 64'),
    'inference chart draws bounded curves and a solid divider between separate messages');
  const frame = host.querySelector('iframe[title="generation_speed"]');
  const row = frame.closest('.sform-field');
  const bounds = () => ({ chart: frame.getBoundingClientRect(), row: row.getBoundingClientRect(),
    text: row.querySelector('output').getBoundingClientRect() });
  const providerLabel = host.querySelector('.sform-field__label[title="model.provider"]');
  const providerControl = providerLabel.closest('.sform-field').querySelector('.sform-field__ctl');
  check(providerControl.getBoundingClientRect().left > providerLabel.getBoundingClientRect().right,
    'ordinary settings still use two columns in a wide panel');
  for (const width of [600, 320]) {
    host.style.width = width + 'px';
    const rect = bounds();
    check(rect.chart.width >= rect.row.width - 1 && rect.text.top >= rect.chart.bottom - 1,
      `read-only chart fills its ${width}px row and keeps its fallback text below`);
  }
  document.documentElement.dataset.theme = 'light';
  Lang.choose('ru');
  await until(() => speedFrames.some(f => f.label === 'Последняя' && f.latest === '19,5' && f.accent === '#c79300' &&
    f.boundary === 'Новое сообщение' && f.windowLabel === 'Последние замеры · 4 / 64'));
  check(frame === host.querySelector('iframe[title="generation_speed"]') && host.textContent.includes('Text fallback'),
    'inference chart uses the same iframe in both themes and locales and keeps the textual value');
  tab.destroy();
  host.remove();
}

async function settingsSelection() {
  const ids = ['agent_first', 'agent_second', 'tool_bridge', 'agent_third'];
  const off = () => () => {};
  const mirror = {
    byId: new Map(ids.map((id, slot) => [id, slot])),
    A: { id: ids, kind: [KIND.AGENT, KIND.AGENT, KIND.TOOL, KIND.AGENT], toolName: [null, null, 'bridge', null] },
    watch: off, listen: off,
  };
  const tabs = [
    { module: 'gui', tab: 'look', order: 0, for: ['agent', 'tool'], template: 'label = ""' },
    { module: 'gui_probe', tab: 'diagnostics', for: ['agent'], template:
      '#@ refresh_ms = 70\n#@ viewer = "chart"\nlabel = ""' },
  ];
  const reads = [];
  const commands = { async send(name, { activity }) {
    if (name === 'activity_tabs') return { status: 'done', value: { tabs } };
    const setting = { value: activity, viewer_data: { n: activity } };
    if (name === 'activity_settings_get') return { status: 'done', value: { settings: { label: setting } } };
    if (name === 'activity_setting_get') {
      reads.push(activity);
      return { status: 'done', value: { setting } };
    }
    throw new Error('unexpected command ' + name);
  } };
  const host = add();
  host.style.cssText = 'position:fixed;inset:0';
  const panel = createSidePanel({});
  const catalog = createActivityCatalog(mirror, commands);
  panel.mount(host);
  defineActivitySettingsKind(panel, { mirror, commands, catalog });
  const focus = createSettingsFocus(panel);
  const diagnostics = 'gui_probe/diagnostics';
  const activeTab = () => host.querySelector('.side-panel__content:not([hidden]) [role="tab"][aria-selected="true"]')?.dataset.id;
  async function select(id) {
    Bus.set('selected', { kind: 'activity', id }, 'graph');
    await until(() => panel.active?.id === id && activeTab());
  }
  try {
    focus.open(ids[0]);
    await until(() => activeTab() === 'gui/look');
    host.querySelector('[role="tab"][data-id="gui_probe/diagnostics"]').click();
    await until(() => reads.includes(ids[0]) && saw(ids[0]));
    panel.pin(ACTIVITY_SETTINGS + ':' + ids[0]);

    await select(ids[1]);
    check(activeTab() === diagnostics, 'switching agents keeps the chosen module tab');
    await until(() => reads.includes(ids[1]) && saw(ids[1]));
    const previousReads = reads.filter(id => id === ids[0]).length;
    check(!panel.contentOf(ACTIVITY_SETTINGS, ids[0]).el.querySelector('iframe'),
      'the previous pinned settings stop their viewer on hide');
    await tick(160);
    check(reads.filter(id => id === ids[0]).length === previousReads, 'the previous agent stops field polling');

    await select(ids[2]);
    check(activeTab() === 'gui/look', 'an activity without the chosen tab falls back to its first tab');
    await select(ids[3]);
    check(activeTab() === diagnostics, 'fallback preserves the choice for the next compatible agent');
    host.querySelector('.side-panel__content:not([hidden]) [role="tab"][data-id="gui/look"]').click();
    await select(ids[0]);
    check(activeTab() === 'gui/look', 'a manual selection also carries over to already open settings');
  } finally {
    focus.destroy();
    panel.destroy();
    catalog.destroy();
    host.remove();
  }
}

try {
  if (!Lang.has('ru')) Lang.define('ru', 'Russian');
  if (!Lang.has('en')) Lang.define('en', 'English');
  Lang.choose('en');
  const chartRoot = '../_dummies/gui_stand/gui_probe/.gui/viewers/chart/';
  const [html, code] = await Promise.all([fetch(chartRoot + 'index.html'), fetch(chartRoot + 'chart.js')]).then(xs => Promise.all(xs.map(x => x.text())));
  const doc = html.replace('</body>', '<script>' + code + '</script></body>');
  setModuleViewers({
    async embeddedDocument(module, name) {
      if (module !== 'gui_probe') throw new Error('wrong module');
      if (name === 'missing') throw new Error('missing chart');
      if (name === 'broken') return '<script>throw new Error("broken chart")</script>';
      if (name !== 'chart') throw new Error('wrong viewer');
      return doc;
    },
    watchRegistry: () => () => {},
  });
  await hiddenMount();
  await settings();
  await settingsSelection();
  const a = custom(true), b = custom(false);
  await until(() => saw(a.marker) && saw(b.marker));
  const frame = a.tab.el.querySelector('iframe');
  a.update({ n: 34 });
  b.update({ n: 44 });
  await until(() => saw(34) && saw(44));
  check(frame === a.tab.el.querySelector('iframe'), 'trusted and isolated tabs update independent viewer instances');
  a.tab.onHide();
  check(!a.tab.el.querySelector('iframe'), 'trusted tab hides its viewer but keeps its model');
  a.update({ n: 54 });
  await tick(80);
  check(!saw(54), 'hidden trusted viewer does not consume new data');
  a.tab.onShow();
  await until(() => saw(54));
  check(a.tab.el.querySelector('iframe') !== frame, 'returning to trusted tab mounts the latest value once');
  b.tab.onHide();
  b.update({ n: 64 });
  await tick(150);
  check(!saw(64), 'hidden isolated viewer does not consume new data');
  b.tab.onShow();
  await until(() => saw(64));
  a.tab.destroy();
  b.update({ n: 45 });
  await until(() => saw(45));
  b.tab.destroy();
  check(!a.tab.el.isConnected && !b.tab.el.isConnected, 'closing one tab leaves the other live and then releases both');
  await generationSpeed();
  globalThis.contentTestDone = { ok: true, results };
} catch (error) {
  globalThis.contentTestDone = { ok: false, results, error: error.stack };
}
