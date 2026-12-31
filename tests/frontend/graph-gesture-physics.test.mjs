// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { AGENT, BP, G, GUI, ROOM, body, boxes, scoped, world } from './graph-fixture.mjs';
import { scene } from './graph-input-fixture.mjs';

function checkWorld(u, i, x, y) {
  for (const kind of [G.math.KIND.TARGET, G.math.KIND.FACT]) {
    const [wx, wy] = world(u, i, kind);
    assert.ok(Math.hypot(wx - x, wy - y) < .001, JSON.stringify({ i, kind, wx, wy, x, y }));
  }
}

test('Ручное положение входит в каждый проход один раз, включая смену поколения и рост', () => {
  const { u, a } = scene(), visits = [];
  const each = () => u.instant_for_each((i, p) => visits.push([i, p[0]]), []);
  u.instant_set_node_place(a, 100, 100, 100, 100);
  u.instant_reset_node_place(a);
  u.instant_set_node_place(a, 140, 100, 100, 100);
  each(); each();
  assert.deepEqual(visits, [[a, 140], [a, 140]]);
  u.free(a);
  assert.equal(u.alloc(), a);
  assert.equal(u.instant_get_node_place(a), null);
  u.instant_set_node_place(a, 160, 100, 100, 100);
  const old = u.cap;
  while (u.cap === old) u.alloc();
  u.instant_reset_node_place(a);
  u.instant_set_node_place(a, 180, 100, 100, 100);
  each();
  assert.deepEqual(visits.slice(2), [[a, 180]]);
  u.instant_clear();
  assert.equal(u.instantList.length, 0);
  u.instant_set_node_place(a, 210, 100, 100, 100);
  each();
  assert.deepEqual(visits.slice(3), [[a, 210]]);
});

for (const cls of [ROOM, AGENT]) for (const reverse of [true, false]) {
  test('Родитель и потомок через промежуточное тело · ' + cls + ' · сначала ребёнок ' + reverse, () => {
    const { u, r, tick } = scene();
    const p = body(u, cls, r, 200, 400), m = body(u, GUI, p, 50, 0);
    const child = body(u, AGENT, m, 150, 0, { scale: .5 });
    const shifts = [[p, 220], [child, 420]];
    for (const [i, x] of reverse ? shifts.reverse() : shifts) u.instant_set_node_place(i, x, 400, 100, 100);
    for (let k = 0; k < 2; k++) {
      tick();
      checkWorld(u, p, 220, 400);
      checkWorld(u, child, 420, 400);
      assert.equal(u.get_target_size_w(child), 200);
      assert.equal(u.get_fact_size_w(child), 200);
      assert.equal(u.get_target_box_w(child), 200);
    }
  });
}

function contactScene(y = 0) {
  const w = boxes(5);
  w.cx.set([0, 80, 160, 500, 585]);
  w.cy[1] = y;
  w.role.set([3, 0, 3, 3, 0]);
  return w;
}

test('Зажатие и свободная пара не делят откат', () => {
  const w = contactScene();
  const r = BP.step(w);
  assert.ok(r.complete);
  assert.deepEqual([...w.cx], [0, 80, 160, 500, 600.0001]);
  assert.equal(r.moved, 1);
  assert.equal(r.overlapping, 2);
  assert.equal(r.depth, 20);
  assert.equal(r.area, 4000);
  assert.equal(r.stop, 'residual');
  assert.equal(BP.step(w).moved, 0);
});

test('Общая неподвижная стенка не связывает независимые толчки', () => {
  const w = boxes(4);
  w.cx.set([0, 80, 160, 245]);
  w.role.set([3, 0, 3, 0]);
  const r = BP.step(w);
  assert.ok(r.complete);
  assert.deepEqual([...w.cx], [0, 80, 160, 260.0001]);
  assert.equal(r.overlapping, 2);
});

test('Контакт после толчка присоединяет ранее свободного соседа к откату', () => {
  const w = boxes(6);
  w.role.set([3, 0, 0, 3, 3, 0]);
  w.cx.set([0, 70, 180, 280, 500, 585]);
  const r = BP.step(w);
  assert.ok(r.complete);
  assert.deepEqual([...w.cx], [0, 70, 180, 280, 500, 600.0001]);
  assert.equal(r.overlapping, 1);
  assert.ok(r.merges >= 1);
  const check = BP.inspect(w, BP.begin(w), true);
  assert.equal(r.area, check.area);
  assert.deepEqual([...w._pairs.slice(0, 2)], [0, 1]);
});

