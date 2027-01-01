// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { AGENT, ROOM, G, body, universe, scoped } from './graph-fixture.mjs';

function step(u, dt = 1 / 60, dtFade) {
  return scoped(u, 'fact', () => u.animate_fact_to_targets_calculation(dt, dtFade));
}

test('Рамка получает вклад вложенных комнат до расчёта родителя, в том числе после повторного занятия слота', () => {
  const u = universe({layoutOrientation: 'h', frameL: 0, frameT: 0, frameR: 0, frameB: 0, enableAnimations: false}, 4);
  const d = new G.Demiurge(u);
  const order = [], project = d.projectFactFrame;
  d.projectFactFrame = function (r, ...args) {
    order.push(r);
    return project.call(this, r, ...args);
  };
  function update(expected) {
    order.length = 0;
    scoped(u, 'fact', () => d.updateFactFrames(1 / 60));
    assert.deepEqual(order, expected);
    assert.equal(d._frameMoving, 0);
  }
  const slot = body(u, AGENT, -1, 0, 0);
  const root = body(u, ROOM, -1, 0, 0);
  u.free(slot);
  const left = body(u, ROOM, root, 40, 50);
  const right = body(u, ROOM, root, 300, 30);
  assert.equal(left, slot);
  update([left, right, root]);
  const nested = body(u, ROOM, left, 10, 10);
  const leaf = body(u, AGENT, nested, 50, 50);
  body(u, AGENT, right, 30, 30, {w: 60, h: 60});
  body(u, AGENT, root, -800, -800, {bead: true});
  const floating = body(u, AGENT, root, 900, 900);
  u.flags[floating] |= G.Universe.F_FLOAT;
  update([nested, left, right, root]);
  assert.deepEqual([u.get_fact_frame_lx(root), u.get_fact_frame_ly(root),
    u.get_fact_frame_w(root), u.get_fact_frame_h(root)], [50, 30, 310, 130]);
  const version = u.matGen[root];
  update([nested, left, right, root]);
  assert.equal(u.matGen[root], version);
  u.free(leaf);
  u.free(nested);
  update([left, right, root]);
  assert.equal(u.get_fact_frame_w(left), 0);
  const other = body(u, ROOM, -1, 0, 0);
  assert.equal(other, nested);
  update([left, right, root, other]);
});

test('Покой пружины сохраняется до записи входа, последний сдвиг родителя доходит до потомков', () => {
  const u = universe({snapEps: 0.05});
  const room = body(u, ROOM, -1, 200, 300);
  const a = body(u, AGENT, room, 10, 0);
  const b = body(u, AGENT, a, 20, 0);
  const c = body(u, AGENT, b, 30, 0);
  const other = body(u, AGENT, room, 50, 0);
  const slot = u.get_target_slot_x, reads = [];
  u.get_target_slot_x = function (i) { reads.push(i); return slot.call(this, i); };
  function advance(expected) {
    reads.length = 0;
    assert.equal(step(u), true);
    assert.deepEqual(reads, expected);
  }
  assert.equal(step(u), true);
  advance([]);
  scoped(u, 'targets', () => u.set_target_slot(a, 10.03125, 0));
  advance([a, b, c]);
  assert.equal(u.get_fact_pos_x(c), 60.03125);
  advance([]);
  scoped(u, 'targets', () => u.set_target_anchor(room, 200.03125, 300));
  advance([]);  // перенос комнаты не меняет локальные позиции
  assert.equal(u.get_fact_pos_x(room), 200.03125);
  scoped(u, 'fact', () => u.set_fact_pos(other, 50.015625, 0));
  advance([other]);
  assert.equal(u.get_fact_pos_x(other), 50);
  scoped(u, 'fact', () => u.set_fact_world_vel(other, 5, 0));
  advance([other]);
  assert.equal(u.get_fact_world_vel_x(other), 0);
  scoped(u, 'fact', () => u.set_fact_vel(b, 10, 0));
  assert.equal(step(u), false);
  assert.ok(u.get_fact_pos_x(b) > 30.03125);
  assert.ok(u.get_fact_pos_x(c) > 60.03125);
});

