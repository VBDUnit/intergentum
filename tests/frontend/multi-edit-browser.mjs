// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
import {createGraphBinding} from '/static/src/views/graph/graph-binding.js';
import {installNodeContent} from '/static/src/views/graph/node-content.js';
import {Ticker} from '/static/vendor/controls/l1/ticker.js';
import {createWorld, takeChanges} from '/static/src/world/world.js';
import {applyFrameBytes} from '/static/src/world/apply.js';
import {encodeBlock} from '/static/src/stream/codec078/writer.js';
import * as B from '/static/src/stream/frame/build.js';

import {createInputRouter} from '/static/src/core/input-router.js';
import {setInputPort} from '/static/vendor/controls/l1/input.js';
import {Composer} from '/static/vendor/controls/l4/composer.js';
import {TextField} from '/static/vendor/controls/l4/textfield.js';
import {MdEditor} from '/static/vendor/controls/l4/md_editor.js';
import {ColorPicker} from '/static/vendor/controls/l4/color_picker.js';
import {Feed} from '/static/vendor/controls/l4/feed.js';
import {createComposerBox} from '/static/src/views/feed/composer-box.js';
import {Lang} from '/static/src/core/lang/index.js';
import {defineLanguages} from '/static/src/lang/index.js';

defineLanguages();
Lang.choose('en');
const results = [];
function check(ok, label) {
  if (!ok) throw Error(label);
  results.push(label);
}
const frame = () => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
function host(height) {
  const root = document.createElement('section');
  if (height) root.style.height = height + 'px';
  document.body.append(root);
  return root;
}
const router = createInputRouter(window);
setInputPort(document, router.port);
const source = router.connect();
const devices = Array.from({length: 15}, (_, id) => {
  const p = source.pointer(id), k = source.keyboard(id);
  k.bind(p);
  return {p, k, key: p.key,
    write: text => k.send({type: 'text', text}),
    press(code, mods = {}) {
      const handled = k.send({type: 'keydown', code, ...mods});
      k.send({type: 'keyup', code, ...mods});
      return handled;
    },
    click(node) {
      const r = node.getBoundingClientRect();
      const at = {button: 0, clientX: r.left + 12, clientY: r.top + r.height / 2};
      p.send({type: 'pointerdown', ...at, buttons: 1});
      p.send({type: 'pointerup', ...at, buttons: 0});
    },
  };
});
const [a, b, c] = devices;
const ctrl = {ctrlKey: true}, shift = {shiftKey: true};
function lease(type, opts = {}) {
  const field = type.lease(), root = host();
  field.mount(root, opts);
  field.dispose = () => { field.unmount(); field.node.remove(); type.release(field); root.remove(); };
  return field;
}
const text = c => c.getChunks().map(ch => ch.text ?? '@').join('');
const milk = [{type: 'text', text: '**milk**'}];

