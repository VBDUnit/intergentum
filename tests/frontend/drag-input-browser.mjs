// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
import {createInputRouter} from '/static/src/core/input-router.js';
import {setInputPort} from '/static/vendor/controls/l1/input.js';
import {Composer} from '/static/vendor/controls/l4/composer.js';
import {definePaletteKind} from '/static/src/palettes/palette-kind.js';
import {installDropTarget} from '/static/src/views/graph/drop-target.js';
import {DragLayer} from '/static/src/core/drag-layer.js';
import {Lang} from '/static/src/core/lang/index.js';
import {defineLanguages} from '/static/src/lang/index.js';

defineLanguages();
Lang.choose('en');
const frame = () => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
const router = createInputRouter(window);
setInputPort(document, router.port);
const calls = [], questions = [], attached = [];
const points = {}, base = '/static/vendor/engine/';
const palette = {}, items = [{id: 'a', title: 'Alpha'}, {id: 'b', title: 'Beta'}];
const ids = ['left', 'right'], bodies = [], refs = [];
const mirror = {world: 1, resets: 0, A: {sgen: [1, 1]}, alive: () => true, byId: new Map(ids.map((id, i) => [id, i]))};
let view, engine, source, field, target, manual, entered, wheelEvents = 0;
let visible = refs;
const replies = [];
function settle() { for (const resolve of replies.splice(0)) resolve({status: 'done'}); }
const palettes = {
  byKey: () => palette, title: () => 'Tools', hint: () => '', color: () => null,
  items: () => items, askItems: async () => items, watch: () => () => {},
  targets(key, item, candidates) {
    if (!manual) return Promise.resolve(new Set(ids));
    return new Promise(resolve => questions.push({item, candidates, allow: (...acts) => resolve(new Set(acts))}));
  },
  drop(key, item, act) {
    calls.push([item, act]);
    return manual ? new Promise(resolve => replies.push(resolve)) : Promise.resolve({status: 'done'});
  },
};
function center(el) {
  const r = el.getBoundingClientRect();
  return {x: Math.round(r.left + r.width / 2), y: Math.round(r.top + r.height / 2)};
}
function pair(id, options) {
  const p = source.pointer(id, options), k = source.keyboard(id);
  k.bind(p);
  function at(type, pos, buttons, extra) {
    return p.send({type, clientX: pos.x, clientY: pos.y, button: 0, buttons, ...extra});
  }
  return {p, k, down: pos => at('pointerdown', pos, 1), up: pos => at('pointerup', pos, 0),
    move: (pos, buttons = 1) => at('pointermove', pos, buttons),
    wheel: pos => at('wheel', pos, 0, {deltaX: 0, deltaY: -10}),
    hit(pos) { this.down(pos); this.up(pos); },
    key(code, type = 'keydown') { return k.send({type, code}); },
    escape() { this.key('Escape'); this.key('Escape', 'keyup'); },
  };
}

async function setup() {
  for (const path of (await (await fetch(base + 'SCRIPTS.txt')).text()).trim().split('\n')) {
    const script = document.createElement('script');
    script.src = base + path.trim();
    await new Promise((ok, no) => { script.onload = ok; script.onerror = no; document.head.append(script); });
  }
  field = Composer.lease();
  field.mount(document.querySelector('#field'), {rich: true, dnd: true, onFiles: fs => attached.push(['field', fs.length])});
  definePaletteKind({defineKind(kind, def) { view = def.create('tools'); }}, palettes);
  document.body.append(view.el);
  view.onShow();
  const host = document.querySelector('#graph');
  engine = Intergentum.graph.createEngine({inputPort: router.port, autoRun: false, startScenario: false,
    hostLifecycle: true, config: {debugHud: false, overlayLiveActivityLinks: true, cameraStartOnGui: false, assetsBase: base + 'assets/'}});
  engine.attach(host);
  engine.onGraphInput = e => { if (e.type === 'wheel') wheelEvents++; };
  const room = engine.demiurge.spawnRoom({activityId: 'room', instant: true});
  for (const id of ids) {
    engine.demiurge.spawn({activityId: id, preset: 'agent', roomId: room, parentId: -1, instant: true});
    bodies.push(engine.bodyOfActivity(id));
  }
  for (let n = 0; n < 180; n++) engine.step(1 / 60);
  for (const [j, i] of bodies.entries()) engine.universe.instant_set_node_place(i, j ? 125 : -125, 0, 210, 170);
  engine.flyToPoint(0, 0, 0, 1);
  for (let n = 0; n < 12; n++) engine.step(1 / 60);
  for (const [j, i] of bodies.entries()) {
    const r = engine.screenRectOf(i);
    const pos = points[ids[j]] = {x: Math.round(r.x + r.w / 2), y: Math.round(r.y + r.h / 2)};
    refs.push(engine.nodeIdOf(i));
    if (engine.nodeAt(pos.x, pos.y) !== refs[j]) throw Error('Graph layout ' + JSON.stringify({r, pos}));
  }
  target = installDropTarget({host, engine, mirror, palettes, wake() {},
    binding: {activityOfNode: i => ids[bodies.indexOf(i)], birthOfBody: i => i},
    content: {elOf: () => null, contentOf: () => null},
    files: {accepts: () => true, deliver(act, fs) { attached.push([act, fs.length]); return true; }},
    inView: {ids: () => visible, watch(fn) { entered = fn; return () => { entered = null; }; }},
  });
  for (let n = 0; n < 5; n++) await frame();
  for (const {id} of items) {
    const row = view.el.querySelector('[data-msgid="tools#' + id + '"]');
    points[id] = center(row);
    if (!row.contains(document.elementFromPoint(points[id].x, points[id].y))) throw Error('Palette layout ' + JSON.stringify(points));
  }
  points.field = center(field.body);
  return {ok: true, results: ['Real palette and graph mounted']};
}