test('После покоя ребёнок следует за пином родителя на следующем такте, за локальным сдвигом сразу', () => {
  const u = universe();
  const a = body(u, AGENT, -1, 100, 10);
  const b = body(u, AGENT, a, 20, 10);
  for (let k = 0; k < 3; k++) step(u);
  u.set_pin_weight(a, 1);
  scoped(u, 'targets', () => u.set_target_anchor(a, 100.03125, 10));
  step(u);
  assert.equal(u.get_fact_pos_x(a), 100.03125);
  assert.equal(u.get_fact_pos_x(b), 120);  // мировой проход после локального
  step(u);
  assert.equal(u.get_fact_pos_x(b), 120.03125);
  u.set_pin_weight(a, 0);
  for (let k = 0; k < 3; k++) step(u);
  scoped(u, 'targets', () => u.set_target_anchor(a, 100.0625, 10));
  scoped(u, 'fact', () => u.set_fact_pos(a, 100.0625, 10));
  step(u);
  assert.equal(u.get_fact_pos_x(b), 120.0625);
  u.cfg.enableAnimations = false;
  scoped(u, 'targets', () => u.set_target_anchor(a, 500, 60));
  step(u);
  assert.deepEqual([u.get_fact_pos_x(b), u.get_fact_pos_y(b)], [520, 70]);
});

test('Охват нод пересчитывается только в изменившейся комнате, в том числе при уменьшении', () => {
  const u = universe({layoutOrientation: 'h', frameL: 0, frameT: 0, frameR: 0, frameB: 0, enableAnimations: false}, 4);
  const d = new G.Demiurge(u);
  const r = body(u, ROOM, -1, 0, 0);
  const a = body(u, AGENT, r, 0, 0);
  const edge = body(u, AGENT, r, 300, 0);
  const s = body(u, ROOM, -1, 500, 0);
  const neighbor = body(u, AGENT, s, 100, 50);
  const size = u.get_fact_size_w, reads = [];
  u.get_fact_size_w = function (i) { reads.push(i); return size.call(this, i); };
  function check(w, expected) {
    reads.length = 0;
    scoped(u, 'fact', () => d.updateFactFrames(1 / 60));
    assert.deepEqual(reads, expected);
    assert.equal(u.get_fact_frame_w(r), w);
    assert.equal(u.get_fact_frame_w(s), 100);
  }
  check(400, [a, edge, neighbor]);
  check(400, []);
  scoped(u, 'fact', () => u.set_fact_pos(edge, 200, 0));
  check(300, [a, edge]);
  scoped(u, 'fact', () => u.set_fact_size(edge, 40, 100));
  check(270, [a, edge]);
  scoped(u, 'targets', () => u.set_target_morph(edge, 0));
  check(100, [a]);
  scoped(u, 'targets', () => u.set_target_morph(edge, 1));
  check(270, [a, edge]);
  // Намерение временно меняет участие в укладке при прежней цели формы.
  for (const kind of [3, 5]) {
    u.setIntent(edge, kind);
    d._memDirty(edge);
    scoped(u, 'targets', () => d._resolveMembership());
    check(kind === 3 ? 100 : 270, kind === 3 ? [a] : [a, edge]);
  }
  u.free(edge);
  check(100, [a, neighbor]);
  assert.equal(body(u, AGENT, s, 100, 50), edge);
  check(100, [a, edge, neighbor]);
});

test('Новая рамка вложенной комнаты замещает старый вклад в родителя при сжатии', () => {
  const u = universe({layoutOrientation: 'h', frameL: 0, frameT: 0, frameR: 0, frameB: 0, roomFrameRate: 6});
  const d = new G.Demiurge(u);
  const root = body(u, ROOM, -1, 0, 0);
  body(u, AGENT, root, 0, 0);
  const child = body(u, ROOM, root, 300, 0);
  const a = body(u, AGENT, child, 0, 0, {w: 200});
  const update = () => scoped(u, 'fact', () => d.updateFactFrames(1 / 60));
  update();
  assert.equal(u.get_fact_frame_w(root), 450);
  scoped(u, 'fact', () => u.set_fact_size(a, 100, 100));
  update();
  assert.ok(d._frameMoving > 0);
  for (let k = 0; k < 180; k++) update();
  assert.equal(d._frameMoving, 0);
  assert.equal(u.get_fact_frame_w(child), 100);
  assert.equal(u.get_fact_frame_w(root), 400);
});

