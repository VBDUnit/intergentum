// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { G, BP, boxes, held, stabilize, pull, relax, world, AGENT, GUI, ROOM, TOOL, body, universe, scoped } from './graph-fixture.mjs';

for (const offset of [25, 75]) test('Удержание узелков, полуинтервал ' + offset, () => {
  const { u, pins, kids } = held(offset);
  stabilize(u);
  const x = kids.map(i => world(u, i)[0]);
  assert.deepEqual(pins.map(i => world(u, i)[0]), [400 - offset, 400 + offset]);
  assert.ok(x[1] - x[0] >= 100 - BP.TOL, String(x));
  if (offset > 50) assert.deepEqual(x, [325, 475]);
});

test('Откат сохраняет соответствующие ящикам точки тяги', () => {
  const b = boxes(4);
  b.cx.set([0, 50, 1000, 1000]); b.tx.set(b.cx);
  b.role.set([1, 1, 3, 3]);
  const r = BP.step(b, { settleOnSplit: true });
  assert.equal(r.rolled, 'весь мир');
  assert.deepEqual([...b.cx], [0, 50, 1000, 1000]);
  assert.deepEqual(b.tx, b.cx);
  const e = BP.step(b, { emergency: true });
  assert.ok(e.complete && e.overlapping === 1);
  assert.equal(BP.overlapArea(b, 0, 1), 0);
  assert.equal(b.cx[2], 1000); assert.equal(b.cx[3], 1000);
  b.n--;
  assert.equal(BP.step(b).overlapping, 0);
});

test('Большая коробка не вытесняет последние два тела из сетки', () => {
  const b = boxes(512, .5);
  b.ex[0] = b.ey[0] = b.cx[0] = 5000; b.cy.fill(5000);
  for (let i = 1; i < b.n; i++) b.cx[i] = 11000 + 2 * i;
  b.cx[511] = b.cx[510];
  const r = BP.step(b);
  assert.equal(r.overlapping, 0);
  assert.ok(BP.overlapArea(b, 510, 511) <= BP.TOL);
});

for (const count of [1, 15, 16, 17, 32, 100, 1000]) test('Независимая тяга, запросов ' + count, () => {
  for (const same of [true, false]) {
    const { u, a, b, free } = pull(count, {}, same);
    relax(u);
    assert.equal(u.stats.relax.ведомых, count);
    assert.equal(world(u, b)[0], 501);
    const gap = world(u, b)[0] - world(u, a)[0] - 100;
    assert.ok(gap >= -BP.TOL, 'зазор ' + gap);
    for (let j = 0; j < count - 1; j++) assert.ok(Math.abs(u.get_target_slot_x(free[j]) - (200 * j + 200 / 60)) <= .01);
    assert.equal(u.relaxList.length, 0);
  }
});

test('Прямое удержание и разделение контакта после отпускания', () => {
  for (const [prio, expected] of [[[1, 0], [0, 100]], [[0, 1], [-20, 80]], [[1, 1], [-10, 90]]]) {
    const b = boxes(2);
    b.cx.set([0, 80]); b.tx.set(b.cx); b.role.fill(3); b.prio.set(prio);
    BP.step(b, { drivenPairSplit: true, stuckPushesDriven: true });
    assert.deepEqual([...b.cx], [0, 80]);
    b.role.fill(1);
    BP.step(b, { drivenPairSplit: true, stuckPushesDriven: true });
    for (const k of [0, 1]) assert.ok(Math.abs(b.cx[k] - expected[k]) <= .001, String(b.cx));
  }
});

test('Первая стабилизация комнаты с тремя пинами и одним текущим выбором', () => {
  for (const [pin, choice, dx] of [[1, 0, 40], [1, 1, -40], [1001, -1, 0], [0, 0, 0]]) {
    const u = universe({ stabAvg: 'median', pinPriorityWeight: 1000 });
    const r = body(u, ROOM, -1, 0, 0, { w: 1200, h: 650 });
    const a = body(u, GUI, r, 200, 200, { pin, fx: 240 });
    const c = body(u, AGENT, r, 620, 200, { pin, fx: 580 });
    body(u, AGENT, r, 400, 400, { pin: 1 });
    const selected = [a, c][choice] ?? -1;
    u.set_priority_body(selected);
    scoped(u, 'targets', () => new G.Stabilizer(u).tick());
    assert.equal(u.get_target_anchor_x(r), dx);
    assert.equal(u.get_priority_body(), selected);
    if (!pin) assert.equal(u.get_pin_effective_weight(a), 0);
  }
});

