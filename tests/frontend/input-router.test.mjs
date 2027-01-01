// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createInputRouter } from '../../modules/gui/frontend/src/core/input-router.js';
import { Capture } from '../../modules/gui/frontend/vendor/controls/l1/capture.js';
import { scene, Surface } from './graph-input-fixture.mjs';
import { AGENT, body } from './graph-fixture.mjs';

function setup() {
  const win = new Surface(), doc = new Surface();
  win.document = doc;
  let time = 0;
  win.performance = { now: () => time += 20 };
  const router = createInputRouter(win);
  const graph = left => {
    const host = new Surface();
    host.ownerDocument = doc;
    host.getBoundingClientRect = () => ({ left, top: 19, width: 1200, height: 650 });
    return scene({ win, host, inputPort: router.port });
  };
  return { win, doc, router, graph };
}

function event(type, clientX = 211, clientY = 156, extra = {}) {
  return { type, button: 0, buttons: type === 'pointerup' ? 0 : 1, clientX, clientY, ...extra };
}

test('Отпускание не возвращает наведение, если действие скрыло или заменило контрол', () => {
  const {router, doc} = setup();
  const p = router.connect().pointer(1);
  const node = new Surface();
  doc.elementFromPoint = () => node;
  const log = [];
  const handlers = {
    pointerenter() { log.push('enter'); },
    reset() { log.push('reset'); },
    pointerup() { control.cancel('hide'); },
  };
  const control = router.port.register(node, handlers);
  p.send(event('pointerdown'));
  p.send(event('pointerup'));
  assert.deepEqual(log, ['enter', 'reset']);
  handlers.pointerup = () => control.close();
  p.send(event('pointerdown'));
  p.send(event('pointerup'));
  assert.deepEqual(log, ['enter', 'reset', 'enter', 'reset']);
  router.dispose();
});

test('Два источника с ID 1, раздельные графы, захват за краем и обрыв одного источника', () => {
  const { router, graph, doc } = setup();
  const a = graph(11), b = graph(1211);
  doc.elementFromPoint = x => x >= 1211 ? b.host : a.host;
  const left = router.connect(), right = router.connect();
  const m = left.pointer(1), n = right.pointer(1);
  assert.notEqual(m.key, n.key);
  assert.ok(m.send(event('pointerdown')));
  assert.ok(n.send(event('pointerdown', 1411)));
  assert.equal(router.captures, 2);
  assert.equal(a.host.captured.size + b.host.captured.size, 0);
  assert.ok(m.send(event('pointermove', 1271)));
  a.tick(); b.tick();
  assert.equal(a.u.instant_get_node_place(a.a).x, 1260);
  assert.equal(b.u.instant_get_node_place(b.a).x, 200);
  left.close(); left.close();
  assert.equal(router.captures, 1);
  assert.equal(a.input.pointers.size, 0);
  assert.ok(!m.send(event('pointerup')));
  assert.ok(n.send(event('pointerup', 1441)));
  b.tick();
  assert.equal(b.u.instant_get_node_place(b.a).x, 230);
  assert.equal(router.captures, 0);
  assert.deepEqual([...a.actions, ...b.actions], []);
  right.close();
  a.input.dispose(); b.input.dispose(); router.dispose();
});

test('Штатный маршрут синхронен, один up на два графа, потеря захвата не повторяет действие', () => {
  const { router, graph, win } = setup();
  const a = graph(11), b = graph(1211);
  assert.ok(a.send('down', 1, 200, 137, 10).defaultPrevented);
  assert.ok(a.host.captured.has(1));
  assert.equal(router.captures, 1);
  a.send('up', 1, 200, 137, 25);
  assert.deepEqual(a.actions, [['onNodeClick', a.a]]);
  a.send('down', 1, 200, 137, 40);
  for (let k = 0; k < 2; k++) a.send('lostpointercapture', 1, 200, 137, 50);
  a.send('up', 1, 200, 137, 55);
  assert.equal(router.captures, 0);
  assert.equal(a.actions.length, 1);
  assert.equal(b.actions.length, 0);
  a.send('down', 1, 930, 310, 100);
  a.send('move', 1, 950, 325, 110);
  assert.deepEqual([a.camera.x, a.camera.y], [-20, -15]);
  win.send('blur');
  assert.equal(a.host.captured.size + router.captures, 0);
  assert.equal(b.camera.x, 0);
});

test('Повторное занятие слота цели или соседа не даёт прав старому захвату', () => {
  for (const main of [true, false]) {
    const { router, graph } = setup();
    const { send, u, a, b, tick, actions } = graph(11);
    send('down', 1, 300, 200, 100);
    const i = main ? a : b;
    u.free(i);
    assert.equal(u.alloc(), i);
    u.instant_set_node_place(i, 100, 100, 150, 100);
    send('move', 1, 320, 200, 140);
    send('up', 1, 320, 200, 160);
    tick(); tick();
    assert.equal(u.instant_get_node_place(i).x, 100);
    assert.deepEqual(actions, main ? [] : [['resize', a]]);
    assert.equal(router.captures, 0);
  }
});