function trace() {
  return {calls: calls.slice(), text: field.getChunks().map(c => c.text).join(''), rich: field.rich,
    dragging: !!DragLayer.active, held: router.captures, goals: engine.dragT.targets.size,
    camera: engine.getCamera(), wheel: wheelEvents};
}
async function start(mode) {
  source?.close();
  engine.flyToPoint(0, 0, 0, 1);
  engine.step(1 / 60);
  source = null;
  field.body.blur();
  field.setChunks([]);
  calls.length = questions.length = wheelEvents = 0;
  if (mode) { source = router.connect(); globalThis.one = pair(1); }
  return points;
}

globalThis.stand = {start, trace, frame, parallel, async links() {
  const {setupLinks} = await import('./link-input-browser.mjs');
  globalThis.links = await setupLinks({engine, mirror, bodies, ids, refs, frame, pair, center, start, router});
}, finish() {
  globalThis.links?.finish();
  source?.close(); target.destroy(); view.destroy(); field.unmount(); Composer.release(field); engine.detach();
  setInputPort(document, null); router.dispose();
}};
globalThis.contentTestDone = setup().catch(e => ({ok: false, reason: e.stack}));

async function parallel() {
  const results = [];
  function check(ok, label) {
    if (!ok) throw Error(label + ' ' + JSON.stringify({state: trace(), queries: questions.map(q => q.candidates)}));
    results.push(label);
  }
  await start(1);
  const a = one, b = pair(2), c = pair(3);
  manual = true;
  const {left, right} = points;
  const drag = (dev, from, to) => { dev.down(from); dev.move(to); };
  const goals = () => engine.dragT.targets.size;
  const dim = i => engine.dragT.dimK(bodies[i], false);
  const denied = () => document.querySelectorAll('.drag-mark[data-state="deny"]').length;
  drag(a, points.a, left);
  drag(b, points.b, left);
  check(questions.length === 2 && questions.every(q => q.candidates.join() === 'left,right') &&
    view.el.querySelectorAll('[data-drag-source]').length === 2, 'Two independent picks and visible batches in the same feed');
  questions[1].allow('right');
  questions[0].allow('left');
  await frame();
  for (let i = 0; i < 10; i++) engine.dragT.tick(1 + i * 30);
  check(goals() === 2 && dim(0) === 1 && dim(1) === 1 && denied() === 1 &&
    document.querySelectorAll('.drag-mark[data-state="allow"]').length === 1, 'Reverse replies, union on graph and individual cursor verdicts');
  a.escape();
  check(goals() === 1 && dim(0) < 1 && dim(1) === 1 && denied() === 1, 'Escape removes just one contribution to the mask');
  a.up(left);
  b.move(right);
  b.up(right);
  check(questions.at(-1).candidates.join() === 'right' && goals() === 0, 'Release rechecks one target and closes the visual session');
  const first = questions.at(-1);
  drag(b, points.a, left);
  first.allow('right');
  await frame();
  check(calls.length === 1 && calls[0].join() === 'b,right' && goals() === 1, 'Accepted action survives the next pick without closing it');
  b.escape();
  b.up(left);
  drag(c, points.b, right);
  c.up(right);
  await frame();
  check(calls.length === 1 && questions.at(-1).candidates.length === 2 && !DragLayer.active, 'Duplicate suppressed until the command result');
  settle();
  await frame();
  calls.length = 0;

  drag(a, points.a, left);
  drag(b, points.b, right);
  a.up(left);
  b.up(right);
  questions.at(-1).allow('right');
  questions.at(-2).allow('left');
  await frame();
  check(JSON.stringify(calls) === '[["b","right"],["a","left"]]', 'Two confirmations in reverse order preserve both addresses');
  settle();
  calls.length = 0;
  await frame();

  async function stale(label, invalidate, restore = () => {}) {
    drag(a, points.a, left);
    a.up(left);
    const q = questions.at(-1);
    if (q.candidates.join() !== 'left') throw Error('Missing confirmation ' + label);
    invalidate();
    q.allow('left');
    await frame();
    check(!calls.length && !DragLayer.active, label);
    restore();
  }
  await stale('Target removed during confirmation', () => mirror.byId.delete('left'), () => mirror.byId.set('left', 0));
  await stale('New generation in the same mirror slot', () => mirror.A.sgen[0]++);
  const originalItem = items[0];
  await stale('Palette item replaced under its old id', () => { items[0] = {...originalItem}; },
    () => { items[0] = originalItem; });
  await stale('World replaced while awaiting permission', () => mirror.world++);
  await stale('Graph tab hidden before confirmation', () => target.cancel());
  await stale('Escape while awaiting confirmation', () => a.escape());
  drag(a, points.b, right);
  a.up(right);
  questions.at(-1).allow();
  await frame();
  check(!calls.length, 'Permission denied at release');
  a.hit(points.a);
  const old = questions.at(-1);
  b.hit(points.field);
  b.k.send({type: 'text', text: 'ok'});
  check(field.body.textContent === 'ok' && goals() === 1, 'Sticky pick leaves another keyboard and click alone');
  a.escape();
  a.hit(points.b);
  a.move(left, 0);
  old.allow('left');
  questions.at(-1).allow('right');
  await frame();
  check(goals() === 1 && denied() === 1, 'Old batch cannot change the new gesture');
  a.p.close();
  check(!DragLayer.active && !goals(), 'Disconnect closes a sticky pick');
  b.hit(points.b);
  b.move(right, 0);
  router.reset('view');
  check(!DragLayer.active && !goals(), 'View reset clears owned highlights and camera gestures');

  visible = refs.slice(0, 1);
  {
    const start = questions.length;
    b.hit(points.a);
    c.hit(points.a);
    visible = refs;
    entered(refs.slice(1), []);
    b.escape();
    await new Promise(resolve => setTimeout(resolve, 180));
    const batch = questions.slice(start);
    check(batch.length === 3 && batch.map(q => q.candidates.join()).join() === 'left,left,right',
      'Only visible candidates, cancellation clears just its own batch timer');
    c.escape();
    for (const q of batch) q.allow(...ids);
  }

  const d = pair(4);
  drag(d, points.a, left);
  d.up(left);
  d.p.close();
  questions.at(-1).allow('left');
  await frame();
  check(!calls.length && !DragLayer.active, 'Disconnect while confirmation is pending');

  const pen = pair(5, {pointerType: 'pen', hover: true}), finger = pair(6, {pointerType: 'touch'});
  finger.down(points.b);
  drag(pen, points.a, left);
  await new Promise(resolve => setTimeout(resolve, 450));
  check(goals() === 2, 'Long touch and pen have independent copies');
  pen.p.send({type: 'pointercancel'});
  finger.move(right);
  finger.up(right);
  questions.at(-1).allow('right');
  await frame();
  check(calls.length === 1 && calls[0].join() === 'b,right' && !goals(), 'Touch release survives the end of the contact, cancelled pen does not submit');
  settle();
  calls.length = 0;

  const pan = pair(7);
  drag(pan, points.a, left);
  drag(b, points.b, right);
  const x = engine.getCamera().cx;
  pan.move({...left, x: left.x + 30}, 5);
  b.move({...right, x: right.x + 12});
  check(engine.getCamera().cx === x - 30, 'Middle button pans only from its own cursor');
  pan.move(left, 1);
  pan.escape(); pan.up(left);
  b.escape(); b.up(right);

  const file = new File(['abc'], 'sample.txt', {type: 'text/plain'});
  const dataTransfer = new DataTransfer();
  dataTransfer.items.add(file);
  async function files(node, point) {
    for (const type of ['dragenter', 'dragover', 'drop']) {
      node.dispatchEvent(new DragEvent(type, {bubbles: true, cancelable: true, dataTransfer, clientX: point.x, clientY: point.y}));
    }
    await frame();
  }
  c.hit(points.a);
  await files(document.querySelector('#graph'), left);
  await files(field.body, points.field);
  check(JSON.stringify(attached) === '[["left",1],["field",1]]' && !calls.length && goals() === 1,
    'System files delivered once to graph or Composer, routed pointer unaffected');
  c.escape();
  return results;
}
