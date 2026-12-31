// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { AGENT, BP, G, ROOM, body, boxes, scoped, world } from './graph-fixture.mjs';
import { scene } from './graph-input-fixture.mjs';

// Снимаем состояние на входе в фазы, не подменяя их расчёты.
function watch(s) {
  const { engine, u, d, director } = s;
  const events = [], batches = [];
  engine.onPriorityChanged = (_, { i, reason }) => events.push([i, reason]);
  const stabilize = d.stabilize_nodes_targets_calculation;
  d.stabilize_nodes_targets_calculation = function (did) {
    batches.push({ current: u.get_priority_body(), extra: [...u._layoutPriority],
      hits: [s.a, s.b].map(i => u.is_layout_priority(i)), weights: [s.a, s.b].map(i => u.get_pin_effective_weight(i)),
      held: [...director.bodies.keys()], instant: u.instantList.filter(i => u.instant_get_node_place(i)) });
    return stabilize.call(this, did);
  };
  return { events, batches };
}

function pose(u, i) {
  return { goal: world(u, i), fact: world(u, i, G.math.KIND.FACT),
    velocity: [u.get_fact_vel_x(i), u.get_fact_vel_y(i)], w: u.get_target_size_w(i) };
}

function pair(s) {
  s.send('down', 1, 200, 137, 10);
  s.send('down', 2, 600, 137, 20);
  s.send('move', 1, 240, 137, 60);
  s.send('move', 2, 560, 137, 70);
}

for (const choice of ['last', 'third', 'none']) test('Общая перекладка и оба порядка up · ' + choice, () => {
  function run(order) {
    const s = scene(), { engine, u, a, b, send, fullTick, d, actions } = s;
    const c = body(u, AGENT, s.r, 400, 440, { pin: 1 });
    const { events, batches } = watch(s);
    pair(s);
    if (choice === 'third') engine.setPriority(c);
    if (choice === 'none') engine.setPriority(null);
    const selected = choice === 'third' ? c : choice === 'none' ? -1 : b;
    for (const id of order) send('up', id, id === 1 ? 240 : 560, 137, 90);
    assert.equal(d.aligner.nEvents, 0);
    fullTick();
    assert.equal(batches.length, 0);
    const before = [a, b].map(i => pose(u, i));
    fullTick();
    assert.deepEqual(batches, [{ current: selected, extra: [a, b], hits: [true, true], weights: [1001, 1001],
      held: [], instant: [] }]);
    assert.deepEqual(events, selected < 0 ? [] : [[selected, choice === 'third' ? 'host' : 'resize']]);
    assert.deepEqual(actions, []);
    assert.equal(u.get_priority_body(), selected);
    assert.equal(u.get_pin_effective_weight(a), 1);
    assert.equal(u.get_pin_effective_weight(b), selected === b ? 1001 : 1);
    assert.equal(u._returns.size, 0);
    const after = [a, b].map(i => pose(u, i));
    for (const [k, p] of after.entries()) {
      assert.deepEqual(p.goal, before[k].goal);
      assert.deepEqual(p.velocity, [0, 0]);
      assert.equal(p.w, before[k].w);
      assert.ok(p.fact.every((v, j) => Math.abs(v - before[k].fact[j]) < .001));
    }
    d.aligner.resized(a);
    fullTick();
    assert.deepEqual(batches[1].extra, []);
    return { before, after, events, batches };
  }
  assert.deepEqual(run([1, 2]), run([2, 1]));
});

