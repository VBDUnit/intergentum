// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { BP, boxes, G } from './graph-fixture.mjs';

// Независимый полный перебор отрезков. В тесте сравниваем также состав
// пар, чтобы пропуск и повтор одинаковой площади не компенсировали друг друга.
function verify(w) {
  const oracle = [];
  let area = 0, depth = 0;
  for (let i = 0; i < w.n; i++) for (let j = 0; j < i; j++) {
    if (w.role[i] === 2 || w.role[j] === 2) continue;
    const project = (c, e) => {
      const lo = c[i] - e[i], hi = c[i] + e[i], a = c[j] - e[j], b = c[j] + e[j];
      return [Math.min(hi - a, b - lo), Math.min(hi, b) - Math.max(lo, a)];
    };
    const [dx, width] = project(w.cx, w.ex), [dy, height] = project(w.cy, w.ey);
    if (Math.min(dx, dy) <= BP.TOL) continue;
    area += width * height;
    depth = Math.max(depth, Math.min(dx, dy));
    oracle.push(j * w.n + i);
  }
  const b = BP.begin(w), s = BP.inspect(w, b, true);
  assert.ok(s.complete, s.stop);
  const a = [];
  for (let k = 0; k < 2 * s.overlapping; k += 2) a.push(w._pairs[k] * w.n + w._pairs[k + 1]);
  assert.deepEqual(a.sort((a, b) => a - b), oracle.sort((a, b) => a - b));
  assert.ok(Math.abs(area - s.area) < 1e-8 * Math.max(area, 1));
  assert.ok(Math.abs(depth - s.depth) < 1e-8);
  assert.ok(w._grid.used <= 16 * w.n);
  return s;
}

test('Длина перемещения в мировых координатах и на краях диапазона Float64', () => {
  for (const k of [0, 1, 1e-40, 1e37, 1e-200, 1e200]) {
    const len = BP.length2D(3 * k, -4 * k);
    assert.ok(Math.abs(len - 5 * k) <= k * 1e-14);
  }
});

test('Вложение, совпадение, касание и обе стороны линейного допуска', () => {
  const w = boxes(3);
  w.ex[1] = 10; w.ey[1] = 5;
  assert.equal(verify(w).area, 10400);
  w.n = 2; w.cx[1] = 60;
  for (const q of [0, .049, .051]) {
    w.cx[1] = 60 - q;
    assert.equal(verify(w).overlapping, +(q > BP.TOL));
  }
  w.role[0] = 2;
  assert.equal(verify(w).overlapping, 0);
});

test('Сетка равносильна полному перебору при смене масштаба, штампа и размера', () => {
  let seed = 126731;
  const rand = () => (seed = Math.imul(1664525, seed) + 1013904223 >>> 0) / 4294967296;
  const w = boxes(128);
  for (let pass = 0; pass < 100; pass++) {
    w.n = 2 + Math.floor(127 * rand());
    for (let i = 0; i < w.n; i++) {
      w.cx[i] = rand() * 800 - 550; w.cy[i] = rand() * 600 - 150;
      w.ex[i] = i % 31 ? 1 + rand() * 55 : 2000;
      w.ey[i] = 2 + rand() * 45;
      w.role[i] = Math.floor(rand() * 4);
    }
    if (w._grid) w._grid.q = 0xfffffffe;
    verify(w);
  }
  const pool = w._grid.pool;
  w.n = 0; verify(w);
  w.n = 2; verify(w);
  assert.equal(w._grid.pool, pool);
});

test('После отката каждая остаточная пара стоит на входных местах', () => {
  let seed = 83951, aborts = 0, partial = 0;
  const rand = () => (seed = Math.imul(1664525, seed) + 1013904223 >>> 0) / 4294967296;
  const w = boxes(22);
  for (let pass = 0; pass < 256; pass++) {
    w.n = 3 + Math.floor(20 * rand());
    for (let i = 0; i < w.n; i++) {
      w.cx[i] = Math.floor(rand() * 500); w.cy[i] = Math.floor(rand() * 350);
      w.ex[i] = 10 + Math.floor(rand() * 81); w.ey[i] = 10 + Math.floor(rand() * 81);
      w.role[i] = !i || rand() < .3 ? 3 : 0;
    }
    const x = w.cx.slice(), y = w.cy.slice();
    const r = BP.step(w, {
      innerMax: Math.floor(rand() * 12), boxPairLimit: pass % 50 ? 512 : 2,
      boxWorkLimit: pass % 5 ? 100000 : Math.floor(rand() * 2400), boxActiveCap: pass % 7 ? 128 : 7
    });
    const final = verify(w);
    if (!r.complete) aborts++;
    else {
      assert.equal(r.overlapping, final.overlapping);
      assert.equal(r.area, final.area);
      if (r.moved && r.reverted) partial++;
    }
    for (let i = 0; i < w.n; i++) {
      if (r.complete && !w.role[i] && !w._contact[i]) continue;
      assert.equal(w.cx[i], x[i]);
      assert.equal(w.cy[i], y[i]);
    }
  }
  assert.ok(aborts && partial);
});

