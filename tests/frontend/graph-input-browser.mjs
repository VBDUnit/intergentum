// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
import {mount} from './input-example.mjs';
import {Clock} from '/static/src/core/clock.js';
import {bindAction} from '/static/vendor/controls/l1/input.js';

const base = '/static/vendor/engine/';
const options = {wake: Clock.wake, autoRun: false, startScenario: false, hostLifecycle: true,
  config: {debugHud: false, debugMode: false, enableAnimations: false, directorAutoPins: false,
    cameraStartOnGui: false, nodeHeaderPx: 32, assetsBase: base + 'assets/'}};
const host = document.querySelector('#left'), right = document.querySelector('#right');
const button = document.getElementById('action');
const nextFrame = () => new Promise(resolve => requestAnimationFrame(resolve));
const tick = e => e.step(1 / 60);
const check = (v, label) => { if (!v) throw Error(label); };
let app, clicks, resized, actions, extra;

function populate(e, scale = 1) {
  const d = e.demiurge, u = e.universe;
  const room = d.spawnRoom({activityId: 'room', instant: true});
  const i = d.spawn({preset: 'agent', roomId: room, instant: true, activityId: 'agent'});
  tick(e);
  u.set_resize_attrs(i, true, 10, 10, 1500, 1000);
  u.instant_set_node_place(i, 0, 0, 180, 140);
  e.flyToPoint(0, 0, 0, scale);
  tick(e);
  const el = e.dom.cards.get(i);
  check(el?.isConnected, 'Agent card missing');
  const box = el.getBoundingClientRect();
  const point = (x, y) => ({x: Math.round(x), y: Math.round(y)});
  return {i, el, room, center: point(box.left + box.width / 2, box.top + box.height / 2),
    left: point(box.left + 2, box.top + box.height / 2), right: point(box.right - 2, box.top + box.height / 2)};
}

function open(hosts) {
  return mount(hosts, button, () => { actions++; }, options);
}

function at(pointer, type, pos, dx = 0, dy = 0) {
  return pointer.send({type: 'pointer' + type, clientX: pos.x + dx, clientY: pos.y + dy,
    buttons: type === 'up' ? 0 : 1, button: type === 'move' ? -1 : 0});
}

// Имитируем только переходы ЛКМ из таблицы Button Events публичного Web SDK.
// Никакого подключения. Координаты уже в окне. Удержания ведут штатный
// маршрутизатор и контрол, а не имитатор. Номера устройств вымышлены.
function simulatedHolds() {
  const down = 0x01, up = 0x02;
  const fired = [];
  const fixture = mount([], button, () => fired.push('left'));
  const second = bindAction(right, () => fired.push('right'), () => true);
  const {router} = fixture;
  const point = node => {
    const r = node.getBoundingClientRect();
    return {x: r.left + 10, y: r.top + 10};
  };
  const a = point(button), b = point(right);
  const pressed = node => node.hasAttribute('data-pointer-press');
  try {
    for (const count of [1, 2, 15]) {
      const source = router.connect();
      const ids = Array.from({length: count}, (_, i) => 101 * (i + 1));
      const devices = new Map(ids.map((id, i) => [id, source.pointer(i + 1)]));
      function transition(id, code, pos = a) {
        const pointer = devices.get(id);
        if (!pointer || (code !== down && code !== up)) return false;
        return at(pointer, code === down ? 'down' : 'up', pos);
      }
      fired.length = 0;
      for (const id of ids) check(transition(id, down), 'Missed independent down');
      check(router.captures === count && pressed(button), 'Merged holds');
      check(!transition(ids[0], down) && !transition(-1, up), 'Duplicate down or foreign up');
      for (let i = count - 1; i >= 0; --i) {
        check(transition(ids[i], up) && !transition(ids[i], up), 'Missing or repeated release');
        check(router.captures === i && pressed(button) === (i > 0), 'Released a different hold');
        check(fired.length === count - i, 'Expected one action per release');
      }
      if (count > 1) {
        fired.length = 0;
        const [first, other] = ids;
        check(transition(first, down) && transition(other, down, b), 'Two targets missed');
        check(transition(other, up, b) && !pressed(right) && pressed(button) && router.captures === 1,
          'Release on another target cleared the first');
        check(transition(first, up) && fired.join() === 'right,left', 'Wrong target or duplicate action');
      }
      fired.length = 0;
      for (const id of ids) check(transition(id, down), 'New press after release');
      devices.get(ids[0]).close();
      check(router.captures === count - 1 && pressed(button) === (count > 1), 'Unplug cancelled another device');
      source.close();
      check(!router.captures && !pressed(button) && !transition(ids.at(-1), up) && !fired.length,
        'Disconnect or stale release activated a control');
    }
  } finally {
    second.close();
    fixture.close();
  }
}

