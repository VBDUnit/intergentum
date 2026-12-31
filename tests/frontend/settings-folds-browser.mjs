// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// node tests/frontend/run-content-browser.mjs --settings-folds
import { createInputRouter } from '../../modules/gui/frontend/src/core/input-router.js';
import { setInputPort } from '../../modules/gui/frontend/vendor/controls/l1/input.js';
import { ContextMenu } from '../../modules/gui/frontend/vendor/controls/l4/contextmenu.js';
import { settingsFormView } from '../../modules/gui/frontend/src/files/settings/form-view.js';
import { createInspectorView } from '../../modules/gui/frontend/src/views/console/inspector-view.js';
import { Bus } from '../../modules/gui/frontend/src/core/bus.js';
import { Lang } from '../../modules/gui/frontend/src/core/lang/index.js';
import { buildObjectModel } from '../../modules/gui/frontend/src/files/settings/object-model.js';
import { createFormRender } from '../../modules/gui/frontend/src/files/settings/form-render.js';

const toggleTitle = { ru: 'Включить', en: 'On' };
const section = (name) => ({ path: [name], markup: { title: name, collapsed: true } });
const field = (path, value, markup = {}) => ({ key: path.join('.'), path, value, markup,
  ...(markup.type === 'entities' ? { entity_write: { writable: true, other_fields: false,
    fields: Object.fromEntries(Object.keys(markup.template).map((name) => [name, true])) } } : {}),
});
const answer = {
  sections: ['main', 'ordered', 'ordinary', 'empty', 'unnamed'].map(section),
  settings: [
    field(['main', 'enabled'], true, { title: toggleTitle }),
    { ...field(['main', 'count'], 3), default: 1, changed: true },
    field(['ordered', 'count'], 3),
    field(['ordered', 'enabled'], true, { title: toggleTitle }),
    field(['ordinary', 'enabled'], true, { title: 'Enabled' }),
    field(['empty', 'enabled'], true, { title: '' }),
    field(['unnamed', 'enabled'], true),
    field(['servers'], { first: {} }, { type: 'entities', catalog: 'servers', collapsed_items: true,
      template: { enabled: { default: true, title: toggleTitle } } }),
  ],
  catalogs: {
    servers: { rows: { first: { title: 'service_with_a_long_unbroken_name_to_fit', description: 'Tool description',
      status: 'Tool error' } } },
  },
};
const verify = (ok, message) => { if (!ok) throw new Error(message); };
const visible = (element) => !!element?.getClientRects().length;
const values = new Map();
Lang.define('en', 'English');
Lang.define('ru', 'Русский');
Lang.choose('en');
const router = createInputRouter(window);
setInputPort(document, router.port);
const src = router.connect();
const p = src.pointer(1), q = src.pointer(2);
const keyboard = src.keyboard(1);
keyboard.bind(p);
const frame = () => new Promise(resolve => requestAnimationFrame(resolve));
function send(pointer, type, node, extra = {}) {
  const b = node.getBoundingClientRect();
  return pointer.send({ type, clientX: b.left + b.width / 2, clientY: b.top + b.height / 2,
    button: 0, buttons: type === 'pointerdown' ? 1 : 0, ...extra });
}
function click(pointer, node) {
  send(pointer, 'pointerdown', node);
  send(pointer, 'pointerup', node);
}
const engaged = [], resets = [];
const view = createFormRender({ host: document.querySelector('#form'), source: {
  engage(f, on) { if (f.k === 'main.count') engaged.push(on); },
  reset(f) { resets.push(f.k); },
  set(f, value) { values.set(f.k, value); refresh(); },
} });
function refresh() { view.setModel(buildObjectModel(answer, values)); }
function sections() { return [...view.root.querySelectorAll('.sform-sec')]; }
try {
  refresh();
  const [main, ordered, ordinary, empty, unnamed] = sections();
  const card = view.root.querySelector('.sform-ent');
  const fold = main.querySelector('.sform-sec__head');
  const mainSwitch = main.querySelector('[role="switch"]');
  const cardSwitch = card.querySelector('[role="switch"]');
  verify(visible(mainSwitch) && visible(cardSwitch) && visible(empty.querySelector('[role="switch"]')),
    'A first switch with an eligible title stays visible while the group is folded');
  verify([ordered, ordinary, unnamed].every((item) => !item.querySelector('[role="switch"]') &&
    !visible(item.querySelector('.ctrl-toggle'))), 'Field order, other titles and omitted titles retain their layout');
  verify(!visible(main.querySelector('.sform-field__label')) && mainSwitch.getAttribute('aria-label').includes('main'),
    'The switch has only an accessible label');
  const title = card.querySelector('.sform-ent__name').getBoundingClientRect();
  const control = cardSwitch.getBoundingClientRect();
  verify(control.left >= title.right && control.top < title.bottom && control.bottom > title.top,
    'The narrow card keeps its switch to the right of the name on the same row');
  verify(!visible(card.querySelector('.sform-ent__summary')), 'The card keeps description and error under the fold');
  card.querySelector('.sform-ent__toggle').click();
  verify([...card.querySelectorAll('.sform-ent__summary')].every(visible), 'Opening the card reveals its description and error');

  mainSwitch.click();
  verify(mainSwitch.getAttribute('aria-checked') === 'false' && values.get('main.enabled') === false
    && fold.getAttribute('aria-expanded') === 'false', 'Changing the setting uses the ordinary edit path and preserves the fold');
  fold.click();
  verify(fold.getAttribute('aria-expanded') === 'true' && main.querySelectorAll('.ctrl-toggle').length === 1,
    'Opening the section keeps one switch');
  const input = main.querySelector('input');
  send(p, 'pointermove', input);
  send(q, 'pointermove', input);
  send(p, 'pointermove', fold);
  verify(String(engaged) === 'true', 'Another pointer still hovers over the field');
  click(q, input);
  send(q, 'pointermove', fold);
  verify(String(engaged) === 'true', 'Logical focus keeps a field engaged after hover ends');
  click(q, fold);
  verify(String(engaged) === 'true,false' && !visible(input), 'Leaving the last focus ends engagement');
  const native = document.activeElement;
  view.focusField('main.count', p.key);
  verify(input.hasAttribute('data-pointer-focus') && native === document.activeElement &&
    fold.getAttribute('aria-expanded') === 'true', 'Reveal restores both fold state and addressed focus');
  const reset = main.querySelector('.sform-sec__body .sform-field__reset');
  verify(visible(reset) && send(p, 'pointerdown', reset), 'Field reset accepts a press');
  click(q, fold);
  click(q, fold);
  send(p, 'pointerup', reset);
  verify(!resets.length && !router.captures, 'Folding cancels an outstanding reset even after reopening');
  click(p, reset);
  verify(String(resets) === 'main.count', 'A fresh press resets the addressed field');
  Lang.choose('ru');
  const localized = sections()[0].querySelector('[role="switch"]');
  verify(localized.getAttribute('aria-label').includes('Включить') && localized.getAttribute('aria-checked') === 'false',
    'Switch placement and value survive a locale change');
  verify(visible(sections()[0].querySelector('input')), 'Reveal persists after a rebuild');
  view.destroy();
  testNames();
  testTabs();
  await testSettings();
  await testInspector();
  globalThis.contentTestDone = { ok: true };
} catch (error) {
  globalThis.contentTestDone = { ok: false, reason: error.stack || error.message };
} finally {
  if (view.root.isConnected) view.destroy();
  router.dispose();
  setInputPort(document, null);
}