test('Отпускание одного тела подтверждает размер сразу, сосед удерживается до общей передачи', () => {
  const s = scene(), { u, a, b, send, fullTick, actions, d } = s;
  const { batches } = watch(s);
  send('down', 1, 300, 200, 10);
  send('down', 2, 600, 137, 20);
  send('up', 1, 350, 200, 80);
  fullTick(); fullTick();
  assert.deepEqual(actions, [['resize', a]]);
  assert.ok(u.instant_get_node_place(a));
  assert.equal(d.aligner.nEvents, 0);
  assert.equal(s.director.bodyFor(a), null);
  assert.ok(s.director.bodyFor(b));
  send('move', 2, 400, 137, 130);
  fullTick();
  assert.ok(world(u, a)[0] < 225);
  send('up', 2, 400, 137, 150);
  fullTick(); fullTick();
  assert.deepEqual(batches.map(b => b.extra), [[a, b]]);
  assert.deepEqual(actions, [['resize', a]]);
  assert.equal(u.instantList.length, 0);
});

test('Повторный захват и отмена гасят только старое требование к укладке', () => {
  const s = scene(), { u, a, b, send, fullTick, actions } = s;
  const { batches } = watch(s);
  send('down', 1, 300, 200, 10);
  send('down', 2, 600, 137, 20);
  send('up', 1, 350, 200, 80);
  fullTick(); fullTick();
  assert.equal(u._returns.get(a).changed, true);
  send('down', 3, 350, 200, 110);
  assert.equal(u._returns.has(a), false);
  send('up', 1, 390, 200, 120);
  send('cancel', 3, 400, 200, 140);
  send('up', 2, 600, 137, 155);
  s.engine.setPriority(b);
  fullTick(); fullTick();
  assert.deepEqual(actions, [['resize', a], ['onNodeClick', b]]);
  assert.deepEqual(batches[0].extra, []);
  assert.equal(u.get_priority_body(), b);
  assert.equal(u._returns.size, 0);
});

test('Причина относится к итоговой команде, включая освобождение и замену индекса', () => {
  const s = scene(), { engine, u, a, b, send, tick } = s;
  const { events } = watch(s);
  engine.setPriority(b);
  send('down', 1, 300, 200, 30);
  send('up', 1, 320, 200, 40);
  tick(); tick();
  assert.deepEqual(events, [[a, 'resize']]);
  engine.setPriority(null);
  tick();
  assert.deepEqual(events.at(-1), [-1, 'host']);
  engine.setPriority(a);
  tick();
  engine.setPriority(b);
  u.free(b);
  assert.equal(u.alloc(), b);
  tick();
  assert.deepEqual(events.at(-1), [-1, 'death']);
  assert.equal(u.get_priority_body(), -1);
  engine.setPriority(b); tick();
  assert.deepEqual(events.at(-1), [b, 'host']);
});

test('При перекрытии повторный move и отказ в захвате не меняют порядок и выбор', () => {
  const s = scene(), { engine, u, a, b, send, tick, director } = s;
  send('down', 2, 600, 137, 10);
  send('down', 1, 200, 137, 20);
  send('move', 1, 400, 137, 60);
  send('move', 2, 400, 137, 80);
  engine.setPriority(b);
  tick();
  assert.equal(director.pick({ sx: 400, sy: 137 }).body, a);
  send('down', 3, 400, 137, 100);
  assert.equal(u.get_priority_body(), b);
  assert.equal(director.grabs.size, 2);
  send('up', 1, 400, 137, 135);
  tick(); tick();
  assert.equal(director.pick({ sx: 400, sy: 137 }).body, b);
});

for (const vertical of [false, true]) test('Край пачки и одна перестановка комнат · ' + vertical, () => {
  const s = scene({ config: { layoutOrientation: vertical ? 'v' : 'h' } }), { director, u, r } = s;
  const at = p => vertical ? [p, 0] : [0, p];
  const r1 = body(u, ROOM, -1, ...at(500)), r2 = body(u, ROOM, -1, ...at(1000));
  const card = (room, p) => body(u, AGENT, room, ...at(p));
  const a = card(r2, -700), b = card(r2, -1200), c = card(r1, -560);
  for (const group of [[a, c, b], [c, b, a]]) {
    u.set_root_order([r, r1, r2]);
    const v = u.rootOrderV;
    director._reorderRoots(group);
    assert.deepEqual(u.get_root_order(), [r2, r1, r]);
    assert.equal(u.rootOrderV, v + 1);
  }
});