function physical(u) {
  return G.PhysProbes.overlaps(u, { physical: true }).площадь;
}

test('Смешанный затор, аварийный резерв и чистый результат при росте D', () => {
  for (const walls of [false, true]) {
    const u = universe(), r = body(u, ROOM, -1, 0, 0, { w: 2400 });
    for (const x of [0, 50]) body(u, AGENT, r, x, 0, { pin: 1 });
    if (walls) for (let k = 0; k < 2; k++) {
      const i = body(u, AGENT, r, 1000, 0);
      u.instant_set_node_place(i, 1000, 0, 100, 100);
    }
    stabilize(u);
    const s = u.stats.stab2;
    assert.equal(s.площадьДо, walls ? 15000 : 5000);
    assert.equal(s.площадьПосле, walls ? 10000 : 0);
    assert.equal(physical(u), s.площадьПосле);
    assert.ok(s.мераПосле > s.мераДо);
    assert.ok(s.аварийных <= 16 && s.шаговФинал <= 64 && s.внешних <= 320);
    if (walls) assert.ok(s.аварийных && s.откатов && s.причина !== 'clear');
  }
});

test('64 совпадающих карточки, выход при остатке и при нехватке бюджета', () => {
  for (const budget of [1800, 1048576]) {
    const u = universe({ boxWorkLimit: budget }), r = body(u, ROOM, -1, 0, 0);
    for (let i = 0; i < 64; i++) body(u, AGENT, r, 110, 110);
    const initial = physical(u);
    assert.equal(initial, 2016 * 10000);
    stabilize(u);
    const s = u.stats.stab2;
    assert.ok(s.посещений <= budget && s.остаток >= 0);
    assert.ok(s.аварийных <= 16 && s.шаговФинал <= 64 && s.внешних <= 320);
    if (budget === 1800) {
      assert.equal(s.причина, 'budget');
      assert.equal(s.проверено, false);
      assert.equal(physical(u), initial);
    } else {
      assert.ok(s.проверено && s.площадьПосле < initial);
      assert.ok(Math.abs(s.площадьПосле - physical(u)) < 1e-5);
      if (s.площадьПосле) assert.ok(!['clear', 'ideal', 'quiet'].includes(s.причина));
    }
  }
});

test('Записано только проверенное положение, в том числе при нулевом бюджете', () => {
  for (const cap of [0, 1, 100, 160, 300, 450, 700, 1600]) {
    const { u } = held();
    u.cfg.boxWorkLimit = cap;
    stabilize(u);
    const s = u.stats.stab2;
    assert.equal(physical(u), 0);
    assert.ok(s.посещений <= cap && s.остаток >= 0);
    if (cap < 10) {
      assert.equal(s.записей, 0);
      assert.equal(s.причина, 'budget');
      assert.equal(s.площадьПосле, null);
      assert.equal(s.проверено, false);
    }
  }
});

test('Морф и размер физического тела, узелок пропускает своего потомка', () => {
  const u = universe(), r = body(u, ROOM, -1, -705100, 23100);
  const a = body(u, TOOL, r, 0, 0, { bead: true });
  body(u, AGENT, a, 0, 0);
  scoped(u, 'targets', () => {
    u.set_target_size(a, 2, 2);
    u.set_target_box(a, 180, 90);
    u.set_target_morph(a, .499);
  });
  assert.equal(physical(u), 0);
  scoped(u, 'targets', () => u.set_target_morph(a, .5));
  assert.equal(physical(u), 9000);
  u.flags[a] |= G.Universe.F_FLOAT;
  assert.equal(physical(u), 0);
  u.flags[a] &= ~G.Universe.F_FLOAT;
  stabilize(u);
  assert.equal(physical(u), 0);
  assert.equal(u.stats.stab2.площадьДо, 9000);
});