function testTabs() {
  const tabs = createFormRender({ host: document.querySelector('#form'), source: {} });
  const ids = ['one', 'two'];
  try {
    tabs.setModel(buildObjectModel({
      header: { tabs: ids.map(id => ({ id, en: id, ru: id })) },
      sections: ids.map(id => ({ path: [id], markup: { tab: id } })),
      settings: ids.map(id => field([id, 'value'], 3)),
    }, new Map()));
    tabs.focusField('one.value', p.key);
    const first = tabs.root.querySelector('input');
    tabs.focusField('two.value', q.key);
    verify(!visible(first) && !first.hasAttribute('data-pointer-focus'), 'Tab switch clears hidden focus');
    tabs.focusField('one.value', p.key);
    verify(visible(first) && first.hasAttribute('data-pointer-focus'), 'A previously mounted tab is revealed before refocusing');
  } finally { tabs.destroy(); }
}

function testNames() {
  const host = document.querySelector('#form');
  const data = field(['groups'], { alpha: {}, beta: {} }, {
    type: 'entities', template: { enabled: { default: true } },
  });
  const group = createFormRender({ host, source: { entities: { rename() {} } } });
  try {
    group.setModel(buildObjectModel({ sections: [], settings: [data] }, new Map()));
    const [a, b] = group.root.querySelectorAll('.sform-ent');
    const before = document.activeElement;
    click(p, a.querySelector('.sform-ent__tools .ctrl-btn'));
    click(q, b.querySelector('.sform-ent__tools .ctrl-btn'));
    const names = group.root.querySelectorAll('.sform-name input[data-pointer-focus]');
    verify(names.length === 2 && names[0].value === 'alpha' && names[1].value === 'beta' &&
      document.activeElement === before, 'Two name editors have independent logical focus without moving DOM focus');
    const cancel = a.querySelector('.sform-name button:last-child');
    click(p, cancel);
    verify(!a.querySelector('.sform-name') && names[1].isConnected && names[1].hasAttribute('data-pointer-focus'),
      'Closing a name editor preserves the other one');
  } finally { group.destroy(); }
}