test('Частичный flush расходует только свои завершения, без двойного веса и наследования', () => {
  const s = scene(), { u, a, b, d, r } = s;
  const r2 = body(u, ROOM, -1, 0, 900), c = body(u, AGENT, r2, 0, 0, { pin: 1 });
  u.set_priority_body(a); u.set_pin_weight(b, 0);
  for (const i of [a, b, c]) u._returns.set(i, { gen: u.gen[i], changed: true, queued: true });
  d.aligner.laid.islands.push(r);
  d._takeReturns();
  assert.deepEqual([...u._layoutPriority], [a, b]);
  assert.equal(u.get_pin_effective_weight(a), 1001);
  assert.equal(u.get_pin_effective_weight(b), 0);
  assert.equal(u.is_priority(b), false);
  assert.equal(u.is_layout_priority(c), false);
  assert.ok(u._returns.has(c));
  u.free(c); assert.equal(u.alloc(), c);
  assert.equal(u._returns.size, 0);
  d.clear();
  assert.equal(u._layoutPriority.size, 0);
  assert.equal(u.get_priority_body(), -1);
});

for (const stabAvg of G.Stabilizer.avgNames()) for (const stabEnabled of [true, false]) {
  test('Автопины и стравливание после возврата · ' + stabAvg + ' · ' + stabEnabled, () => {
    const s = scene({ config: { stabEnabled, stabAvg, directorAutoPins: true, directorNewbornGraceSec: 0,
      priorityRelaxDivisor: 10, relaxPanRate: .1 } });
    const { u, a, b, director, camera, fullTick, send } = s;
    const { batches } = watch(s);
    pair(s);
    send('up', 1, 240, 137, 100);
    send('up', 2, 560, 137, 101);
    fullTick(); fullTick();
    assert.deepEqual(batches[0].weights, [1001, 1001]);
    assert.deepEqual([a, b].map(i => u.get_pin_weight(i)), [1, 1]);
    camera.pan(10, 0);
    director.tick(1 / 60);
    const rate = i => -Math.log1p(-u.get_relax_request(i));
    assert.ok(Math.abs(rate(a) / rate(b) - 10) < .001);
    assert.deepEqual([a, b].map(i => u.get_pin_effective_weight(i)), [1, 1001]);
  });
}

test('Веса корней учитывают несколько правок в одной комнате только один раз', () => {
  const { u, d, r, a, b } = scene();
  const r2 = body(u, ROOM, -1, 100, 800), r3 = body(u, ROOM, -1, 200, 1500);
  const c = body(u, AGENT, r3, 0, 0);
  u.set_priority_body(a);
  u._layoutPriority.add(a); u._layoutPriority.add(b); u._layoutPriority.add(c);
  scoped(u, 'targets', () => {
    d.restack_roots_after_reframe_calculation(true);
    assert.equal(d._stackOffset[0], 100);
    u._layoutPriority.clear();
    d.restack_roots_after_reframe_calculation(true, true);
    assert.equal(d._stackOffset[0], 100);
    d.restack_roots_after_reframe_calculation(true);
    assert.equal(d._stackOffset[0], 0);
    u.cfg.rootStackFloating = false;
    u.set_priority_body(c);
    d.restack_roots_after_reframe_calculation(true);
    assert.deepEqual(d._stackOffset, [0, 0]);
  });
  assert.equal(u.get_priority_body(), c);
  assert.deepEqual(d.rootRoomsOrdered(), [r, r2, r3]);
});

test('Общий приоритет ведомых не обходит запрет разделения', () => {
  const { u, a, b } = scene({ config: { boxDrivenPairSplit: false } });
  u.set_priority_body(b);
  u._layoutPriority.add(a);
  const w = boxes(2);
  w.cx.set([0, 80]); w.tx.set(w.cx); w.role.fill(1);
  w.prio.set([a, b].map(i => Number(u.is_layout_priority(i))));
  const r = BP.step(w, { drivenPairSplit: u.cfg.boxDrivenPairSplit });
  assert.equal(r.overlapping, 1);
  assert.deepEqual([...w.cx], [0, 80]);
  assert.equal(u.is_priority(a), false);
  assert.equal(u.is_priority(b), true);
});