test('Сброс, скрытие и смена вида. Перед новым нажатием требуется нейтральное состояние', () => {
  for (const reason of ['world', 'history', 'blur', 'hidden', 'hide', 'buttons0']) {
    const { router, graph, doc, win } = setup();
    const a = graph(11);
    doc.elementFromPoint = () => a.host;
    const mouse = router.connect().pointer(0);
    mouse.send(event('pointerdown'));
    const number = mouse.press;
    if (reason === 'hidden') {
      doc.hidden = true; doc.send('visibilitychange'); doc.hidden = false;
    } else if (reason === 'blur') win.send('blur');
    else if (reason === 'hide') a.input.cancel(reason);
    else if (reason === 'buttons0') mouse.send(event('pointermove', 211, 156, { buttons: 0 }));
    else { router.reset(reason); router.reset(reason); }
    assert.equal(router.captures + a.input.pointers.size, 0, reason);
    assert.ok(!mouse.send(event('pointerdown')));
    assert.ok(!mouse.send(event('pointerup')));
    assert.deepEqual(a.actions, []);
    assert.ok(mouse.send(event('pointerdown')));
    assert.ok(!mouse.send(event('pointerup', 211, 156, { press: number })));
    assert.ok(mouse.send(event('pointerup')));
    assert.deepEqual(a.actions, [['onNodeClick', a.a]]);
    router.dispose();
  }
});

test('Свойства пера, последовательность, видимая цель, отдельный канал штатного колеса', () => {
  const { router, doc } = setup();
  const node = new Surface(), other = new Surface(), seen = [], wheels = [];
  doc.elementFromPoint = x => x < 300 ? node : other;
  const surface = router.port.register(node, {
    pointerdown: e => seen.push(e), pointermove: e => seen.push(e),
    pointercancel: (e, why) => seen.push(why), wheel: (e, key) => wheels.push(key),
  });
  const source = router.connect(), pen = source.pointer(0, { pointerType: 'pen', hover: true });
  assert.ok(!pen.send(event('pointerdown', 301)));
  assert.ok(pen.send(event('pointerdown', 211, 120, { sequence: 10, pressure: 0, tiltX: -22, twist: 90 })));
  assert.ok(!pen.send(event('pointermove', 211, 130, { sequence: 9 })));
  assert.ok(pen.send(event('pointermove', 311, 100)));
  assert.equal(seen.length, 2);
  assert.equal(seen[0].pressure, 0);
  assert.equal(seen[0].tiltX, -22);
  assert.equal(seen[0].twist, 90);
  assert.equal(seen[1].pressure, undefined);
  assert.equal(seen[1].target, other);
  assert.ok(seen[1].timeStamp > seen[0].timeStamp && seen[1].order > seen[0].order);
  surface.native({ type: 'wheel', pointerId: 7 });
  pen.send(event('wheel', 211, 100, { deltaX: .25, deltaY: 1, deltaMode: 0 }));
  surface.native({ type: 'wheel', pointerId: 8 });
  assert.equal(wheels[0], wheels[2]);
  assert.equal(wheels[1], pen.key);
  assert.notEqual(wheels[1], wheels[0]);
  surface.close();
  assert.equal(seen.at(-1), 'unmount');
  assert.equal(router.captures, 0);
  assert.ok(!pen.send(event('pointerup')));
});

test('Колесо закрывшей холст ноды не перехватывает серию другого устройства', () => {
  const { router, graph } = setup();
  const { input, a, b, camera } = graph(11);
  const src = router.connect(), first = src.pointer(21), second = src.pointer(33);
  camera.setViewport(160, 120);
  camera.pan(-120, -140);
  assert.ok(input._wheelCameraLatched(a, { timeStamp: 100 }, first.key));
  camera.setViewport(1200, 650);
  camera.pan(120, 140);
  assert.ok(!input._wheelCameraLatched(b, { timeStamp: 110 }, second.key));
  assert.ok(input._wheelCameraLatched(b, { timeStamp: 120 }, first.key));
  assert.ok(!input._wheelCameraLatched(b, { timeStamp: 380 }, first.key));
});

test('Повторный ID касания не наследует адрес клавиатуры. Мышь сохраняет его между нажатиями', () => {
  const { router, doc } = setup();
  const node = new Surface(), keys = [];
  doc.elementFromPoint = () => node;
  router.port.register(node, { key(e) { keys.push(e); return true; } });
  const src = router.connect(), kb = src.keyboard(1);
  const options = { pointerType: 'touch', device: 'panel' };
  const first = src.pointer(1, options);
  assert.ok(kb.bind(first));
  first.send(event('pointerdown'));
  assert.ok(kb.send({ type: 'keydown', code: 'KeyA' }));
  first.send(event('pointerup'));
  const next = src.pointer(1, options);
  assert.notEqual(first.key, next.key);
  next.send(event('pointerdown'));
  assert.ok(!kb.send({ type: 'text', text: 'а' }));
  assert.ok(!first.send(event('pointerup')));
  const mouse = src.pointer(1);
  kb.bind(mouse);
  mouse.send(event('pointerdown')); mouse.send(event('pointerup'));
  assert.ok(kb.send({ type: 'text', text: 'б' }));
  assert.equal(keys.length, 2);
  assert.equal(keys[1].pointerId, mouse.key);
  assert.equal(keys[1].text, 'б');
  src.close();
  assert.equal(router.captures, 0);
});

test('Произвольное число устройств и 100 повторов подключения без оставшихся захватов', () => {
  const { router, doc, win } = setup();
  const node = new Surface(), live = new Set(), typed = new Map();
  doc.elementFromPoint = () => node;
  const ops = {
    pointerdown(e) { live.add(e.pointerId); },
    pointercancel(e) { live.delete(e.pointerId); },
    key(e) { typed.set(e.pointerId, e.keyboard.id); return true; },
  };
  for (let n = 1; n <= 100; n++) {
    const surface = router.port.register(node, ops), source = router.connect();
    for (let i = n; i > 0; i--) {
      const m = source.pointer(i);
      if (i % 3) source.keyboard(i).bind(m);
      m.send(event('pointerdown'));
      const kb = source.keyboard(i + n);
      if (i % 2) kb.bind(m);
      assert.equal(kb.send({ type: 'keydown', code: 'Enter' }), !!(i % 2));
      if (i % 2) assert.equal(typed.get(m.key), i + n);
    }
    assert.equal(router.captures, n);
    if (n % 2) surface.close();
    source.close(); surface.close();
    assert.equal(router.captures + live.size, 0);
    typed.clear();
  }
  router.dispose();
  assert.ok([...win.listeners.values(), ...doc.listeners.values()].every(s => !s.size));
});