test('Ни один лимит не оставляет сдвиг без полного обхода', () => {
  for (const [option, reason] of [[{ boxActiveCap: 4 }, 'cap'], [{ boxPairLimit: 2 }, 'pairs'],
    [{ boxWorkLimit: 30 }, 'budget'], [{ boxInnerMax: 1, boxWorkLimit: 130 }, 'budget']]) {
    const w = contactScene(), saved = w.cx.slice(), budget = BP.begin(w, option);
    const r = BP.step(w, { budget });
    assert.equal(r.complete, false);
    assert.equal(r.stop, reason);
    assert.ok(budget.left >= 0);
    assert.deepEqual(w.cx, saved);
  }
});

function* permutations(ids) {
  if (!ids.length) yield '';
  for (const id of ids) for (const next of permutations(ids.replace(id, ''))) yield id + next;
}
function card(s, parent, x, y, opt = {}) {
  const i = body(s.u, AGENT, parent, x, y, opt);
  s.u.set_resize_attrs(i, true, 10, 10, 1500, 1000);
  return i;
}

for (const y of [0, 10]) test('120 перестановок при неизменных индексах тел, Y = ' + y, () => {
  const s = scene();
  const { u, r, send, tick, director } = s;
  const ids = 'ABCDE', starts = [65, 180, 295, 565, 685], finish = [100, 180, 260, 600, 685];
  const bodies = starts.map((x, i) => card(s, r, x, 400 + (i === 1 ? y : 0), { pin: 1 }));
  u.set_pin_weight(s.a, 0); u.set_pin_weight(s.b, 0);
  let expected, count = 0;
  for (const order of permutations(ids)) {
    const t = 200 * count++;
    for (const [k, key] of [...order].entries()) {
      if ('BE'.includes(key)) continue;
      const i = ids.indexOf(key);
      send('down', k, starts[i], 366, t + 10);
      send('move', k, finish[i], 366, t + 50);
    }
    tick();
    const [trace] = director.physicsProbe().rooms;
    assert.deepEqual(trace.bodies.map(b => b.i), [0, 2, 3, 1, 4].map(i => bodies[i]));
    const out = bodies.map(i => world(u, i));
    if (!expected) expected = out;
    assert.deepEqual(out, expected);
    for (const i of [0, 2, 3]) checkWorld(u, bodies[i], finish[i], 400);
    checkWorld(u, bodies[4], 700.0001, 400);
    if (!y) checkWorld(u, bodies[1], 180, 400);
    else assert.equal(trace.overlapping, 0);
    s.engine.cancelInput('world');
    for (const [k, i] of bodies.entries()) u.instant_set_node_place(i, starts[k], 400 + (k === 1 ? y : 0), 100, 100);
    tick();
    u.instant_clear();
  }
  assert.equal(count, 120);
});

test('Одно место для двух краёв, фиксированное содержимое и независимая пара', () => {
  const s = scene(), { director, u, r, a, b, tick, send } = s;
  const c = card(s, r, 800, 200), d = card(s, r, 920, 200, { pin: 1 });
  send('down', 1, 100, 200, 10);
  send('down', 2, 300, 200, 20);
  send('down', 3, 600, 200, 30);
  send('down', 4, 800, 166, 40);
  send('move', 2, 530, 200, 80);
  send('move', 4, 860, 166, 90);
  tick();
  const [trace] = director.physicsProbe().rooms;
  assert.deepEqual(trace.bodies.map(b => [b.i, b.role]), [[a, 3], [b, 3], [c, 3], [d, 0]]);
  assert.equal(trace.overlapping, 1);
  assert.equal(trace.stop, 'residual');
  checkWorld(u, a, 315, 200); checkWorld(u, b, 600, 200);
  checkWorld(u, d, 960.0001, 200);
  const it = director.stats.физИтераций;
  tick(); tick();
  assert.equal(director.stats.физИтераций, it);
  send('move', 2, 380, 200, 100);
  tick();
  assert.equal(director.physicsProbe().rooms[0].overlapping, 0);
});