async function editors() {
  const second = lease(Composer), first = lease(Composer);
  first.setChunks(milk);
  first.focus();
  first.setSelection(0, 4);
  check(getSelection().toString() === 'milk', 'Browser selection on the last mounted editor');
  document.execCommand('insertText', false, 'tea');
  first.setSelection(0, 3);
  b.click(second.body);
  check(b.write('**milk**') && !second.rich && first.rich && second.body.textContent === '**milk**', 'Literal Markdown in the second field');
  const letters = document.createRange();
  letters.selectNodeContents(second.body.firstChild);
  const r = letters.getBoundingClientRect();
  const drag = (type, x) => b.p.send({type, clientX: x, clientY: r.top + r.height / 2,
    button: 0, buttons: type === 'pointerup' ? 0 : 1});
  drag('pointerdown', r.left + 0.1);
  drag('pointermove', r.right - 0.1);
  drag('pointerup', r.right - 0.1);
  check(second.getSelection().length === 8 && second.node.querySelector('.ctrl-text-range span'), 'Pointer selection paints the whole source line');
  b.press('End', ctrl);
  b.press('ArrowLeft', shift);
  b.press('ArrowLeft', shift);
  check(second.getSelection().length === 2 && second.getSelectedChunks()[0]?.text === '**', 'Source selection includes visible stars');
  b.press('ContextMenu');
  check(b.press('Escape') && second.hasFocus(b.key) && document.activeElement === first.body, 'Context menu returns focus to the same writer');
  b.write('🥛');
  check(text(second) === '**milk🥛', 'Replace selected source');
  b.press('KeyZ', ctrl);
  check(text(second) === '**milk**' && second.getSelection().length === 2, 'Local undo restores the range');
  b.press('KeyY', ctrl);
  b.press('Backspace');
  b.press('Enter', shift);
  b.write('e\u0301👨‍👩‍👧‍👦');
  b.press('Backspace');
  b.press('Backspace');
  check(text(second) === '**milk\n', 'One deletion per grapheme including ZWJ and combining mark');
  b.write('ok');
  second.setSelection(2, 4);
  second.insertChunk({type: 'blob', id: 'opaque', loading: true});
  second.updateChunk('opaque', {loading: false, failed: true});
  check(text(second) === '**@\nok' && second.getChunks()[1].failed, 'Attachment replaces the selected range as a unit');
  b.press('Backspace');
  check(text(second) === '**\nok', 'Delete one atom');
  check(getSelection().toString() === 'tea' && document.activeElement === first.body &&
    !second.body.isContentEditable, 'Native selection unaffected');
  document.execCommand('undo');
  check(text(first) === '**milk**', 'Native undo and formatting retained');
  first.body.blur();
  check(!second.rich, 'No mid-edit promotion');
  const next = lease(Composer);
  next.focus(c.key);
  c.write('**hello**');
  check(next.rich && next.body.textContent === 'hello' && !second.rich, 'New explicit entry after first writer leaves');
  second.focus(a.key);
  check(!a.write('bad') && b.write('!'), 'Cannot displace a writer');
  second.dispose();
  const pooled = lease(Composer);
  check(!b.write('stale') && !a.write('stale') && !pooled.getLength(), 'Pooled field does not inherit input');
  next.dispose();
  pooled.dispose();
  const plain = lease(Composer, {rich: false});
  plain.focus(b.key);
  first.focus();
  check(!first.rich && !plain.rich && first.body.contentEditable === 'plaintext-only', 'First has rich disabled, browser enters second');
  plain.update({rich: true});
  check(!plain.rich, 'Live editor keeps its setting');
  first.body.blur();
  plain.dispose();
  first.focus();
  check(first.rich && first.body.textContent === 'milk', 'Single browser writer returns to WYSIWYG');
  first.dispose();
}

function fifteen() {
  const count = devices.length;
  for (const reverse of [false, true]) {
    const fields = devices.map(() => lease(Composer));
    const extra = router.connect();
    try {
      // Второй источник заново использует те же ID в обратном порядке.
      // Клавиатуры не совпадают по ID с целями. Ввод чередуется по полям.
      const writers = reverse ? devices.map((_, i) => {
        const id = count - i - 1;
        const p = extra.pointer(id), k = extra.keyboard((id + 1) % count);
        k.bind(p);
        return {key: p.key, k, write: text => k.send({type: 'text', text})};
      }) : devices;
      const order = Array.from(fields.keys());
      if (!reverse) order.reverse();
      for (const i of order) fields[i].focus(writers[i].key);
      for (const part of ['α', '🇰🇷', '漢字', '🙌🏿']) writers.forEach((d, i) => d.write(i + part));
      const values = fields.map((_, i) => i + 'α' + i + '🇰🇷' + i + '漢字' + i + '🙌🏿');
      check(fields.every((f, i) => f.rich === (i === order[0]) && text(f) === values[i] &&
        f.node.querySelector('.ctrl-text-range')), '15 writers, one rich editor, interleaved Unicode, reverse=' + reverse);
      if (reverse) {
        writers.forEach((d, i) => { if (i % 3 === 1) d.k.close(); });
        writers.forEach(d => d.write('!'));
        check(fields.every((f, i) => text(f) === values[i] + (i % 3 === 1 ? '' : '!')),
          '15 pointers and 10 keyboards keep their original destinations');
      }
    } finally { fields.forEach(f => f.dispose()); extra.close(); }
  }
}