test('Отказ занятой поверхности при разном порядке подключения и снятия устройств локален', () => {
  for (const n of [17, 31, 53]) {
    const {router, doc} = setup();
    const source = router.connect(), node = new Surface(), live = new Set(), keys = [];
    doc.elementFromPoint = () => node;
    router.port.register(node, {
      pointerdown(e) {
        if (live.size === n) return false;
        live.add(e.pointerId);
      },
      pointercancel(e) { assert.ok(live.delete(e.pointerId)); },
      pointerup(e) { assert.ok(live.delete(e.pointerId)); },
      key(e) { keys.push(e.pointerId); return true; },
    });
    // Разные перестановки одного набора. У каждого третьего нет клавиатуры.
    const order = step => Array.from({length: n}, (_, i) => i * step % n);
    const devices = [];
    for (const id of order(7)) {
      const p = source.pointer(id), k = id % 3 ? source.keyboard(n - id) : null;
      k?.bind(p);
      assert.ok(p.send(event('pointerdown')));
      devices[id] = {p, k, press: p.press};
    }
    const waiting = source.pointer(n);
    assert.equal(waiting.send(event('pointerdown')), false);
    assert.equal(waiting.send(event('pointerup')), false);
    assert.equal(router.captures, n);
    for (const id of order(13)) {
      const {p, k, press} = devices[id];
      assert.equal(p.press, press);
      if (k) {
        assert.ok(k.send({type: 'text', text: 'a'}));
        assert.equal(keys.pop(), p.key);
      }
      if (id % 2) assert.ok(p.send(event('pointerup')));
      p.close();
      if (k) assert.equal(k.send({type: 'text', text: 'b'}), false);
      if (id === 0) assert.ok(waiting.send(event('pointerdown')));
      assert.equal(router.captures, live.size);
    }
    assert.deepEqual([...live], [waiting.key]);
    source.close();
    assert.equal(router.captures + live.size + keys.length, 0);
    router.dispose();
  }
});

test('Отмена одноразового контакта освобождает его номер и временную привязку', () => {
  const { router, doc, graph } = setup();
  const g = graph(11);
  doc.elementFromPoint = () => g.host;
  const source = router.connect(), opts = { device: 'panel', pointerType: 'touch' };
  const old = source.pointer(1, opts), kb = source.keyboard(9);
  kb.bind(old);
  old.send(event('pointerdown'));
  router.reset('hidden');
  const next = source.pointer(1, opts);
  assert.ok(next.send(event('pointerdown')));
  assert.ok(!old.send(event('pointerup')));
  assert.equal(router.captures, 1);
  kb.close();
  assert.ok(next.send(event('pointerup')));
  assert.deepEqual(g.actions, [['onNodeClick', g.a]]);
});

test('Отмена после освобождения ноды с неподвижным указателем', () => {
  const { graph, router } = setup();
  const { send, input, u, a, actions, host } = graph(11);
  send('down', 1, 200, 137, 10);
  u.free(a);
  input.checkTargets();
  assert.equal(input.pointers.size + host.captured.size + router.captures, 0);
  send('up', 1, 200, 137, 40);
  assert.deepEqual(actions, []);
});

test('Двойной щелчок требует двух щелчков одного указателя по одной живой ноде', () => {
  const { graph, doc, router } = setup();
  const { actions, host, a, b, send } = graph(11);
  doc.elementFromPoint = () => host;
  for (const [id, x] of [[1, 200], [2, 200], [2, 600]]) {
    send('down', id, x, 137, 10);
    send('up', id, x, 137, 30);
    send('dblclick', id, x, 137, 31);
  }
  assert.deepEqual(actions, [['onNodeClick', a], ['onNodeClick', a], ['onNodeClick', b]]);
  const mouse = router.connect().pointer(2);
  for (const detail of [1, 2]) {
    mouse.send(event('pointerdown'));
    mouse.send(event('pointerup', 211, 156, { detail }));
  }
  assert.deepEqual(actions.filter(([name]) => name === 'onNodeDblClick'), [['onNodeDblClick', a]]);
});

test('Уход за порог с возвратом и отпускание другой кнопки не создают щелчка', () => {
  const { graph } = setup();
  const { send, actions, input } = graph(11);
  send('down', 1, 200, 200, 10);
  send('move', 1, 230, 200, 30);
  send('up', 1, 200, 200, 50);
  send('down', 1, 200, 200, 80);
  send('move', 1, 200, 200, 85, { button: 2, buttons: 3 });
  assert.equal(input.pointers.get(1).buttons, 3);
  send('move', 1, 200, 200, 90, { button: 0, buttons: 2 });
  send('up', 1, 200, 200, 100, { button: 2 });
  assert.deepEqual(actions, []);
});

test('Сбойные координаты, отсутствие ID и устаревшие сообщения не меняют камеру', () => {
  const { router, doc, graph } = setup();
  const { camera, host } = graph(11);
  doc.elementFromPoint = () => host;
  const source = router.connect();
  assert.throws(() => source.pointer());
  const m = source.pointer(0);
  assert.ok(!m.send(event('pointerdown', NaN)));
  assert.ok(!m.send(event('wheel', 120, 310, { deltaX: 1 })));
  assert.ok(!m.send(event('pointermove', 1, 2, { sequence: 1 })));
  assert.equal(router.captures, 0);
  assert.deepEqual([camera.x, camera.y, camera.scale], [0, 0, 1]);
});