test('В покое нет повторных записей положения и вида, при ресайзе обе оси записываются вместе', () => {
  const u = universe({rateSize: 2, rateSizeBack: 4});
  const room = body(u, ROOM, -1, 0, 0);
  const a = body(u, AGENT, room, 200, 200);
  assert.equal(step(u), true);
  const writes = [];
  for (const name of ['set_fact_pos', 'set_fact_vel', 'set_fact_world_vel', 'set_fact_morph', 'set_fact_size', 'set_fact_opacity', 'set_fact_glow']) {
    const set = u[name];
    u[name] = function (...args) { writes.push([name, ...args]); set.call(this, ...args); };
  }
  assert.equal(step(u), true);
  assert.deepEqual(writes, []);
  scoped(u, 'targets', () => u.set_target_size(a, 180, 40));
  assert.equal(step(u, 1 / 8), false);
  assert.deepEqual(writes, [['set_fact_size', a, 120, 70]]);
  assert.equal(u.relaxCount, 1);
  assert.deepEqual([...u.dirty.subarray(0, u.dirtyN)], [room, a]);
});

test('После доезда вида проверяются только изменённые тела, в том числе при записи факта', () => {
  const u = universe({enableAnimations: false}, 2);
  const a = body(u, AGENT, -1, 0, 0);
  const b = body(u, AGENT, -1, 100, 0);
  const reads = [], glow = u.get_target_glow;
  u.get_target_glow = function (i) { reads.push(i); return glow.call(this, i); };
  function advance(expected) {
    reads.length = 0;
    assert.equal(step(u), true);
    assert.deepEqual(reads, expected);
  }
  advance([a, b]);
  advance([]);
  for (const [channel, next, read] of [
    ['size', [145, 85], 'size_h'], ['glow', [0.75], 'glow'], ['opacity', [0.5], 'opacity'], ['morph', [0.25], 'morph']
  ]) {
    scoped(u, 'targets', () => u['set_target_' + channel](a, ...next));
    advance([a]);
    assert.equal(u['get_fact_' + read](a), next.at(-1));
    advance([]);
    scoped(u, 'fact', () => u['set_fact_' + channel](b, ...next));
    advance([b]);
    assert.equal(u['get_fact_' + read](b), u['get_target_' + read](b));
    advance([]);
  }
  scoped(u, 'targets', () => u.set_target_size(a, 180, 90));
  const c = body(u, AGENT, -1, 200, 0);
  advance([a, c]);
  assert.equal(u.get_fact_size_w(a), 180);
  u.free(a);
  advance([]);
  const again = body(u, AGENT, -1, 20, 0);
  assert.equal(again, a);
  advance([again]);
  advance([]);
});

test('Доезд определяется после округления размера в Float32, одинаковая позиция не гасит импульс', () => {
  const u = universe({rateSize: 6});
  const a = body(u, AGENT, -1, 100, 120, {w: 10000000});
  scoped(u, 'targets', () => u.set_target_size(a, 10000001, 100));
  assert.equal(step(u, 1 / 8), true);
  assert.equal(u.get_fact_size_w(a), 10000001);
  assert.equal(u.relaxCount, 0);
  scoped(u, 'fact', () => u.set_fact_vel(a, 100, 0));
  assert.equal(step(u), false);
  assert.equal(u.activeCount, 1);
  assert.ok(u.get_fact_pos_x(a) > 100);
});