test('Активная вложенная рамка, несимметричный рост, сосед и отрыв', () => {
  for (const layoutOrientation of ['v', 'h']) for (const anchored of [false, true]) {
    const u = universe({ layoutOrientation });
    const d = new G.Demiurge(u);
    const r = body(u, ROOM, -1, 1024, -960, { w: 900, h: 800 });
    const p = body(u, GUI, r, 100, 50);
    const room = body(u, ROOM, p, 0, 300, { w: 60, h: 100 });
    const inner = body(u, AGENT, room, 200, 30, { scale: .5, w: 120, h: 100 });
    const neighbour = body(u, AGENT, p, 210, 330, { w: 100 });
    const before = world(u, inner);
    if (anchored) d.setDetached(inner, true);
    scoped(u, 'targets', () => {
      d._detRestore(true);
      G.PhysStab2.tick(u);
      d.reframe_rooms_after_stab_calculation(true);
      d._detSave(true);
    });
    if (anchored) assert.deepEqual(world(u, inner), before);
    assert.equal(physical(u), 0, 'neighbour ' + world(u, neighbour));
    const a = [], b = [];
    assert.ok(G.PhysProbes.targetRect(u, room, a, true));
    assert.ok(G.PhysProbes.targetRect(u, inner, b, true));
    assert.ok(a[0] <= b[0] && a[1] <= b[1] && a[2] >= b[2] && a[3] >= b[3]);
  }
});

test('Движение двух узелков не удваивается, пин ниже них сохраняет место', () => {
  for (const pinned of [false, true]) {
    const u = universe(), r = body(u, ROOM, -1, 40, 30);
    const a = body(u, TOOL, r, 50, 0, { bead: true, lx: 70 });
    const b = body(u, TOOL, a, 50, 0, { bead: true, lx: 60 });
    const c = body(u, AGENT, b, 0, 200, { pin: +pinned });
    const nested = body(u, AGENT, c, 0, 200);
    for (const i of [a, b]) u.set_relax_request(i, .1);
    relax(u);
    assert.equal(world(u, a)[0], 92);
    assert.ok(Math.abs(world(u, b)[0] - (143)) < 1e-5);
    assert.ok(Math.abs(world(u, c)[0] - (pinned ? 140 : 143)) < 1e-5);
    assert.ok(Math.abs(world(u, nested)[0] - (pinned ? 140 : 143)) < 1e-5);
    assert.equal(physical(u), 0);
    relax(u);
    assert.equal(u.stats.relax.записей, 0); assert.equal(u.stats.relax.сеток, 0);
  }
});

test('Смена порога и двухэтапный откат А → Б → В без остановки свободной группы', () => {
  for (const limit of [2, 16, 17]) {
    for (const count of [limit - 1, limit, limit + 1, limit, limit + 1, limit]) {
      const { u, free } = pull(count, { relaxPhysicsMaxDriven: limit }, true);
      relax(u);
      assert.equal(u.stats.relax.режим, count <= limit ? 'physics' : 'bulk');
      assert.equal(physical(u), 0);
      if (count > 1) assert.ok(u.get_target_slot_x(free[0]) > 0);
    }
  }
  const u = universe({ relaxPhysicsMaxDriven: 1 }), r = body(u, ROOM, -1, 0, 0);
  for (const y of [0, 200]) {
    for (const x of [0, 101]) {
      const a = body(u, AGENT, r, x, y, { lx: x + 20 });
      u.set_relax_request(a, .1);
    }
    body(u, AGENT, r, 202, y, { pin: 1 });
  }
  const free = body(u, AGENT, r, 1000, 0, { lx: 1020 });
  u.set_relax_request(free, .1);
  relax(u);
  assert.equal(physical(u), 0);
  assert.equal(world(u, free)[0], 1002);
  assert.equal(u.stats.relax.отложено, 4);
  assert.equal(u.stats.relax.внешних, 0);
  assert.equal(u.stats.relax.проверок, 3);
});

test('Общий лимит между комнатами, повторное предъявление без накопления старого движения', () => {
  const u = universe({ relaxPhysicsMaxDriven: 0, boxWorkLimit: 23 });
  const a = [];
  for (let k = 0; k < 5; k++) {
    const r = body(u, ROOM, -1, 0, k * 500, { w: 400, h: 400 });
    a.push(body(u, AGENT, r, 0, 0, { lx: 25 }));
  }
  for (let k = 0; k < 5; k++) {
    for (const i of a) u.set_relax_request(i, .1);
    relax(u);
    assert.equal(u.stats.relax.записей, 1);
    assert.equal(u.stats.relax.причина, 'budget');
    assert.equal(u.relaxList.length, 0);
  }
  assert.deepEqual(a.map(i => world(u, i)[0]), Array(5).fill(2.5));
});