async function otherFields() {
  const commits = [];
  const x = lease(TextField, {onChange: v => commits.push(v)}), y = lease(TextField);
  x.focus(a.key);
  a.write('key');
  x.update({value: 'stale'});
  check(x.input.value === 'key', 'Remote value held while writing');
  a.press('Tab');
  check(y.hasFocus(a.key) && commits.join() === 'key', 'Tab commits exactly once');
  a.write('β');
  b.click(x.input);
  b.press('KeyA', ctrl);
  b.write('γ');
  check(x.input.value === 'γ' && y.input.value === 'β', 'Two form fields');
  x.dispose();
  y.dispose();
  const one = host(170), two = host(170);
  const md = new MdEditor({host: one, mode: 'code'}), other = new MdEditor({host: two, doc: md.doc, mode: 'rich'});
  md.focus(a.key);
  a.write('a');
  other.focus(b.key);
  check(!b.write('wrong') && md.doc.line(0) === 'a', 'Single writer for shared TextDoc');
  a.press('Slash', ctrl);
  a.write('b');
  check(md.mode === 'rich' && md.doc.line(0) === 'ab' && document.activeElement === document.body, 'File mode switch keeps the pointer, no DOM focus');
  const saved = md.onHide();
  md.onShow('test', {lod: 2, state: saved});
  check(!a.write('wrong'), 'No stale target on hide/show');
  other.destroy();
  md.destroy();
  one.remove();
  two.remove();
  await frame();
}

async function boxes() {
  const calls = [], uploads = [];
  const roots = [host(), host()];
  const [one, two] = roots.map((root, id) => createComposerBox(root, {
    send: chunks => new Promise(resolve => calls.push({id, chunks, resolve})),
    uploads: {start(file) {
      let fail, finish;
      const done = new Promise((ok, no) => { finish = ok; fail = no; });
      let failed = false, loading = true;
      const up = {done, ready: Promise.resolve(file.name), state: () => ({loading, failed}),
        cancel() { this.cancelled = true; },
        fail() { loading = false; failed = true; fail({reason: 'upload_failed'}); },
        finish() { loading = false; finish(); }};
      uploads.push(up);
      return up;
    }},
  }));
  const body = box => box.el.querySelector('.ctrl-composer__body');
  const native = body(two), raw = body(one);
  two.restore({chunks: milk, atoms: new Map()});
  native.focus();
  getSelection().selectAllChildren(native);
  a.click(raw);
  a.write('**a**');
  a.press('End', ctrl);
  one.attachFiles([new File(['a'], 'bad.txt')]);
  a.k.send({type: 'compositionstart'});
  check(!a.write('unconfirmed'), 'Unfinished composition is not committed text');
  a.press('Enter');
  check(!one.el.dataset.phase, 'IME Enter cannot send');
  a.k.send({type: 'compositionend'});
  a.press('Enter');
  check(one.el.dataset.phase === 'upload', 'Upload blocks Enter');
  a.press('Escape');
  uploads[0].fail();
  await frame();
  check(!one.el.dataset.phase && !raw.isContentEditable && !one.el.querySelector('.fv__note').hidden &&
    native === document.activeElement && getSelection().toString() === 'milk', 'Failure and Escape preserve both editors');
  a.press('Backspace');
  check(uploads[0].cancelled, 'Remove failed attachment');
  one.attachFiles([new File(['b'], 'ok.txt')]);
  uploads[1].finish();
  a.press('Backspace');
  a.press('KeyZ', ctrl);
  check(!uploads[1].cancelled && uploads.length === 2, 'Undo restores an attachment without restarting its upload');
  a.write('!');
  await frame();
  const draft = one.draft();
  one.restore(draft);
  check(!a.write('stale') && draft.atoms.size === 1 && draft.atoms.get('ok.txt') === uploads[1] &&
    document.activeElement === native, 'Draft preserves upload and invalidates address');
  a.click(raw);
  a.press('Enter');
  native.dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', bubbles: true, cancelable: true}));
  await frame();
  const x = calls.find(o => o.id === 0), y = calls.find(o => o.id === 1);
  check(calls.length === 2 && y.chunks[0].text === '**milk**' &&
    x.chunks.map(ch => ch.text ?? ch.upload).join('|') === '**a**|ok.txt|!', 'Recipients and ordered chunks');
  y.resolve({status: 'done'});
  await frame();
  check(!native.textContent && raw.textContent, 'Second resolved first');
  x.resolve({status: 'error'});
  await frame();
  check(!raw.isContentEditable && a.write('?'), 'Failed send unlocks only the source writer');
  a.press('Enter');
  await frame();
  const saved = one.draft();
  one.restore(saved);
  calls.at(-1).resolve({status: 'done'});
  await frame();
  check(raw.textContent.includes('?') && uploads.length === 2, 'Late success does not erase restored text or restart uploads');
  one.destroy();
  two.destroy();
  roots.forEach(root => root.remove());
}