test('Снимок пинов предшествует движению комнаты, смена пина гасит только прежнюю скорость', () => {
  const u = universe({springOmega: 8}, 2);
  const room = body(u, ROOM, -1, 100, 300);
  const a = body(u, AGENT, room, 20, 50, {pin: 1});
  const b = body(u, AGENT, room, 50, 20, {pin: 1});
  scoped(u, 'targets', () => u.set_target_anchor(room, 200, 300));
  scoped(u, 'fact', () => {
    u.set_fact_vel(a, 1000, -0);
    u.set_fact_world_vel(a, 10, 0);
    u.set_fact_vel(b, -0, -10);
  });
  const snapshots = [], save = u.set_fact_pin_snap;
  u.set_fact_pin_snap = function (...args) { snapshots.push(args); save.call(this, ...args); };
  assert.equal(step(u, 1 / 32), false);
  assert.deepEqual(snapshots, [[a, 120, 350], [b, 150, 320]]);
  assert.ok(u.get_fact_pos_x(room) > 100);
  assert.deepEqual([u.get_fact_vel_x(a), u.get_fact_vel_y(a), u.get_fact_vel_x(b), u.get_fact_vel_y(b)], [0, 0, 0, 0]);
  assert.ok(u.get_fact_world_vel_x(a) > u.get_fact_world_vel_x(b));
  snapshots.length = 0;
  u.set_pin_weight(a, 0);
  u.free(b);
  const c = body(u, AGENT, -1, 10, 30, {pin: 1});
  assert.equal(c, b);
  assert.deepEqual(snapshots, [[c, 0, 0]]);   // при повторном занятии слот очищается
  snapshots.length = 0;
  step(u);
  assert.deepEqual(snapshots, [[c, 10, 30]]);
  assert.equal(u.get_fact_world_vel_x(a), 0);
  assert.notEqual(u.get_fact_vel_x(a), 0);
});

test('Последний шаг комнаты обновляет матрицу один раз и гасит остаточную скорость', () => {
  const u = universe({snapEps: 0.05});
  const room = body(u, ROOM, -1, 200, 300);
  const version = u.matGen[room];
  scoped(u, 'fact', () => {
    u.set_fact_pos(room, 200.02, 300);
    u.set_fact_vel(room, 0.25, 0);
    u.set_fact_world_vel(room, 0, 40);
  });
  assert.equal(step(u), true);
  assert.equal(u.get_fact_pos_x(room), 200);
  assert.equal(u.get_fact_vel_x(room), 0);
  assert.equal(u.get_fact_world_vel_y(room), 0);
  assert.equal(u.matGen[room], version + 1);
  assert.equal(step(u), true);
  assert.equal(u.matGen[room], version + 1);
  assert.throws(() => u.animate_fact_to_targets_calculation(1 / 60), /скоупа факта/);
});

test('При неизменном размере сворачивание идёт по dt, свечение и угасание по dtFade', () => {
  const u = universe({rateMorph: 1, rateMorphBack: 3, birthStickMs: 1000, ghostFadePerSec: 0.25});
  const a = body(u, AGENT, -1, 10, 10);
  scoped(u, 'targets', () => {
    u.set_target_morph(a, 0);
    u.set_target_glow(a, 1);
    u.set_target_opacity(a, 0);
  });
  assert.equal(step(u, 1 / 8, 1 / 4), false);
  assert.deepEqual([u.get_fact_morph(a), u.get_fact_glow(a), u.get_fact_opacity(a)], [0.625, 0.25, 0.9375]);
  assert.equal(u.relaxCount, 1);
  assert.deepEqual(u.drainReap(), []);
  u.cfg.enableAnimations = false;
  assert.equal(step(u), true);
  assert.deepEqual([u.get_fact_morph(a), u.get_fact_glow(a), u.get_fact_opacity(a)], [0, 1, 0]);
  assert.deepEqual(u.drainReap(), [a]);
  assert.equal(step(u), true);
  assert.deepEqual(u.drainReap(), []);
});

test('Уже прозрачный узелок с нулевой целью попадает в очередь удаления ровно один раз', () => {
  const u = universe(), a = body(u, AGENT, -1, 10, 10, {bead: true});
  scoped(u, 'fact', () => u.set_fact_opacity(a, 0));
  scoped(u, 'targets', () => u.set_target_opacity(a, 0));
  assert.equal(step(u), true);
  assert.equal(step(u), true);
  assert.deepEqual(u.drainReap(), [a]);
});