test('Несовместимые захваты после отпускания расходятся до допустимого зазора', () => {
  const s = scene(), { a, b, u, send, fullTick } = s;
  const { batches } = watch(s);
  send('down', 1, 200, 137, 10); send('down', 2, 600, 137, 20);
  send('up', 1, 360, 137, 90); send('up', 2, 440, 137, 100);
  fullTick();
  assert.deepEqual([a, b].map(i => world(u, i)[0]), [360, 440]);
  fullTick();
  assert.deepEqual(batches[0].hits, [true, true]);
  assert.ok(world(u, b)[0] - world(u, a)[0] >= 200 - G.Boxes.TOL);
  assert.equal(u.get_priority_body(), b);
});

test('Переход фокуса, колесо и перелёт сохраняют собственную причину до и после up', () => {
  const s = scene(), { u, r, input, engine, send, tick } = s;
  const { events } = watch(s);
  const c = body(u, AGENT, r, 900, 400, { pin: 1 });
  pair(s);
  input._setFocusBody(c);
  tick();
  input._touchPriority(s.a);
  tick();
  engine.flyTo([c], 0);
  tick();
  send('up', 1, 240, 137, 130); send('up', 2, 560, 137, 150);
  tick(); tick();
  assert.deepEqual(events, [[c, 'pointer'], [s.a, 'wheel'], [c, 'fly']]);
  assert.deepEqual(s.director.focusBodies.get(null), { i: c, gen: u.gen[c] });
  assert.equal(u.get_priority_body(), c);
});

test('Перенос во время анимации размера не порождает resize', () => {
  const { u, a, send, tick, actions } = scene();
  scoped(u, 'fact', () => u.set_fact_size(a, 180, 160));
  send('down', 1, 200, 137, 10);
  send('up', 1, 240, 137, 60);
  tick(); tick();
  assert.equal(u.get_fact_size_w(a), 180);
  assert.deepEqual(actions, []);
});

test('Перемотка снимает ожидание передачи соседа, захваты и подъём карточек', () => {
  const { u, a, engine, director, send, fullTick } = scene();
  send('down', 1, 300, 200, 10); send('down', 2, 600, 137, 20);
  send('up', 1, 340, 200, 70);
  fullTick(); fullTick();
  assert.ok(u._returns.has(a));
  engine.setScrubbing(true);
  assert.equal(u._returns.size + director.bodies.size + u._raised.length, 0);
  assert.equal(u.instant_get_node_place(a), null);
  engine.setScrubbing(false);
  fullTick();
  assert.equal(u._layoutPriority.size, 0);
});

test('Четыре края и перенос дают два вклада и одно уведомление размера', () => {
  const s = scene(), { u, a, b, send, actions, fullTick, director } = s;
  const { batches } = watch(s);
  for (const [k, x, y] of [[1, 100, 200], [2, 300, 200], [3, 200, 120], [4, 200, 280], [5, 600, 137]])
    send('down', k, x, y, 10 * k);
  assert.equal(director.bodyFor(a).grabs.size, 4);
  send('up', 1, 80, 200, 90); send('up', 2, 330, 200, 100); send('up', 3, 200, 100, 110);
  fullTick();
  assert.equal(director.bodyFor(a).grabs.size, 1);
  assert.deepEqual(actions, []);
  send('up', 4, 200, 300, 140); send('up', 5, 640, 137, 150);
  fullTick(); fullTick();
  assert.deepEqual(actions, [['resize', a]]);
  assert.deepEqual(batches[0].extra, [a, b]);
  assert.deepEqual(batches[0].weights, [1001, 1001]);
  assert.equal(u.get_priority_body(), b);
});