async function messages() {
  const model = {}, sent = [];
  let rich = false;
  const roots = [host(210), host(210)];
  const feeds = roots.map(root => new Feed({host: root, selfId: 'agent', editorModel: () => model,
    editorRich: () => rich, onEditCommit: (id, chunks) => sent.push([id, chunks])}));
  const [x, y] = feeds;
  const list = ['n', 'm'].map(id => ({id, author: 'agent', editable: true, chunks: milk}));
  for (const f of feeds) f.setMessages(list);
  await frame();
  check(x.startEdit('n', a.key) && !y.startEdit('n', b.key) && !x.startEdit('m', b.key), 'Edit ownership within and across feeds');
  await frame();
  rich = true;
  check(y.startEdit('m', b.key), 'Distinct messages can be edited in parallel');
  await frame();
  const current = f => f.node.querySelector('.ctrl-composer');
  check(current(x)?.hasAttribute('data-source') && current(y)?.hasAttribute('data-source') &&
    document.activeElement === document.body, 'EditorRow honors initial mode and current writers');
  a.press('KeyA', ctrl);
  check(a.write('**alpha**') && b.write('β'), 'Both row addresses are live');
  b.press('Escape');
  a.press('Enter', ctrl);
  await frame();
  check(!x.editing && !y.editing && sent.length === 1 && sent[0][0] === 'n' && sent[0][1][0].text === '**alpha**', 'Ctrl+Enter and Escape reach only their own rows');
  x.startEdit('m', b.key);
  await frame();
  check(!current(x)?.hasAttribute('data-source') && b.write('ok'), 'Changed setting effective at next opening');
  x.onLODChanged(1);
  check(!b.write('low'), 'Lower LOD cannot receive text');
  x.onLODChanged(2);
  await frame();
  check(!b.write('stale') && x.drafts.get('m')?.some(ch => ch.text?.includes('ok')), 'LOD cancels writing and keeps the draft');
  for (const f of feeds) f.destroy();
  roots.forEach(root => root.remove());
}