test('Пружина доезжает до соседней координаты Float32 при разной частоте кадров и после роста мира', () => {
  for (const pin of [0, 1]) for (const fps of [30, 60, 144, 240]) for (const sign of [-1, 1]) {
    const u = universe({}, 1);
    const x = sign * 5_000_000;
    const i = body(u, ROOM, -1, x, -x, {pin});
    const initial = u.matGen[i];
    assert.deepEqual(G.math.getRoomMatrix(u, i, {}), {sx: 1, tx: x, ty: -x});
    scoped(u, 'targets', () => u.set_target_anchor(i, x + sign * 0.5, -x - sign));
    assert.equal(step(u, 1 / fps), false);
    assert.equal(u.get_fact_pos_x(i), x);
    assert.equal(u.matGen[i], initial);
    body(u, AGENT, -1, 0, 0);
    let elapsed = 1;
    while (elapsed++ < 4 * fps && !step(u, 1 / fps)) {
      assert.ok(Math.abs(u.get_fact_pos_x(i) - x) <= 0.5);
      assert.ok(Math.abs(u.get_fact_pos_y(i) + x) <= 1);
    }
    assert.equal(u.activeCount, 0, JSON.stringify({pin, fps, sign}));
    assert.deepEqual([u.get_fact_pos_x(i), u.get_fact_pos_y(i)], [x + sign * 0.5, -x - sign]);
    assert.deepEqual([u.get_fact_vel_x(i), u.get_fact_vel_y(i), u.get_fact_world_vel_x(i), u.get_fact_world_vel_y(i)], [0, 0, 0, 0]);
    const v = u.matGen[i];
    assert.deepEqual(G.math.getRoomMatrix(u, i, {}), {sx: 1, tx: x + sign * 0.5, ty: -x - sign});
    assert.ok(v > initial);
    assert.equal(step(u, 1 / fps), true);
    assert.equal(u.matGen[i], v);
  }
});

test('Остаток шага не переносится при смене направления, пина или прямой установке позиции', () => {
  for (const change of ['reverse', 'pin', 'unpin', 'place', 'reuse']) {
    const u = universe(), x = 5_000_000, pin = change === 'unpin' ? 1 : 0;
    const a = body(u, AGENT, -1, x, 0, {pin});
    const b = body(u, AGENT, -1, x, 0, {pin});
    scoped(u, 'targets', () => u.set_target_anchor(a, x + 0.5, 0));
    for (let k = 0; k < 9; k++) step(u);
    assert.equal(u.get_fact_pos_x(a), x);
    if (change === 'reuse') {
      u.free(a);
      assert.equal(body(u, AGENT, -1, x, 0), a);
    } else if (change === 'pin' || change === 'unpin') {
      u.set_pin_weight(a, 1 - pin);
      u.set_pin_weight(b, 1 - pin);
    } else scoped(u, 'fact', () => {
      if (change === 'place') u.set_fact_pos(a, x, 0);
      u.set_fact_vel(b, u.get_fact_vel_x(a), 0);
    });
    const goal = x + (change === 'reverse' ? -0.5 : 0.5);
    scoped(u, 'targets', () => {
      u.set_target_anchor(a, goal, 0);
      u.set_target_anchor(b, goal, 0);
    });
    for (let k = 0; k < 60; k++) {
      step(u);
      assert.equal(u.get_fact_pos_x(a), u.get_fact_pos_x(b), change);
    }
    assert.equal(u.get_fact_pos_x(a), goal, change);
    assert.equal(u.activeCount, 0, change);
  }
});

test('Доезд ребёнка к сумме родителя и слота учитывает достижимую точность локальной позиции', () => {
  for (const pin of [0, 1]) {
    const u = universe();
    const p = body(u, AGENT, -1, 5_000_000, -5_000_000);
    const i = body(u, AGENT, p, 0.125, -0.125, {pin});
    assert.equal(step(u), true);
    assert.equal(u.activeCount, 0);
    assert.deepEqual([u.get_fact_pos_x(i), u.get_fact_pos_y(i)], [5_000_000, -5_000_000]);
    scoped(u, 'targets', () => u.set_target_slot(i, 0.875, -0.875));
    for (let t = 0; t < 180; t++) step(u);
    assert.equal(u.activeCount, 0);
    assert.deepEqual([u.get_fact_pos_x(i), u.get_fact_pos_y(i)], [5_000_001, -5_000_001]);
  }
});