test('Первичные контакты сохраняются отдельно от конечных, свободный шаг строит две сетки', () => {
  const w = boxes(16), inputContacts = new Uint8Array(w.n);
  w.role.fill(1);
  for (let i = 0; i < w.n; i++) {
    w.cx[i] = 150 * i;
    w.tx[i] = w.cx[i] + 3;
  }
  const budget = BP.begin(w);
  const result = BP.step(w, { budget, inputContacts });
  assert.equal(result.moved, 16);
  assert.equal(budget.grids, 2);
  assert.equal(inputContacts.some(Boolean), false);
  w.cx[1] = w.cx[0]; w.tx.set(w.cx);
  const split = BP.step(w, { budget, inputContacts });
  assert.equal(split.inputArea, 10000);
  assert.equal(split.area, 0);
  assert.deepEqual([...inputContacts], [1, 1, ...Array(14).fill(0)]);
});

test('Плотная группа, предел активного множества и усечение списка пар', () => {
  const w = boxes(64); w.role.fill(3);
  const result = BP.step(w);
  assert.equal(result.locks, 2016);
  assert.equal(result.journal.length, 0);
  assert.equal(result.area, 20160000);
  const log = BP.step(w, { journal: true, journalLimit: 8 });
  assert.equal(log.journal.length, 8);
  for (const [options, stop] of [[{ activeCap: 63 }, 'cap'], [{ boxPairLimit: 24 }, 'pairs'],
    [{ boxWorkLimit: 1280 }, 'budget']]) {
    const r = BP.step(w, options);
    assert.ok(!r.complete && Number.isNaN(r.area));
    assert.equal(r.stop, stop);
    assert.equal(r.moved, 0);
  }
  for (const role of [0, 1]) {
    w.role.fill(role);
    const b = BP.begin(w, { boxWorkLimit: 6000 });
    const r = BP.step(w, { budget: b });
    assert.ok(!r.complete && r.stop === 'budget');
    assert.ok(b.left >= 0);
    assert.deepEqual([...w.cx], Array(64).fill(0));
  }
});

test('Отказ в середине шага восстанавливает центры и цели, нулевой предел не расширяется', () => {
  const w = boxes(3);
  w.cx.set([-110, 0, 110]); w.tx.set([80, 10, -5]); w.role.fill(1);
  const original = [w.cx.slice(), w.tx.slice()];
  for (let limit = 0; limit < 128; limit++) {
    const r = BP.step(w, { boxWorkLimit: limit });
    if (r.complete) break;
    assert.deepEqual(w.cx, original[0]); assert.deepEqual(w.tx, original[1]);
  }
  assert.equal(BP.solve(w, { outerMax: 0 }).outer, 0);
  assert.equal(BP.limit(Infinity, 256), 256);
  assert.equal(BP.limit(-1, 256), 0);
  w.ex[0] = NaN;
  assert.equal(BP.step(w).stop, 'geometry');
});

test('Частичный прогресс в аварийной фазе и защита приоритетной ноды', () => {
  for (const axis of [true, false]) {
    const w = boxes(4);
    w.role.set([1, 1, 3, 3]); w.prio[0] = 1;
    w.cx.set([0, 25, 1000, 1000]); w.cy[1] = 10;
    const r = BP.step(w, { emergency: true, axis });
    assert.equal(r.overlapping, 1);
    assert.equal(w.cx[0], 0); assert.equal(w.cy[0], 0);
    assert.equal(w.cx[2], 1000); assert.equal(w.cx[3], 1000);
    if (axis) assert.equal(w.cy[1], 10);
  }
});

test('Штраф плоской и вложенной комнаты масштабируется как расстояние', () => {
  for (const k of [.005, .01, .02]) {
    const q = G.RoomPhysics.quality;
    assert.equal(q(20, 5000, 1, k), 20 + 5000 * k);
    assert.equal(q(10, 1250, .5, k) * 2, q(20, 5000, 1, k));
  }
});