async function testSettings() {
  const host = document.querySelector('#form');
  const tools = document.createElement('div');
  host.before(tools);
  const settings = { sections: [], settings: [field(['target'], 'here', { type: 'path', kind: 'file' })] };
  const draft = new Map([['target', 'next']]);
  const paths = [], reverted = [], requests = [];
  const sdoc = { answer: settings, draft, readOnly: false, onChange: () => () => {}, addCheck: () => () => {},
    setShown() {}, revert(key) { reverted.push(key); }, set(k, value) { paths.push(value); } };
  const file = { id: 1, name: 'module' };
  const files = { roots: [{ id: 2, name: 'root', kind: 'w' }], settingsFiles: () => [file],
    readSettings: async () => ({ status: 'done', value: settings }) };
  const commands = { send: () => new Promise(resolve => requests.push(entries => resolve({ status: 'done', value: { entries } }))) };
  const form = settingsFormView.create({ host, tools, file, files, sdoc, commands, panel: {} });
  const button = host.querySelector('.sform-field .ctrl-btn');
  const item = text => [...document.querySelectorAll('.ctrl-ctxmenu__item')].find(n => n.textContent.includes(text));
  try {
    const search = host.querySelector('.sform-search input');
    search.value = 'target';
    search.dispatchEvent(new Event('input'));
    await frame();
    click(p, host.querySelector('.sform-search__hit'));
    verify(host.querySelector('.sform-field input').hasAttribute('data-pointer-focus'), 'Search forwards the pointer to the matched field');
    click(p, tools.querySelector('button'));
    const row = document.querySelector('.sform-pop__row');
    click(q, row);
    verify(!reverted.length && row.isConnected, 'A foreign pointer cannot revert a change');
    click(p, row);
    verify(String(reverted) === 'target', 'Only the owner reverts the change');
    keyboard.send({ type: 'keydown', code: 'Escape' });
    verify(!row.isConnected, 'Esc dismisses the summary');
    click(p, button);
    verify(requests.length === 1 && ContextMenu.isOpen(p.key), 'Path chooser keeps its owner while loading');
    requests.shift()([[3, null, 'd', 'child']]);
    await frame();
    click(q, item('child/'));
    verify(!requests.length, 'Foreign press cannot enter a folder');
    click(p, item('child/'));
    verify(requests.length === 1 && ContextMenu.isOpen(p.key), 'Folder navigation retains the menu');
    requests.shift()([[4, null, 'f', 'file.txt']]);
    await frame();
    click(p, item('file.txt'));
    await frame();
    verify(String(paths) === 'root/child/file.txt' && !ContextMenu.isOpen(p.key), 'File selection completes once');
    click(p, button);
    keyboard.send({ type: 'keydown', code: 'Escape' });
    verify(!ContextMenu.isOpen(p.key), 'Esc cancels a pending directory');
    ContextMenu.open({ pointerKey: p.key, source: button, items: [{ id: 1, label: 'other' }] });
    requests.shift()([[5, null, 'f', 'stale']]);
    await frame();
    verify(item('other') && !item('stale'), 'Late directory cannot replace a newer menu');
    ContextMenu.close(p.key);
    button.click();
    verify(ContextMenu.isOpen(), 'The ordinary path picker still opens');
    form.onHide();
    requests.shift()([]);
    await frame();
    verify(!ContextMenu.isOpen(), 'A hidden form cannot reopen a native menu');
  } finally { form.destroy(); tools.remove(); }
}