function start(idle) {
  app?.close();
  actions = 0; clicks = []; resized = [];
  app = open([host]);
  extra = idle ? app.addPair(1) : null;
  const e = app.engines[0], a = populate(e);
  e.onNodeClick = (_, info) => clicks.push(info.activityId);
  e.onNodeResized = (_, info) => resized.push([info.activityId, info.w, info.h]);
  const b = button.getBoundingClientRect();
  return {center: a.center, edge: a.right, button: {x: b.x + 10, y: b.y + 10}};
}

// Подключение во время нативного жеста. Номер устройства источника может совпасть с pointerId браузера.
function join(press) {
  extra = app.addPair(1);
  if (press) {
    const r = button.getBoundingClientRect();
    check(at(extra.pointer, 'down', {x: r.left + 10, y: r.top + 10}), 'Second surface rejected press');
  }
  return app.router.captures;
}

function disconnect() {
  extra.close();
  check(!extra.keyboard.send({type: 'keydown', code: 'Enter'}), 'Stale keyboard');
  check(!at(extra.pointer, 'up', {x: 25, y: 320}), 'Stale release');
  check(!button.hasAttribute('data-pointer-press'), 'Stale button state');
  extra = null;
  return app.router.captures;
}

// Chrome может доставить совместимый click после ответа на touchEnd.
// Ждём именно активацию отдельной кнопки, внутри графа тоже есть кнопки.
function waitButton() {
  if (actions) return true;
  return new Promise(resolve => {
    function clicked() { clearTimeout(timer); resolve(true); }
    const timer = setTimeout(() => {
      button.removeEventListener('click', clicked);
      resolve(false);
    }, 3000);
    button.addEventListener('click', clicked, {once: true});
  });
}

// Отдельный тап начинается после отрисовки завершённого жеста. Ответ
// touchEnd сам по себе не означает, что браузер уже перешёл к новому кадру.
async function afterTouchResize() {
  await nextFrame();
  await nextFrame();
  check(!app.router.captures && !app.engines[0].director.grabs.size, 'Touch resize still held');
}

// Одни и те же координаты у разных устройств допустимы. Обе копии одного действия
// нельзя отдавать сюда в надежде на склейку в контроле.
function samePoint(count, keyboards) {
  const source = app.router.connect(), pointers = [], keys = [];
  const rect = button.getBoundingClientRect(), pos = {x: rect.left + 10, y: rect.top + 10};
  const before = actions;
  try {
    for (let i = 0; i < count; i++) {
      const pointer = source.pointer(1 + 101 * i);
      pointers.push(pointer);
      if (i < keyboards) {
        const key = source.keyboard(1 + 103 * i);
        key.bind(pointer);
        keys.push(key);
      }
      check(at(pointer, 'down', pos), 'Missing coincident press');
    }
    check(app.router.captures === count, 'Coincident pointers merged');
    for (const pointer of pointers.reverse()) at(pointer, 'up', pos);
    for (const key of keys) key.send({type: 'keydown', code: 'Enter'});
    for (const key of keys.reverse()) key.send({type: 'keyup', code: 'Enter'});
    check(!app.router.captures, 'Stale coincident press');
    return actions - before;
  } finally { source.close(); }
}

function trace() {
  const e = app.engines[0];
  tick(e);
  const box = e.dom.cards.get(e.bodyOfActivity('agent')).getBoundingClientRect();
  return {clicks, resized, actions, focus: document.activeElement === button,
    width: box.width, held: app.router.captures, pressed: e.input.pointers.size, grabs: e.director.grabs.size};
}

async function parallel() {
  const example = open([host, right]);
  const {router, engines: [a, b]} = example;
  try {
    const card = populate(a, .8), other = populate(b, 1.2);
    const kb = example.addPair(1), source = router.connect();
    const l = source.pointer(1), r = source.pointer(2), pan = source.pointer(3);
    const pen = source.pointer(1, {device: 'tablet', pointerType: 'pen', hover: true});
    const background = {x: 25, y: 30};
    for (const [pointer, pos] of [[l, card.left], [r, card.right], [pan, background], [pen, other.left]]) {
      check(at(pointer, 'down', pos), 'Missing initial grip');
    }
    const p = {x: 35, y: 320};
    actions = 0;
    at(kb.pointer, 'down', p); at(kb.pointer, 'up', p);
    kb.keyboard.send({type: 'keydown', code: 'Enter'});
    kb.keyboard.send({type: 'keyup', code: 'Enter'});
    check(actions === 2 && router.captures === 4, 'External control or capture count');
    // Для пера первый сдвиг должен наступить после интервала допуска.
    const t = performance.now();
    while (performance.now() - t < b.cfg.gestureMoveMinDt * 1000) await nextFrame();
    at(l, 'move', card.left, -19);
    at(pan, 'move', background, 23, 8);
    at(pen, 'move', other.left, -15);
    at(r, 'move', card.right, 25);
    tick(a); tick(b);
    const bounds = card.el.getBoundingClientRect(), second = other.el.getBoundingClientRect();
    const near = (x, y) => Math.abs(x - y) < .7;
    check(near(bounds.left, card.left.x - 21) && near(bounds.right, card.right.x + 27),
      'Pan displaced a held edge ' + JSON.stringify(bounds));
    check(near(second.left, other.left.x - 17) && near(second.right, other.right.x + 2), 'Second canvas moved ' + JSON.stringify({second, origin: other.left, stats: b.director.stats}));
    check(a.camera.scale === .8 && b.camera.scale === 1.2, 'Unexpected pinch');
    router.port.cancelWithin(host);
    check(router.captures === 1 && b.director.grabs.size === 1, 'Hiding A affected B');
    at(pen, 'up', other.left, -16);
    tick(b);
    check(!router.captures, 'Stale second grip');
    source.close(); kb.close();
  } finally { example.close(); }
}