function separateRooms(config) {
  const s = scene({ config }), { send, u } = s;
  const rooms = [];
  for (let k = 0; k < 3; k++) {
    const r = body(u, ROOM, -1, 150 + 350 * k, 430, { w: 300, h: 150 });
    const direct = card(s, r, 0, 0), passive = card(s, r, 120, 0, { pin: 1 });
    rooms.push({ r, direct, passive });
  }
  for (const k of [2, 1, 0]) send('down', k, 150 + 350 * k, 399, 10);
  return { ...s, rooms };
}

for (const config of [{ gesturePhysOuter: 1 }, { boxWorkLimit: 110 }]) {
  test('Комнаты делят бюджет без голодания · ' + JSON.stringify(config), () => {
    const { director, rooms, u, send, tick } = separateRooms(config);
    const served = new Set();
    for (let pass = 0; pass < 3; pass++) {
      for (let k = 0; k < 3; k++) send('move', k, 200 + pass * 10 + k * 350, 399, 100 + 50 * pass);
      tick();
      const p = director.physicsProbe();
      assert.equal(p.rooms.length, 3);
      assert.ok(p.budget.left >= 0);
      assert.equal(p.budget.total, config.boxWorkLimit ?? 1048576);
      for (const [k, g] of p.rooms.entries()) {
        const { direct, passive } = rooms[k], x = 200 + pass * 10 + k * 350;
        checkWorld(u, direct, x, 430);
        if (g.complete) {
          served.add(g.room);
          checkWorld(u, passive, x + 100.0001, 430);
        } else {
          assert.ok(['deferred', 'limit', 'budget'].includes(g.stop));
          assert.deepEqual(g.bodies[1].output, g.bodies[1].input.slice(0, 2));
        }
      }
      const it = director.stats.физИтераций;
      tick();
      assert.equal(director.stats.физИтераций, it);
    }
    assert.equal(served.size, 3);
  });
}

const noPads = { enableAnimations: false, frameL: 0, frameT: 0, frameR: 0, frameB: 0 };
for (const blocked of [false, true]) test('Движение рамки, наследование и компенсация · новый контакт ' + blocked, () => {
  const s = scene({ config: noPads }), { u, r, send, tick, director } = s;
  const wall = card(s, r, 650, 400);
  const inner = body(u, ROOM, r, 800, 400, { w: 270, h: 100 });
  const free = card(s, inner, 0, 0);
  const x = blocked ? 915 : 970;
  const held = card(s, inner, x - 800, 0);
  send('down', 1, 650, 365, 10);
  send('down', 2, x, 365, 20);
  send('move', 1, 730, 365, 100);
  tick();
  const report = director.physicsProbe().rooms.find(s => s.room === r);
  assert.equal(report.complete, true);
  assert.equal(report.overlapping, +blocked);
  const end = blocked ? 800 : 830;
  checkWorld(u, wall, 730, 400); checkWorld(u, inner, end, 400);
  checkWorld(u, free, end, 400); checkWorld(u, held, x, 400);
  scoped(u, 'fact', () => s.d.updateFactFrames(1 / 60));
  assert.ok(Math.abs(u.get_fact_frame_w(inner) - (x - end + 100)) < .001);
});

for (const fixed of [false, true]) test('Внутренний толчок меняет наружную рамку · неподвижная стенка ' + fixed, () => {
  const s = scene({ config: noPads }), { u, r, send, tick, director } = s;
  const inner = body(u, ROOM, r, 500, 400, { w: 200, h: 100 });
  const a = card(s, inner, 0, 0), b = card(s, inner, 100, 0, { pin: 1 });
  const d = card(s, inner, -300, 0), e = card(s, inner, -180, 0, { pin: 1 });
  const c = card(s, r, 710, 400, { pin: 1 });
  if (fixed) send('down', 2, 710, 400, 10);
  send('down', 1, 500, 365, 20);
  send('down', 3, 200, 365, 30);
  send('move', 3, 260, 365, 90);
  send('move', 1, 540, 365, 100);
  tick();
  checkWorld(u, d, 260, 400);
  checkWorld(u, e, 360, 400);
  checkWorld(u, a, 540, 400);
  checkWorld(u, b, fixed ? 600 : 640, 400);
  checkWorld(u, c, fixed ? 710 : 740, 400);
  const trace = director.physicsProbe().rooms;
  assert.equal(trace.find(s => s.room === r).overlapping, 0);
  if (fixed) assert.equal(trace.find(s => s.room === inner).stop, 'frame');
});