test('Две сенсорные поверхности, перо и мышь не смешивают контакты', () => {
  const { graph, doc, router } = setup();
  const { host, camera, input } = graph(11);
  doc.elementFromPoint = () => host;
  const src = router.connect();
  const touch = (id, device) => src.pointer(id, { device, pointerType: 'touch' });
  const a = touch(1, 'a'), b = touch(1, 'b'), c = touch(2, 'a'), d = touch(3, 'a');
  const pen = src.pointer(7, { pointerType: 'pen' }), mouse = src.pointer(8);
  for (const [i, p] of [pen, mouse, a, b, c, d].entries()) p.send(event('pointerdown', 750 + 50 * i, 420));
  assert.equal(input.pointers.get(c.key).pinch.a.id, a.key);
  for (const p of [pen, mouse, b, d]) assert.equal(input.pointers.get(p.key).role, 'pan');
  c.send(event('pointermove', 960, 420));
  c.send(event('pointermove', 982, 420));
  assert.equal(camera.scale, 1.2);
  a.send(event('pointerup', 850, 420));
  const x = camera.x;
  c.send(event('pointermove', 994, 420));
  assert.equal(camera.x, x - 10);
  src.close();
  assert.equal(input.pointers.size + input.states.size + router.captures, 0);
});

test('Привязанная клавиатура приостанавливает только свой захват', () => {
  const { graph, doc, router } = setup();
  const { host, camera, input } = graph(11);
  doc.elementFromPoint = () => host;
  const src = router.connect(), m = src.pointer(1), kb = src.keyboard(1);
  kb.bind(m);
  m.send(event('pointerdown'));
  assert.ok(kb.send({ type: 'keydown', code: 'Space' }));
  m.send(event('pointermove', 230));
  assert.equal(camera.x, -19);
  kb.close();
  assert.ok(!input.states.get(m.key).space);
  assert.equal(input.cameraBusy(), false);
  m.send(event('pointermove', 260));
  assert.equal(camera.x, -19);
  src.close();
});

test('Одинаковая передача двух правок через DOM и программный источник', () => {
  function run(virtual) {
    const { router, graph, doc } = setup();
    const s = graph(11), { engine, host, fullTick, u, a, b, d } = s;
    doc.elementFromPoint = () => host;
    const source = router.connect(), devices = [source.pointer(1), source.pointer(2)];
    const events = [], batches = [], frames = [];
    engine.onPriorityChanged = (_, info) => events.push([info.i, info.reason]);
    const stabilize = d.stabilize_nodes_targets_calculation;
    d.stabilize_nodes_targets_calculation = function (did) {
      batches.push([a, b].map(i => u.get_pin_effective_weight(i)));
      return stabilize.call(this, did);
    };
    const send = (type, id, x, t) => {
      if (virtual) devices[id].send(event('pointer' + type, x + 11, 219));
      else s.send(type, id, x, 200, t);
    };
    const frame = () => {
      fullTick();
      frames.push([u.get_priority_body(), ...[a, b].map(i => [u.get_target_size_w(i), u.get_fact_size_w(i),
        u.get_fact_vel_x(i), !!u.instant_get_node_place(i)])]);
    };
    send('down', 0, 100, 10); send('down', 1, 700, 20);
    send('move', 0, 80, 60); send('move', 1, 740, 70);
    frame();
    send('up', 1, 745, 95); send('up', 0, 75, 110);
    frame(); frame();
    assert.deepEqual(batches, [[1001, 1001]]);
    assert.deepEqual(s.actions, [['resize', a], ['resize', b]]);
    assert.deepEqual(events, [[b, 'resize']]);
    assert.equal(router.captures, 0);
    source.close(); s.input.dispose(); router.dispose();
    return { batches, events, frames };
  }
  assert.deepEqual(run(true), run(false));
});

test('Выбор третьей ноды не меняет адреса двух клавиатур в графе', () => {
  const { graph, doc, router } = setup();
  const { engine, u, r, a, b, host, fullTick } = graph(11);
  const c = body(u, AGENT, r, 900, 200);
  const src = router.connect();
  const fields = [a, b].map(i => {
    const node = new Surface(), pointer = src.pointer(i), keyboard = src.keyboard(i);
    node.parentNode = host;
    const text = [];
    router.port.bindTarget(node, i);
    const surface = router.port.register(node, {
      pointerdown() { engine.setPriority(i); },
      key(e) { text.push(e.text); return true; }
    });
    keyboard.bind(pointer);
    return { node, pointer, keyboard, text, surface };
  });
  doc.elementFromPoint = x => fields[x < 400 ? 0 : 1].node;
  for (const [k, field] of fields.entries()) {
    field.pointer.send(event('pointerdown', 211 + k * 400, 219));
    field.pointer.send(event('pointerup', 211 + k * 400, 219));
  }
  engine.setPriority(c);
  fullTick();
  fields[1].keyboard.send({ type: 'text', text: 'правое' });
  fields[0].keyboard.send({ type: 'text', text: 'левое' });
  assert.equal(u.get_priority_body(), c);
  assert.deepEqual(fields.map(f => f.text), [['левое'], ['правое']]);
  engine.setPriority(null);
  fullTick();
  assert.ok(fields.every(f => f.keyboard.send({ type: 'text', text: '!' })));
  assert.equal(u.get_priority_body(), -1);
  src.close();
  for (const field of fields) field.surface.close();
  router.dispose();
});