async function testInspector() {
  const host = document.createElement('div');
  host.style.cssText = 'height:240px;width:650px';
  document.body.append(host);
  const cap = 40;
  const A = { cap, id: Array.from({ length: cap }, (_, i) => String(i + 1)), present: Array(cap).fill(1),
    sgen: Array(cap).fill(1), feedLen: Array(cap).fill(3), toolName: [], kind: [], flags: [] };
  const loads = [];
  let changed, publish;
  const mirror = { A, watch(fn) { changed = fn; return () => {}; },
    openFeed(id, fn) { publish = fn; return () => {}; },
    fetchBody() { return new Promise(resolve => loads.push(resolve)); } };
  const inspector = createInspectorView({}, { mirror });
  inspector.mount(host);
  inspector.onShow();
  try {
    await frame();
    const list = host.querySelector('.insp-list');
    const first = list.firstChild;
    send(p, 'pointerdown', first);
    A.feedLen[0]++;
    changed({});
    inspector.onShow();
    await frame();
    verify(first === list.firstChild && first.textContent.endsWith('(4)'), 'Activity counter refresh preserves the press target');
    send(p, 'pointerup', first);
    await frame();
    verify(Bus.get('selected')?.id === '1', 'A stable row still selects its activity');
    send(p, 'pointerdown', list.children[1]);
    A.sgen[1]++;
    A.id[1] = 'replacement';
    changed({});
    inspector.onShow();
    await frame();
    send(p, 'pointerup', list.children[1]);
    await frame();
    verify(Bus.get('selected')?.id === '1' && !router.captures, 'Reusing a slot cancels the previous press');
    send(q, 'wheel', first, { deltaMode: 1, deltaY: 2, deltaX: 0 });
    verify(list.scrollTop > 0, 'Addressed wheel scrolls the activity list');
    const msg = { slot: 2, sgen: 7, id: 'm', chunks: [{ kind: 'bin', size: 2 }, { kind: 'bin', size: 3 }] };
    const feed = { order: [2], msgs: new Map([[2, msg]]) };
    publish(feed);
    await frame();
    const [a, b] = host.querySelectorAll('.insp-body');
    send(q, 'pointerdown', a);
    click(p, a);
    send(q, 'pointerup', a);
    verify(loads.length === 1 && a.disabled, 'Two simultaneous presses request the body once');
    b.focus();
    msg.chunks = [...msg.chunks, { kind: 'text', text: 'stream' }];
    publish(feed);
    await frame();
    verify(a.isConnected && a.disabled && b.isConnected && document.activeElement === b, 'Streaming keeps unchanged body controls and the pending request');
    click(q, b);
    verify(loads.length === 2, 'An independent body can load in parallel');
    loads[0](new Uint8Array(2));
    await frame();
    verify(!a.isConnected && b.isConnected && host.querySelectorAll('.insp-img').length === 1, 'Only the requested body changes');
    const old = publish;
    click(p, list.children[4]);
    await frame();
    old(feed);
    loads[1](new Uint8Array(3));
    await frame();
    verify(!host.querySelector('.insp-msg') && !router.captures, 'Old feed and body replies cannot affect another selection');
  } finally { inspector.unmount(); host.remove(); }
}