test('При смене поколения между командами и записью старая коробка не применяется', () => {
  const { director, u, a, actions, d, send, engine } = scene();
  send('down', 1, 300, 200, 10);
  send('up', 1, 340, 200, 50);
  director.tick(1 / 60);
  u.gen[a]++;
  scoped(u, 'targets', () => d.set_instant_target_if_need());
  scoped(u, 'fact', () => d.set_instant_facts_if_need());
  director.consumed();
  engine._flushEvents();
  assert.equal(u.get_target_size_w(a), 200);
  assert.equal(u.get_fact_size_w(a), 200);
  assert.equal(u.instant_get_node_place(a), null);
  assert.deepEqual(actions, []);
});

test('Запиненный потомок при росте родителя остаётся в мировых координатах', () => {
  const s = scene(), { u, a, send, tick } = s;
  const mid = body(u, GUI, a, 0, 100, { bead: true, pin: 1 });
  const child = card(s, mid, 0, 120, { pin: 1 });
  send('down', 1, 300, 200, 10);
  send('move', 1, 400, 200, 70);
  tick(); tick();
  checkWorld(u, a, 250, 200);
  checkWorld(u, child, 200, 420);
  assert.equal(u.instant_get_node_place(mid), null);
});

test('При росте области видимости порядок стабилен, для оторванной ноды берётся цель', () => {
  const s = scene(), { u, a, b, director, r, send, tick, camera } = s;
  const outside = card(s, r, 2060, 400, { pin: 1 });
  const detached = card(s, r, 830, 400, { fx: 760 });
  u.detached[detached] = 1;
  send('down', 1, 300, 200, 100);
  tick();
  const members = () => director.physicsProbe().rooms[0].bodies.map(b => b.i);
  assert.deepEqual(members(), [a, b, detached]);
  checkWorld(u, detached, 830, 400);
  camera.pan(-990, 0);
  tick();
  assert.deepEqual(members(), [a, b, outside, detached]);
  assert.equal(new Set(u.instantList).size, u.instantList.length);
});

for (const end of [1, 2]) test('Две неподвижные ноды расходятся и отпускаются начиная с ' + end, () => {
  const { u, a, b, send, tick, director } = scene();
  send('down', 1, 200, 137, 100);
  send('down', 2, 600, 137, 110);
  send('move', 1, 360, 137, 160);
  send('move', 2, 440, 137, 170);
  tick();
  checkWorld(u, a, 360, 200); checkWorld(u, b, 440, 200);
  const [locked] = director.physicsProbe().rooms;
  assert.equal(locked.locks, 1);
  assert.equal(locked.overlapping, 1);
  assert.equal(locked.moved, 0);
  send('move', 1, 290, 137, 210);
  send('move', 2, 520, 137, 220);
  tick();
  assert.equal(director.physicsProbe().rooms[0].overlapping, 0);
  for (const id of [end, 3 - end]) {
    send('up', id, id === 1 ? 290 : 520, 137, 240);
    tick(); tick();
    checkWorld(u, a, 290, 200); checkWorld(u, b, 520, 200);
  }
  assert.equal(u.instantList.length, 0);
});

for (const cfg of [{ boxActiveCap: 1 }, { boxPairLimit: 0 }, { boxWorkLimit: 0 }, { gesturePhysOuter: 0 }]) {
  test('Отказ расчёта сохраняет только прямое воздействие · ' + JSON.stringify(cfg), () => {
    const { director, u, a, b, send, tick } = scene({ config: cfg });
    send('down', 1, 200, 137, 10);
    send('move', 1, 450, 137, 100);
    tick();
    checkWorld(u, a, 450, 200); checkWorld(u, b, 600, 200);
    const p = director.physicsProbe();
    assert.equal(p.rooms[0].complete, false);
    assert.ok(p.budget.left >= 0);
    tick(); tick();
    assert.deepEqual(director.physicsProbe(), p);
  });
}

test('Вложенный масштаб и движение двух независимых пар', () => {
  const s = scene({ config: noPads }), { u, r, send, tick } = s;
  const inner = body(u, ROOM, r, 410, 410, { w: 600, h: 160, scale: .5 });
  const a = card(s, inner, 0, 0, { scale: .5 });
  const b = card(s, inner, 60, 0, { pin: 1, scale: .5 });
  const c = card(s, inner, 220, 0, { scale: .5 });
  const d = card(s, inner, 280, 0, { pin: 1, scale: .5 });
  send('down', 1, 435, 410, 10);
  send('down', 2, 655, 410, 15);
  send('move', 1, 460, 410, 60);
  send('move', 2, 695, 410, 70);
  tick();
  checkWorld(u, a, 422.5, 410); checkWorld(u, b, 485, 410);
  checkWorld(u, c, 650, 410); checkWorld(u, d, 720, 410);
  assert.equal(u.get_target_size_w(a), 150);
  assert.equal(u.get_fact_size_w(c), 180);
});