test('Два мира, повторный расчёт без выделения новых лент, нет пробных записей', () => {
  const x = held(), y = held(85);
  stabilize(x.u); stabilize(y.u);
  const w = x.u._stabWorld, l = w.level;
  const live = [w.cx, l.cx, l._grid.pool, l._pairs];
  const initial = x.kids.map(i => world(x.u, i));
  assert.notEqual(w.cx, y.u._stabWorld.cx);
  for (let j = 0; j < 20; j++) stabilize(x.u);
  assert.deepEqual(initial, x.kids.map(i => world(x.u, i)));
  assert.equal(x.u.stats.stab2.записей, 0);
  for (const [k, t] of [w.cx, l.cx, l._grid.pool, l._pairs].entries()) assert.equal(t, live[k]);
});

test('Две неподвижные стены не тормозят далёкую тягу в той же комнате', () => {
  for (const limit of [0, 16]) {
    const u = universe({ relaxPhysicsMaxDriven: limit });
    const room = body(u, ROOM, -1, 0, 0);
    for (let k = 0; k < 2; k++) body(u, AGENT, room, 20, 0, { pin: 1 });
    const free = body(u, AGENT, room, 500, 300, { lx: 600 });
    u.set_relax_request(free, .02);
    relax(u);
    assert.equal(physical(u), 10000);
    assert.equal(world(u, free)[0], 502);
    assert.equal(u.stats.relax.причина, 'residual');
  }
});

test('Компенсация пинов и собственный запрос потомка при движении родителя', () => {
  for (const limit of [0, 16]) {
    const u = universe({ relaxPhysicsMaxDriven: limit });
    const r = body(u, ROOM, -1, 100000, -10000);
    const a = body(u, AGENT, r, 100, 100, { lx: 120 });
    const b = body(u, AGENT, a, 300, 0, { pin: 1, lx: 330 });
    const locked = body(u, AGENT, b, 0, 200, { pin: 1 });
    const c = body(u, AGENT, locked, 0, 200);
    for (const i of [a, b]) u.set_relax_request(i, .1);
    relax(u);
    assert.equal(world(u, a)[0], 100102);
    assert.equal(world(u, b)[0], 100405);
    assert.equal(world(u, c)[0], 100400);
    assert.equal(physical(u), 0);
  }
});

test('Глубокая цепочка, якорь и общий путь координат', () => {
  const u = universe(), r = body(u, ROOM, -1, 3700, 85);
  let p = r;
  for (let k = 0; k < 350; k++) p = body(u, TOOL, p, 2, 1, { bead: true });
  const a = body(u, AGENT, p, 0, 0, { lx: 20 });
  assert.deepEqual(world(u, a), [4400, 435]);
  stabilize(u);
  assert.equal(u.stats.stab2.максГлубина, 351);
  u.set_relax_request(a, .1);
  relax(u);
  assert.ok(Math.abs(world(u, a)[0] - 4402) < 1e-5);
});

test('Невыполнимый объём работы не мешает малой комнате, смена поколения сбрасывает очередь', () => {
  const u = universe({ boxWorkLimit: 80, relaxPhysicsMaxDriven: 0 });
  const d = new G.Demiurge(u);
  const a = body(u, ROOM, -1, 0, 0);
  const x = body(u, AGENT, a, 0, 0, { lx: 20 });
  for (let i = 1; i < 10; i++) body(u, AGENT, a, i * 120, 0);
  const b = body(u, ROOM, -1, 0, 500);
  const y = body(u, AGENT, b, 0, 0, { lx: 20 });
  for (const i of [x, y]) u.set_relax_request(i, .1);
  relax(u);
  assert.equal(world(u, x)[0], 0);
  assert.ok(world(u, y)[0] > 1);
  assert.ok(u.relaxCursor >= 0);
  d.clear();
  assert.equal(u.relaxCursor, -1);
  stabilize(u);
  assert.equal(u.stats.stab2.тел, 0);
  const r = body(u, ROOM, -1, 0, 0);
  const z = body(u, AGENT, r, 0, 0);
  assert.equal(z, x);
  assert.equal(relax(u), 0);
});
