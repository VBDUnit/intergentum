// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Проверка границы лент в рабочем дереве и фронтенд-тестах.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { FRONTEND } from './paths.mjs';
import { universe, body, scoped, ROOM, G } from './graph-fixture.mjs';

const engine = join(FRONTEND, 'vendor/engine/engine');
const model = join(engine, 'universe.js');
const u = universe();
const tapes = Object.keys(u).filter(name => /_(fact|target|layout)$/.test(name) && ArrayBuffer.isView(u[name]));
const names = tapes.join('|');

test('Поля координат доступны только в Universe', () => {
  assert.ok(tapes.length >= 30);
  const pattern = new RegExp('\\b(?:' + names + ')\\b');
  for (const root of [engine, join(FRONTEND, 'src'), dirname(fileURLToPath(import.meta.url))]) {
    for (const entry of readdirSync(root, { recursive: true })) {
      const file = join(root, entry);
      if (!/\.m?js$/.test(file) || file === model) continue;
      const text = readFileSync(file, 'utf8').replace(/\/\*[\s\S]*?\*\//g, '').replace(/\/\/[^\n]*/g, '');
      const hit = pattern.exec(text);
      if (hit) assert.fail(file + ' → ' + hit[0]);
    }
  }
});

test('Каждая запись в ленту проходит через сеттер со стражем', () => {
  const pattern = new RegExp('\\b(' + names + ')\\s*\\[[^\\]]+\\]\\s*(?:[+*/-]?=(?!=)|\\+\\+|--)','g');
  const source = readFileSync(model, 'utf8');
  const checked = new Set();
  for (const m of source.matchAll(pattern)) {
    const group = m[1].split('_').at(-1);
    const guard = { target: 'target', fact: 'factial', layout: 'layout_write' }[group];
    const body = source.slice(source.lastIndexOf('Universe.prototype.', m.index), m.index);
    assert.match(body, /^Universe\.prototype\.set_\w+\s*= function/, m[1]);
    assert.ok(body.includes('this.check_' + guard + '_scope();'), m[1]);
    checked.add(m[1]);
  }
  assert.deepEqual([...checked].sort(), tapes.sort());
  for (const name of ['stabilizer2.js', 'box-physics.js']) {
    assert.doesNotMatch(readFileSync(join(engine, name), 'utf8'), /\.(?:scope|layoutRead|layoutWrite|targets|fact|rebase)\b/);
  }
});

test('Отказ вне скоупов, взаимоисключение, повторное занятие слота', () => {
  const w = universe(), i = body(w, ROOM, -1, 200, -100);
  assert.throws(() => w.set_target_slot(i, 1, 2));
  assert.throws(() => w.set_detached_target(i, 1, 2));
  assert.throws(() => w.set_fact_pos(i, 1, 2));
  assert.throws(() => w.set_layout_slot(i, 1, 2));
  assert.throws(() => w.get_layout_slot_x(i));
  assert.throws(() => G.PhysStab2.tick(w));
  assert.throws(() => scoped(w, 'targets', () => w.set_layout_anchor(i, 1, 2)));
  scoped(w, 'targets', () => scoped(w, 'fact', () => {
    assert.throws(() => w.set_target_slot(i, 1, 2));
    assert.throws(() => w.set_fact_pos(i, 1, 2));
  }));
  const generation = w.gen[i];
  w.free(i);
  assert.equal(w.alloc(), i);
  assert.notEqual(w.gen[i], generation);
  assert.equal(w.get_target_anchor_x(i), 0);
  assert.equal(w.get_fact_pos_y(i), 0);
  assert.equal(scoped(w, 'layoutRead', () => w.get_layout_anchor_y(i)), 0);
  for (const key of ['targets', 'layoutRead', 'layoutWrite', 'fact']) assert.equal(w.scope[key], 0);
});