test('Контакт на последнем проходе связывает тела до частичного возврата', () => {
  const w = boxes(5);
  w.role.set([3, 0, 0, 3, 0]);
  w.cx.set([0, 70, 180, 500, 585]);
  const r = BP.step(w, { innerMax: 1 });
  assert.equal(r.complete, true);
  assert.equal(r.merges, 1);
  assert.equal(r.checks, 2);
  assert.equal(BP.movementGroup(w, 1), BP.movementGroup(w, 2));
  assert.deepEqual([...w.cx], [0, 70, 180, 500, 600.0001]);
});

test('Нажатие внутри новой рамки во время внешнего жеста включает её в расчёт', () => {
  const s = scene({ config: noPads }), { u, r, send, tick, director } = s;
  const outer = card(s, r, 650, 400);
  const inner = body(u, ROOM, r, 800, 400);
  const child = card(s, inner, 0, 0);
  send('down', 1, 650, 365, 10);
  tick();
  const members = () => director.physicsProbe().rooms[0].bodies.map(b => b.i);
  assert.ok(!members().includes(inner));
  send('down', 2, 800, 400, 55);
  send('move', 1, 730, 365, 100);
  tick();
  assert.ok(members().includes(inner));
  checkWorld(u, outer, 730, 400);
  checkWorld(u, child, 800, 400);
  checkWorld(u, inner, 800, 400);
  assert.equal(director.physicsProbe().rooms[0].overlapping, 1);
});

test('Общий такт движка сохраняет проверенную смесь в целях и факте', () => {
  const s = scene(), { u, r, send, director, fullTick } = s;
  const starts = [65, 180, 295, 565, 685, 795];
  const cards = starts.map(x => card(s, r, x, 400, { pin: 1 }));
  for (const [k, x] of [[3, 600], [2, 260], [0, 100]]) {
    send('down', k, starts[k], 366, 10);
    send('move', k, x, 366, 60);
  }
  fullTick();
  const [report] = director.physicsProbe().rooms;
  assert.ok(report.complete);
  assert.equal(report.merges, 1);
  assert.equal(report.checks, 2);
  assert.equal(report.area, 4000);
  const traces = cards.map(i => report.bodies.find(b => b.i === i));
  assert.equal(traces[1].reverted, true);
  assert.equal(traces[4].group, traces[5].group);
  assert.notEqual(traces[1].group, traces[4].group);
  checkWorld(u, cards[1], 180, 400);
  assert.ok(traces[4].output[0] > 699.95 && traces[5].output[0] > 799.95);
  for (const { i, output } of traces) checkWorld(u, i, ...output);
});

for (const shared of [false, true]) test('Две ветви по очереди проверяются до корня · общий корень ' + shared, () => {
  const s = scene({ config: { ...noPads, gesturePhysOuter: 2 } }), { u, send, tick, director } = s;
  const roots = [160, 660].map(x => {
    const root = shared ? s.r : body(u, ROOM, -1, x, 430, { w: 440, h: 150 });
    const nested = body(u, ROOM, root, shared ? x : 0, shared ? 430 : 0, { w: 220, h: 100 });
    const a = card(s, nested, 0, 0), b = card(s, nested, 120, 0, { pin: 1 });
    if (!shared) card(s, root, 300, 0, { pin: 1 });
    return { x, a, b };
  });
  const served = new Set();
  for (const { a, x } of roots) send('down', a, x, 399, 10);
  for (let k = 0; k < 2; k++) {
    for (const { a, x } of roots) send('move', a, x + 40 + 10 * k, 399, 80 + k * 50);
    const it = director.stats.физИтераций;
    tick();
    assert.ok(director.stats.физИтераций - it <= 2);
    for (const { a, b, x } of roots) {
      checkWorld(u, a, x + 40 + 10 * k, 430);
      if (world(u, b)[0] > x + 139) served.add(b);
    }
  }
  assert.equal(served.size, 2);
});