test('Панели с вложенным фокусом возвращают адрес каждой клавиатуре отдельно', () => {
  const {router} = setup();
  const src = router.connect(), handled = [];
  const items = Array.from({length: 19}, (_, i) => {
    const p = src.pointer(i), keyboard = src.keyboard(i);
    keyboard.bind(p);
    const node = new Surface(), child = new Surface();
    const trigger = router.port.register(node, {});
    const control = router.port.register(child, {key(e) { handled.push([i, e.code]); return true; }});
    trigger.focus(p.key);
    const release = router.port.popup(p.key, {
      focusInside: true, contains: target => target === child,
      key(e) {
        if (e.code !== 'Escape') return false;
        release(true);
        return true;
      },
      close() { release(); },
    });
    control.focus(p.key);
    return {p, keyboard, trigger, control};
  });
  for (const [i, {keyboard}] of items.entries()) {
    assert.ok(keyboard.send({type: 'keydown', code: i % 2 ? 'Escape' : 'ArrowLeft'}));
  }
  assert.deepEqual(handled, items.flatMap((_, i) => i % 2 ? [] : [[i, 'ArrowLeft']]));
  for (const [i, {p, trigger, control}] of items.entries()) {
    assert.equal(trigger.hasFocus(p.key), !!(i % 2));
    assert.equal(control.hasFocus(p.key), !(i % 2));
  }
  router.dispose();
});

test('Между касаниями смена данных закрывает меню только у старой привязки', () => {
  const {router} = setup(), src = router.connect(), closed = [];
  const nodes = [new Surface(), new Surface()];
  for (const [device, node] of nodes.entries()) {
    const p = src.pointer(7, {pointerType: 'touch', device});
    const trigger = router.port.register(node, {});
    router.port.bindTarget(node, 'old');
    trigger.focus(p.key);
    const release = router.port.popup(p.key, {
      followTaps: true, close() { closed.push(device); release(); },
    });
    p.close();
    assert.deepEqual(trigger.focusedBy(), []);
  }
  assert.deepEqual(closed, []);
  router.port.bindTarget(nodes[1], 'new');
  assert.deepEqual(closed, [1]);
  src.close();
  assert.deepEqual(closed, [1, 0]);
  router.dispose();
});

test('Фокус составного контрола, первое и последнее основание, перевязка строки', () => {
  const { router, doc } = setup();
  const src = router.connect(), p = src.pointer(1), q = src.pointer(2);
  const a = new Surface(), b = new Surface(), parent = new Surface(), events = [];
  a.parentNode = b.parentNode = parent;
  const outer = router.port.register(parent, {
    focusWithin(key, node, boundary) { events.push([key.id, node === a ? 'a' : node === b ? 'b' : '-', boundary]); },
  });
  const left = router.port.register(a, {}), right = router.port.register(b, {});
  router.port.bindTarget(a, 'A');
  doc.elementFromPoint = () => a;
  p.send(event('pointerdown')); p.send(event('pointerup'));
  assert.ok(left.hasFocus(p.key) && outer.hasFocusWithin(p.key) && !outer.hasFocus(p.key));
  assert.ok(left.focus(q.key));
  assert.deepEqual(left.focusedBy(), [p.key, q.key]);
  assert.ok(right.focus(p.key));
  assert.ok(!left.blur(p.key) && right.hasFocus(p.key));
  router.port.bindTarget(a, 'B');
  assert.ok(!left.hasFocus(q.key) && outer.hasFocusWithin(p.key));
  assert.equal(outer.hasFocusWithin(q.key), false);
  b.isConnected = false;
  assert.ok(!outer.hasFocusWithin(p.key));
  assert.deepEqual(events, [[1, 'a', true], [2, 'a', false], [1, 'b', false], [2, '-', false], [1, '-', true]]);
  p.close();
  assert.ok(!left.focus(p.key));
  router.dispose();
});

test('Несколько слотов графа и два фокуса в одном слоте, повторное занятие индекса', () => {
  const { router, graph } = setup();
  const { host, a, b, director, tick, u, engine } = graph(11);
  const src = router.connect(), p = src.pointer(1), q = src.pointer(2), r = src.pointer(3);
  host.contains = () => true;
  function field(i) {
    const card = { _body: i, parentNode: host };
    const slot = { parentNode: card };
    const field = new Surface();
    field.parentNode = slot;
    field.closest = selector => selector === '[data-intergentum-slot]' ? slot : null;
    return { card, control: router.port.register(field, {}) };
  }
  const first = field(a), second = field(b);
  // Привязка проверяется по самой карточке, одного номера слота недостаточно.
  engine.dom.cards.set(a, first.card);
  engine.dom.cards.set(b, second.card);
  first.control.focus(p.key); second.control.focus(q.key); first.control.focus(r.key);
  const focused = () => [...director.focusBodies.values()].map(v => v.i);
  assert.deepEqual(focused(), [a, b, a]);
  p.close();
  assert.deepEqual(focused(), [b, a]);
  u.free(b); assert.equal(u.alloc(), b);
  tick();
  assert.deepEqual(focused(), [a]);
  assert.ok(!second.control.hasFocus(q.key) && first.control.hasFocus(r.key));
  engine.dom.cards.clear();
  first.control.close();
  assert.deepEqual(focused(), []);
  router.dispose();
});