function rooms() {
  const example = open([host]), [e] = example.engines;
  const {demiurge: d, dom, universe: u} = e;
  try {
    const root = d.spawnRoom({instant: true});
    const child = d.spawnRoom({instant: true, parentRoom: root, tone: '#a43b68'});
    const leaf = d.spawn({preset: 'agent', roomId: child, instant: true});
    tick(e);
    const r = e.screenRectOf(leaf), c = e.camera.screenToWorld(r.x + r.w / 2, r.y + r.h / 2, {});
    for (const x of [c.x, c.x + 9000, c.x]) {
      e.flyToPoint(x, c.y, 0, 1); tick(e);
      const visible = x === c.x;
      for (const i of [root, child]) {
        check(dom.isDrawn(u, i) === visible && dom.roomRects.has(i) === visible, 'Room visibility ' + i);
        const box = [];
        check(dom.bodyWorldRect(u, i, box) && box.every(Number.isFinite), 'Lost offscreen geometry');
      }
      check(e.isVisible(leaf) === visible, 'Lost nested agent');
    }
    // У старой и новой комнат могут совпасть индекс, угол сетки и масштаб.
    // В промежутке между освобождением и повторным занятием слота кадра нет.
    const color = () => dom.roomOverlays.get(child).style.backgroundColor;
    const first = color();
    d.meta[child].tone = '#215522';
    dom.writeFrame(e.camera, u, e.telemetry, d);
    check(color() !== first, 'Room overlay ignored the current tone');
    const previous = color();
    const frame = dom.roomEls.get(child), overlay = dom.roomOverlays.get(child);
    u.free(leaf);
    u.free(child);
    const next = d.spawnRoom({instant: true, parentRoom: root, tone: '#327ac6'});
    const agent = d.spawn({preset: 'agent', roomId: next, instant: true});
    check(next === child, 'Expected room slot reuse');
    check(!dom.bodyWorldRect(u, next, []), 'Stale geometry before the first frame of a new generation');
    tick(e);
    check(!frame.isConnected && !overlay.isConnected, 'Old room elements still mounted');
    check(dom.isDrawn(u, next) && color() !== previous,
      'Room overlay inherited the previous generation');
    u.free(agent);
    dom.writeFrame(e.camera, u, e.telemetry, d);
    check(!dom.isDrawn(u, root) && !dom.isDrawn(u, next), 'Empty ancestor still drawn');
    check(!dom.bodyWorldRect(u, root, []) && !dom.bodyWorldRect(u, next, []), 'Stale geometry of empty rooms');
    u.free(next);
    dom.writeFrame(e.camera, u, e.telemetry, d);
    check(!dom.roomRects.has(next) && !dom.roomFrames.has(next) &&
      !dom.roomEls.has(next) && !dom.roomOverlays.has(next), 'Retired room retained by renderer');
  } finally { example.close(); }
}