async function colors() {
  const values = [];
  const opts = {value: '#FF0000', colors: [{hex: '#FF0000'}, {hex: '#00FF00'}],
    standard: false, onChange: v => values.push(v)};
  const x = lease(ColorPicker, opts), y = lease(ColorPicker, opts);
  x.focus(a.key);
  y.focus(b.key);
  a.press('Enter');
  b.press('ArrowDown');
  check(x.isOpen && y.isOpen && document.activeElement === document.body, 'Two independent color panels');
  b.press('ArrowRight');
  b.press('Enter');
  check(x.isOpen && !y.isOpen && values.join() === '#00FF00' && y.hasFocus(b.key), 'Keyboard navigation and focus return by owner');
  a.press('Escape');
  check(!x.isOpen && x.hasFocus(a.key), 'Escape closes own panel');
  x.dispose();
  y.dispose();
  const z = lease(ColorPicker, {...opts, tab: 'field'});
  z.focus(c.key);
  c.press('Enter');
  await frame();
  const hex = document.querySelector('.ctrl-cfield__hex');
  c.click(hex);
  c.press('KeyA', ctrl);
  c.write('#123456');
  c.press('Enter');
  await frame();
  check(!z.isOpen && values.at(-1) === '#123456', 'Hex editor confirms exactly its own value');
  z.dispose();
}

async function boundaries() {
  const x = lease(Composer), y = lease(Composer);
  x.focus(a.key);
  y.focus(b.key);
  y.body.style.maxHeight = '50px';
  b.write('line\n'.repeat(60) + 'END');
  await frame();
  check(y.body.scrollTop > 0, 'Long input reveals its own caret');
  b.press('Home', ctrl);
  check(y.body.scrollTop < 18, 'Beginning of source revealed');
  const dialog = document.createElement('dialog');
  document.body.append(dialog);
  const local = TextField.lease();
  local.mount(dialog, {value: ''});
  dialog.showModal();
  check(!b.write('leak') && !y.hasFocus(b.key), 'Modal invalidates the background address');
  local.input.blur();
  b.press('Tab');
  check(b.write('inside') && local.input.value === 'inside', 'Tab traverses only the current modal');
  dialog.close();
  TextField.release(local);
  dialog.remove();
  x.dispose();
  y.dispose();
  const first = lease(Composer), second = lease(Composer);
  first.focus(a.key);
  second.focus(b.key);
  a.p.close();
  check(!a.write('stale') && b.write('still here') && !second.rich, 'Disconnect releases only the departing writer');
  first.focus(c.key);
  check(first.rich && second.body.textContent === 'still here', 'New explicit entry after disconnect');
  first.dispose();
  second.dispose();
}