test('Несколько наведений, уход с общей ноды и возврат старого onNodeHover', () => {
  const { router, doc, graph } = setup();
  const { host, engine, a, b, input } = graph(11);
  doc.elementFromPoint = () => host;
  const legacy = [], tagged = [];
  engine.onNodeHover = (_, info) => legacy.push(info?.i ?? null);
  engine.onNodePointerHover = (key, info) => tagged.push([key.id, info?.i ?? null]);
  const src = router.connect(), p = src.pointer(1), q = src.pointer(2), r = src.pointer(3);
  const move = (m, x) => m.send(event('pointermove', x + 11, 156, { buttons: 0 }));
  move(p, 200); move(q, 600); move(r, 600); move(p, 201);
  input.refreshHover();
  assert.equal(engine._hoverCounts.get(b), 2);
  q.close();
  assert.equal(engine._hoverCounts.get(b), 1);
  r.close(); router.reset('view');
  assert.deepEqual(legacy, [a, b, a, null]);
  assert.deepEqual(tagged, [[1,a], [2,b], [3,b], [2,null], [3,null], [1,null]]);
  assert.equal(engine._hoverCounts.size, 0);
  router.dispose();
});

test('Capture выдаёт накопленные изменения только при уходе последнего основания', () => {
  const node = {}, a = {}, b = {};
  Capture.hold(node, a);
  Capture.hold(node, a);
  Capture.hold(node, b);
  Capture.hold(node);
  Capture.queue(node, 1);
  assert.deepEqual(Capture.release(node, a), []);
  assert.deepEqual(Capture.release(node), []);
  Capture.queue(node, 2);
  assert.deepEqual(Capture.release(node, a), []);
  assert.deepEqual(Capture.peek(node), [1, 2]);
  assert.ok(Capture.isHeld(node));
  assert.deepEqual(Capture.release(node, b), [1, 2]);
  assert.ok(!Capture.isHeld(node));
  assert.deepEqual(Capture.release(node, b), []);
});

test('Вложенный ввод проходит решение графа один раз, оставляя историю своему виду', () => {
  const {router, doc} = setup();
  const host = new Surface(), view = new Surface(), field = new Surface();
  view.parentNode = host;
  field.parentNode = view;
  const calls = [], left = [], hovers = new Set();
  router.port.register(host, {
    wheelCapture(e) { calls.push('capture'); return e.ctrlKey; },
    intercept: e => e.button === 1,
    pointerdown: () => calls.push('pan'),
  });
  const outer = router.port.register(view, {
    observe:true,
    pointerenter: e => hovers.add(e.pointerId), pointerleave: e => hovers.delete(e.pointerId),
    wheelLeave: key => left.push(key),
    wheel: () => calls.push('view'),
  });
  router.port.register(field, {
    wheel(e) { calls.push('field'); return !e.shiftKey; },
    pointerdown: () => calls.push('edit'),
  });
  const src = router.connect(), p = src.pointer(11), q = src.pointer(12);
  doc.elementFromPoint = x => x > 0 ? field : host;
  const wheel = (device, options) => device.send(event('wheel', 1, 1,
    {buttons:0, deltaX:0, deltaY:1, deltaMode:2, ...options}));
  assert.ok(wheel(p, {ctrlKey:true}));
  assert.ok(wheel(q, {}));
  assert.ok(wheel(p, {shiftKey:true}));
  assert.deepEqual(calls, ['capture','capture','field','capture','field','view']);
  p.send(event('pointermove',1,1,{buttons:0}));
  q.send(event('pointermove',1,1,{buttons:0}));
  assert.equal(hovers.size, 2);
  p.send(event('pointermove',-1,1,{buttons:0}));
  assert.deepEqual(left, [p.key]);
  assert.deepEqual([...hovers], [q.key]);
  p.send(event('pointerdown',1,1,{button:1, buttons:4}));
  q.send(event('pointerdown'));
  assert.deepEqual(left, [p.key,q.key]);
  assert.deepEqual(calls.slice(-2), ['pan','edit']);
  src.close();
  assert.equal(hovers.size, 0);
  assert.equal(router.captures, 0);
  outer.close();
  router.dispose();
});

test('Модификаторы объединяются только у клавиатур одного указателя', () => {
  const {router, doc} = setup();
  const src = router.connect(), p = src.pointer('pen'), q = src.pointer('mouse');
  const a = src.keyboard(1), b = src.keyboard(2), c = src.keyboard(3);
  const surface = new Surface(), received = [];
  doc.elementFromPoint = () => surface;
  const target = router.port.register(surface, {
    key(e) { if (e.code === 'KeyX') received.push([!!e.shiftKey, !!e.ctrlKey]); return true; },
    pointermove(e) { received.push([!!e.shiftKey, !!e.ctrlKey]); },
  });
  target.focus(p.key);
  target.focus(q.key);
  a.bind(p); b.bind(p); c.bind(q);
  const down = (k, code) => k.send({type: 'keydown', code});
  down(a, 'ShiftLeft'); down(b, 'ShiftRight'); down(c, 'ControlLeft');
  a.send({type: 'keyup', code: 'ShiftLeft'});
  down(a, 'KeyX'); down(c, 'KeyX');
  p.send(event('pointermove', 2, 2, {buttons: 0}));
  b.close();
  p.send(event('pointermove', 2, 2, {buttons: 0}));
  q.send(event('pointermove', 2, 2, {buttons: 0}));
  assert.deepEqual(received, [[true,false],[false,true],[true,false],[false,false],[false,true]]);
  router.dispose();
});