// Настоящие пулы карточек и бусин. В бюджет вмещается ровно один вид.
// Повторная проверка в том же кадре не должна вытеснять уже показанное.
function viewBudget() {
  const example = open([host]), [e] = example.engines;
  const {demiurge: d, dom, universe: u, camera} = e;
  const show = () => dom.writeFrame(camera, u, e.telemetry, d);
  try {
    const roomId = d.spawnRoom({instant: true});
    const card = d.spawn({preset: 'agent', roomId, instant: true});
    tick(e);
    const bead = d.spawn({preset: 'agent', roomId, parentId: card});
    for (let i = 0; i < 15; i++) tick(e);
    const center = i => Intergentum.graph.math.getWorldPos(u, i, [0, 0]);
    const [x, y] = center(bead);
    e.flyToPoint(x, y, 0, 1);
    e.cfg.focusRadiusPx = 1;
    show();
    check(dom.cards.has(card) && dom.beads.has(bead), 'Both views available before limit ' +
      JSON.stringify({x, y, card: e.screenRectOf(card), bead: e.screenRectOf(bead), morph: u.get_fact_morph(bead),
        cards: [...dom.cards.keys()], beads: [...dom.beads.keys()]}));
    const first = dom.beads.get(bead);
    const [cx, cy] = center(card);
    check(Math.hypot(x - cx, y - cy) > 2, 'Card must be peripheral');
    e.cfg.domBudget = 1;
    show();
    check(dom.beads.get(bead) === first && first.isConnected && !dom.cards.has(card) &&
      dom._liveDom === 1 && dom._hiddenByRoom.get(roomId) === 1, 'Central bead lost to second pass');
    e.flyToPoint(cx, cy, 0, 1);
    show();
    check(dom.cards.has(card) && !dom.beads.has(bead) && dom._hiddenByRoom.get(roomId) === 1,
      'Central card must win one place');
    e.cfg.focusRadiusPx = 10000;
    show();
    check(dom._hiddenByRoom.get(roomId) === 1, 'Count a hidden body only once');
    e.cfg.domBudget = 2;
    show();
    check(dom.cards.has(card) && dom.beads.has(bead) && !dom._hiddenByRoom.size, 'Both views return');
    let retired = 0;
    const release = dom._releaseView;
    dom._releaseView = function (i, frame) { retired++; release.call(this, i, frame); };
    e.flyToPoint(cx + 100000, cy, 0, 1);
    show();
    check(retired === 2 && !dom.cards.size && !dom.beads.size, 'Both views retired once');
    show();
    check(retired === 2, 'No pool work for invisible rooms');
    e.flyToPoint(cx, cy, 0, 1);
    show();
    check(dom.cards.size === 1 && dom.beads.size === 1 && !u.stats.poolAudit.corpses,
      'Both pools survive a camera round trip');
  } finally { example.close(); }
}

async function cycles() {
  const example = open([]), {router} = example;
  let subscriptions;
  try {
    for (let i = 0; i < 100; i++) {
      const e = Intergentum.graph.createEngine({...options, inputPort: router.port});
      e.attach(host);
      const input = e.input, total = input._subs.length + e._subs.length;
      subscriptions ??= total;
      check(total > 0 && subscriptions === total, 'Subscription count ' + total);
      const card = populate(e), device = example.addPair(i % 5);
      check(at(device.pointer, 'down', card.right), 'Capture missing at ' + i);
      check(e.addNodeEffect(card.i, 'flash') > 0, 'No flash');
      at(device.pointer, 'move', card.right, 12);
      tick(e);
      check(router.captures === 1 && e.nodeFx.byH.size > 0, 'Setup incomplete at ' + i);
      // Чередуем причину, которая первой снимает захват.
      if (i % 3 === 0) device.close();
      if (i % 3 === 1) router.port.cancelWithin(host);
      e.clearWorld();
      device.close();
      check(!at(device.pointer, 'up', card.right), 'Stale up');
      check(!router.captures && !input.pointers.size && !input.states.size && !e.director.grabs.size &&
        !e.director.bodies.size && !e.director.rooms.size && !e.nodeFx.byH.size && !e.nodeFx.live.length &&
        !e.idleState(performance.now()).animBusy && !document.querySelector('.input-cursor'), 'Residual state at ' + i);
      e.detach();
      check(!e._raf && !e._subs.length && !input._subs.length && !e.input, 'Subscriptions after detach ' + i);
    }
    await nextFrame();
    await nextFrame();
    const frames = Clock.stats.frames;
    await nextFrame();
    await nextFrame();
    check(frames > 0 && Clock.stats.frames === frames && Clock.stats.mode === 'sleep', 'Ongoing idle frames');
    check(!router.captures && !document.querySelector('.input-cursor'), 'Stale deferred work');
  } finally { example.close(); }
}

async function setup() {
  const scripts = await (await fetch(base + 'SCRIPTS.txt')).text();
  for (const path of scripts.trim().split(/\s+/)) {
    const script = document.createElement('script');
    script.src = base + path;
    await new Promise((ok, no) => { script.onload = ok; script.onerror = () => no(Error(script.src)); document.head.append(script); });
  }
  simulatedHolds();
  await parallel();
  rooms();
  viewBudget();
  await cycles();
  window.graphStand = {start, trace, join, disconnect, afterTouchResize, waitButton, samePoint, close: () => app.close()};
  return {ok: true, results: ['simulated mouse button transitions through router and controls, 1, 2 and 15 devices, same point and separate targets, unplug',
    'Two engines with independent cameras, grips and button', 'Nested room visibility, tone and slot reuse',
    'Center and periphery share the view budget', '100 view, source and world lifecycles']};
}
window.contentTestDone = setup().catch(e => ({ok: false, error: e.stack}));