async function adjacent() {
  const secondWriter = devices[4];
  const base = '/static/vendor/engine/';
  for (const path of (await (await fetch(base + 'SCRIPTS.txt')).text()).trim().split('\n')) {
    const script = document.createElement('script');
    script.src = base + path.trim();
    await new Promise((ok, no) => { script.onload = ok; script.onerror = no; document.head.append(script); });
  }
  const root = host();
  root.style.cssText = 'position:fixed;left:0;top:0;width:750px;height:500px';
  const engine = Intergentum.graph.createEngine({inputPort: router.port, autoRun: false, startScenario: false,
    hostLifecycle: true, config: {debugHud: false, cameraStartOnGui:false, assetsBase: base + 'assets/'}});
  engine.attach(root);
  const world = createWorld(), watchers = new Set(), A = {};
  const mirror = {A, byId: world.byId, watch(fn) { watchers.add(fn); return () => watchers.delete(fn); },
    listen() { return () => {}; }, freed() {}};
  const binding = createGraphBinding(engine, mirror), calls = [];
  const feeds = {
    who: id => ({nature: 'agent', name: id}),
    canStop: () => false, phaseOf: () => null, failureOf: () => null, watchActivity: () => () => {},
    acquire() { return {ready: true, attach(sink) { sink.reset([]); return () => {}; }}; },
    release() {},
  };
  const content = installNodeContent(engine, mirror, {feeds, commands: {
    send(intent, args) { calls.push(args); return Promise.resolve({status: 'done'}); },
  }});
  async function frames(count) {
    for (let i = 0; i < count; ++i) {
      binding.flush();
      engine.step(1 / 60);
      Ticker.request();
      await new Promise(requestAnimationFrame);
    }
  }
  try {
    const records = [B.header({kind:'I', number:1, base:null, timeUs:1}),
      B.activity({id:'room', kind:'room', rootId:'left', createdUs:1}),
      B.activity({id:'left', kind:'agent', room:'room', emitter:'room', createdUs:1}),
      B.activity({id:'right', kind:'agent', room:'room', emitter:'left', createdUs:1})];
    check((await applyFrameBytes(world, encodeBlock(records))).ok, 'Two node frame');
    const changes = takeChanges(world);
    Object.assign(A, world.A, {present: world.A.used, meta: world.A.meta.map(() => [])});
    for (const fn of watchers) fn({world:true, resets:true, created:changes.acts, attr:[], died:[], gone:[]});
    for (let i = 0; i < 180; i++) { binding.flush(); engine.step(1 / 60); }
    for (const [id, x] of [['left', -172], ['right', 172]]) {
      engine.universe.instant_set_node_place(binding.nodeOfActivity(id), x, 0, 318, 270);
    }
    engine.flyToPoint(0, 0, 0, 1);
    await frames(15);
    const fields = ['left', 'right'].map(id => content.contentOf(id)?.view.el.querySelector('.ctrl-composer__body'));
    check(fields.every(Boolean), 'Graph mounted both node editors');
    const move = (d, x) => d.p.send({type:'pointermove', clientX:x, clientY:250, buttons:0});
    move(a, 200);
    move(secondWriter, 544);
    await frames(20);
    const [first, second] = fields.slice().reverse();
    first.focus();
    document.execCommand('bold');
    document.execCommand('insertText', false, 'milk');
    getSelection().selectAllChildren(first);
    secondWriter.click(second);
    check(secondWriter.write('**source**') && second.textContent === '**source**' && first.querySelector('b,strong'),
      'Two real nodes accept WYSIWYG and source Markdown in reverse order');
    const camera = engine.getCamera();
    const pan = (type, x, buttons) => c.p.send({type, button:1, buttons, clientX:x, clientY:45});
    secondWriter.k.send({type:'keydown', code:'ControlLeft'});
    pan('pointerdown', 311, 4);
    pan('pointermove', 336, 4);
    await frames(2);
    pan('pointerup', 336, 0);
    secondWriter.press('KeyA');
    secondWriter.k.close();
    check(engine.getCamera().cx !== camera.cx && document.activeElement === first && getSelection().toString() === 'milk',
      'Independent pan preserves native selection');
    const replacement = source.keyboard('replacement');
    replacement.bind(secondWriter.p);
    check(replacement.send({type:'text', text:'edited'}) && second.textContent === 'edited',
      'Disconnect while Ctrl is down keeps the pointer selection');
    // Переносим фокус второго указателя мимо черновика и меняем привязку клавиатуры.
    secondWriter.click(first);
    replacement.bind(a.p);
    a.click(second);
    a.press('End', ctrl);
    replacement.send({type:'text', text:'!'});
    replacement.send({type:'keydown', code:'Enter'});
    replacement.send({type:'keyup', code:'Enter'});
    first.dispatchEvent(new KeyboardEvent('keydown', {key:'Enter', bubbles:true, cancelable:true}));
    await frames(4);
    check(calls.length === 2 && calls.some(v => v.activity === 'left' && v.chunks[0].text === 'edited!') &&
      calls.some(v => v.activity === 'right' && v.chunks[0].text === '**milk**'), 'Graph sends both messages to the intended nodes');
    replacement.close();
  } finally {
    content.destroy();
    binding.destroy();
    engine.detach();
    root.remove();
  }
}


globalThis.contentTestDone = (async () => {
  try {
    await editors();
    fifteen();
    await otherFields();
    await boxes();
    await messages();
    await colors();
    await adjacent();
    await boundaries();
    return {ok: true, results};
  } catch (e) {
    return {ok: false, reason: e.stack, results};
  } finally {
    source.close();
    setInputPort(document, null);
    router.dispose();
  }
})();