test('Привязка, повтор и композиция не пересекают адреса', () => {
  const {router} = setup();
  const src = router.connect(), p = src.pointer(1), q = src.pointer(2);
  const kb = src.keyboard(5), events = [];
  const field = name => router.port.register(new Surface(), {
    key(e) { events.push([name, e.type, e.code || e.text]); return true; },
    cancelKey(e) { events.push([name, 'cancel', e.code]); },
  });
  const a = field('a'), b = field('b');
  a.focus(p.key); b.focus(q.key);
  assert.equal(kb.send({type:'text', text:'?'}), false);
  kb.bind(p);
  const binding = kb.binding;
  kb.send({type:'keydown', code:'Enter'});
  kb.bind(q);
  assert.equal(kb.send({type:'text', text:'stale', binding}), false);
  assert.equal(kb.send({type:'keydown', code:'Enter', repeat:true}), false);
  assert.equal(kb.send({type:'text', text:'early'}), false);
  kb.send({type:'keyup', code:'Enter'});
  assert.ok(kb.send({type:'text', text:'Я'}));
  kb.send({type:'compositionstart'});
  kb.send({type:'keydown', code:'Enter', isComposing:true});
  kb.send({type:'keyup', code:'Enter'});
  a.focus(q.key);
  assert.equal(kb.send({type:'compositionend'}), false);
  kb.send({type:'keydown', code:'ArrowRight'});
  b.focus(q.key);
  assert.equal(kb.send({type:'keydown', code:'ArrowRight', repeat:true}), false);
  assert.equal(kb.send({type:'keyup', code:'ArrowRight'}), false);
  assert.deepEqual(events, [
    ['a','keydown','Enter'], ['a','cancel','Enter'], ['b','text','Я'],
    ['b','compositionstart',undefined], ['a','keydown','ArrowRight'], ['a','cancel','ArrowRight'],
  ]);
  router.dispose();
});

test('Два пробела на одном жесте удерживаются независимо', () => {
  const {graph, doc, router} = setup();
  const {host, input} = graph(11);
  doc.elementFromPoint = () => host;
  const src = router.connect(), p = src.pointer(1);
  const a = src.keyboard(1), b = src.keyboard(2);
  a.bind(p); b.bind(p);
  p.send(event('pointerdown'));
  for (const k of [a, b]) assert.ok(k.send({type:'keydown', code:'Space'}));
  a.send({type:'keyup', code:'Space'});
  assert.ok(input.states.get(p.key).space);
  b.close();
  assert.ok(!input.states.get(p.key).space);
  router.dispose();
});

test('Команда вызывается один раз, с остановкой на первом обработчике и отменой до демонтажа', () => {
  const {router} = setup();
  const src = router.connect(), p = src.pointer(1), k = src.keyboard(1);
  k.bind(p);
  const node = new Surface(), pane = node.parentNode = new Surface();
  const calls = [];
  const editor = router.port.register(node, {key: e => e.code === 'KeyB'});
  const listen = router.port.listenKeys(pane, e => {
    calls.push(e.type); e.preventDefault();
  }, e => calls.push('cancel-' + e.code));
  router.port.listenKeys(pane, () => calls.push('another'));
  editor.focus(p.key);
  for (const code of ['KeyB', 'KeyS']) {
    k.send({type:'keydown', code, ctrlKey:true});
    k.send({type:'keyup', code, ctrlKey:true});
  }
  k.send({type:'keydown', code:'Equal'});
  listen();
  assert.equal(k.send({type:'keydown', code:'Equal', repeat:true}), false);
  editor.close();
  assert.deepEqual(calls, ['keydown','keydown','cancel-Equal']);
  router.dispose();
});

test('Инструмент у поверхности переживает тап, у отключённого источника и соседнего пера свой ключ', () => {
  const {router} = setup(), {toolOwner, connected} = router.port;
  const source = router.connect(), other = router.connect();
  const tap = (src, device, pointerType = 'touch') => src.pointer(1, {device, pointerType, hover: false});
  const first = tap(source, 1), owner = toolOwner(first.key);
  first.close();
  const second = tap(source, 1);
  assert.notEqual(first.key, second.key);
  assert.equal(toolOwner(second.key), owner);
  second.close();
  const pen = toolOwner(tap(source, 1, 'pen').key);
  const adjacent = toolOwner(tap(source, 2).key);
  const independent = toolOwner(tap(other, 1).key);
  assert.equal(new Set([owner, pen, adjacent, independent]).size, 4);
  assert.equal(connected(owner), true);
  const lost = new Set();
  const stop = router.port.onDisconnect(key => lost.add(key));
  source.close();
  assert.deepEqual(lost, new Set([owner, pen, adjacent]));
  assert.equal(connected(owner), false);
  assert.equal(connected(independent), true);
  stop();
  router.dispose();
  assert.equal(lost.size, 3);
});

test('Обычная мышь, сенсорная панель и различимые перья выбирают инструменты независимо', () => {
  const {router} = setup(), {toolOwner} = router.port;
  assert.equal(toolOwner(1, {pointerType:'mouse'}), null);
  const key = (n, type, device) => toolOwner(n, {pointerType:type, persistentDeviceId:device});
  assert.equal(key(2, 'touch', 1), key(3, 'touch', 1));
  assert.notEqual(key(3, 'touch', 1), key(3, 'pen', 1));
  assert.notEqual(key(4, 'pen', 1), key(4, 'pen', 2));
  router.dispose();
});

