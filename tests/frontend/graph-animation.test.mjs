// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { AGENT, ROOM, body, universe, scoped } from './graph-fixture.mjs';

function step(u, dt = 1 / 60, dtFade) {
  return scoped(u, 'fact', () => u.animate_fact_to_targets_calculation(dt, dtFade));
}

test('В покое нет повторных записей положения и вида, при ресайзе обе оси записываются вместе', () => {
  const u = universe({rateSize: 2, rateSizeBack: 4});
  const room = body(u, ROOM, -1, 0, 0);
  const a = body(u, AGENT, room, 200, 200);
  assert.equal(step(u), true);
  const writes = [];
  for (const name of ['set_fact_pos', 'set_fact_vel', 'set_fact_morph', 'set_fact_size', 'set_fact_opacity', 'set_fact_glow']) {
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