test('Захваченные края уточняются без повторного поиска. Отпускание другого указателя синхронно', () => {
  const {router, graph, win, doc} = setup();
  const {host, director, tick, actions, a, b, u} = graph(11);
  const hits = [], passes = [];
  let time = 0;
  win.performance.now = () => time;
  doc.elementFromPoint = x => { hits.push(x); return host; };
  const step = director._physStep;
  director._physStep = function(group) {
    passes.push(group.held.map(s => [s.i, s.kind]));
    return step.call(this, group);
  };
  const source = router.connect();
  const left = source.pointer(0), right = source.pointer(1), other = source.pointer(2);
  assert.ok(left.send(event('pointerdown', 111, 219)));
  assert.ok(right.send(event('pointerdown', 311, 219)));
  assert.ok(other.send(event('pointerdown', 611, 219)));
  for (let n = 1; n <= 1000; n++) {
    time = 20 + n;
    assert.ok(left.send(event('pointermove', 111 - n / 50, 219)));
    assert.ok(right.send(event('pointermove', 311 + n / 25, 219)));
    if (n === 500) {
      assert.ok(other.send(event('pointerup', 611, 219)));
      assert.equal(router.captures, 2);
      assert.deepEqual(actions, [['onNodeClick', b]]);
    }
  }
  assert.deepEqual(hits, [111, 311, 611, 611]);
  assert.equal(director.stats.move, 2000);
  assert.equal(director.stats.moveОбъединено, 1998);
  assert.equal(passes.length, 0);
  tick();
  // Щелчок по B доставлен. Само тело участвует в заключительном
  // расчёте до применения факта, пока обе кромки A ещё захвачены.
  assert.deepEqual(passes, [[[a, 'gesture'], [b, 'ending']]]);
  assert.deepEqual(u.instant_get_node_place(a, []), [210, 200, 260, 160]);
  assert.ok(left.send(event('pointerup', 90, 219)));
  assert.ok(right.send(event('pointerup', 352, 219)));
  tick(); tick();
  assert.equal(router.captures, 0);
  assert.deepEqual(actions, [['onNodeClick', b], ['resize', a]]);
  assert.deepEqual(hits.slice(4), [90, 352]);
  router.dispose();
});

test('Граф из покоя принимает потоки разной частоты и отпускает каждый край один раз', () => {
  const {router, graph, win, doc} = setup();
  const {u, r, host, director, fullTick, actions} = graph(11);
  const source = router.connect();
  let time = 0;
  win.performance.now = () => time;
  doc.elementFromPoint = () => host;
  const hands = Array.from({length: 17}, (_, j) => {
    const x = 90 + 190 * (j % 6), y = 345 + 115 * Math.floor(j / 6);
    const i = body(u, AGENT, r, x, y, {w: 100, h: 60});
    u.set_resize_attrs(i, true, 10, 10, 1500, 1000);
    const pointer = source.pointer(j * 7 % 17);
    if (j % 3) source.keyboard(17 - j).bind(pointer);
    return {i, x, stride: 1 << (j % 4), dx: 0,
      send(type) { assert.ok(pointer.send(event(type, 11 + x + 50 + this.dx, 19 + y))); }};
  });
  for (let k = 0; k < 3; k++) fullTick();
  assert.equal(u.activeCount, 0);
  let held = 0;
  for (const n of [1, 3, 7, 17, 5, 2, 1, 0]) {
    while (held < n) hands[held++].send('pointerdown');
    while (held > n) hands[--held].send('pointerup');
    assert.equal(router.captures, n);
    assert.equal(director.grabs.size, n);
    const before = director.stats.moveПрименено;
    // Одинаковый конец кадра для 125, 250, 500 и 1000 отсчётов в секунду.
    for (let dt = 1; dt <= 32; dt++) {
      time++;
      for (let j = 0; j < n; j++) {
        const h = hands[j];
        if (time % h.stride) continue;
        h.dx = 1 + (time + j) % 18;
        h.send('pointermove');
      }
    }
    assert.equal(director.stats.moveПрименено, before);
    fullTick();
    // После отпускания соседей комната сама может двигаться. Центр ноды
    // хранится в её локальных координатах с точностью Float32.
    for (const h of hands.slice(0, n)) {
      assert.equal(u.get_fact_size_w(h.i), 100 + h.dx);
      assert.equal(u.get_fact_pos_x(h.i), Math.fround(h.x + h.dx / 2 - u.get_fact_pos_x(r)));
    }
  }
  fullTick();
  assert.equal(director.stats.upВызовов, hands.length);
  assert.equal(director.stats.upХолостых, 0);
  assert.deepEqual(actions.sort((a, b) => a[1] - b[1]), hands.map(h => ['resize', h.i]));
  assert.equal(director.grabs.size, 0);
  source.close();
  router.dispose();
});

test('Захват движения проверяет окно и поколение до доставки. Колесо и отпускание ищут фактическую цель', () => {
  const {router, doc} = setup();
  const start = new Surface(), other = new Surface(), modal = new Surface();
  const log = [];
  doc.body = doc.activeElement = new Surface();
  doc.elementFromPoint = x => x < 300 ? start : other;
  let alive = true;
  router.port.register(start, {
    pointerdown: () => ({captureMoves: true}),
    valid: () => alive,
    pointermove: e => log.push(e.target === start && e.clientX),
    pointerup: e => log.push(e.target === other && 'up'),
    pointercancel: (_, reason) => log.push(reason),
  });
  router.port.register(other, {wheel: () => log.push('wheel')});
  const pointer = router.connect().pointer(5);
  for (const cause of ['up', 'target', 'modal', 'buttons0']) {
    assert.ok(pointer.send(event('pointerdown')));
    if (cause === 'up') {
      pointer.send(event('pointermove', 341));
      pointer.send(event('wheel', 341, 100, {deltaX: 0, deltaY: 1}));
    } else {
      alive = cause !== 'target';
      doc.querySelector = () => cause === 'modal' ? modal : null;
      pointer.send(event('pointermove', 345, 160, {buttons: cause === 'buttons0' ? 0 : 1}));
      alive = true;
      doc.querySelector = () => null;
    }
    pointer.send(event('pointerup', 345));
    assert.equal(router.captures, 0);
  }
  assert.deepEqual(log, [341, 'wheel', 'up', 'target', 'modal', 'buttons0']);
  router.dispose();
});
