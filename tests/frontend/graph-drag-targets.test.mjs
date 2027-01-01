// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {scene} from './graph-input-fixture.mjs';

test('Одинаковые разрешения двух переносов, повторное занятие слота и затухание', () => {
  const {engine, u, a, b, r} = scene();
  const first = {}, second = {}, old = engine.nodeIdOf(a);
  const dim = i => engine.dragT.dimK(i, false);
  engine.setDropTargets({allow: [old, old]}, first);
  engine.setDropTargets({allow: [old, b]}, second);
  engine.dragT.tick(1);
  engine.dragT.tick(101);
  assert.deepEqual([dim(a), dim(b), dim(r)], [1, 1, 1]);
  engine.setDropTargets(null, second);
  assert.equal(dim(a), 1);
  assert.ok(dim(b) < 1);
  assert.equal(engine.addDropTargets([b], second), 0);
  u.free(a);
  assert.equal(u.alloc(), a);
  assert.ok(dim(a) < 1);
  assert.equal(engine.addDropTargets([old], first), 0);
  engine.setDropTargets({allow: [engine.nodeIdOf(a)]}, second);
  engine.setDropTargets(null, first);
  assert.equal(dim(a), 1);
  engine.setDropTargets(null, second);
  assert.equal(dim(a), 1);
  engine.dragT.tick(201);
  assert.equal(engine.dom._dimDrop, null);
  assert.equal(engine.dragT.allowed.size, 0);
});

test('Несколько курсоров у края сдвигают камеру один раз, ручной пан имеет приоритет', () => {
  const {engine, camera} = scene({config: {drawAutoPanMaxPx: 400}});
  const a = {}, b = {}, c = {};
  engine.dragPointer(0, 100, a);
  engine.dragPointer(0, 200, b);
  engine.dragPointer(1200, 300, c);
  engine.dragT.tick(1);
  engine.dragT.tick(51);
  assert.equal(camera.x, -20);
  engine.dragPointer(null, null, a);
  engine.dragT.tick(101);
  assert.equal(camera.x, -40);
  engine.dragPointer(null, null, b);
  engine.dragT.tick(151);
  assert.equal(camera.x, -20);
  engine.dragPointer(300, 100, b);
  assert.ok(engine.dragControl(b, {type: 'keydown', code: 'Space'}));
  engine.dragPointer(350, 100, b);
  engine.dragT.tick(201);
  assert.equal(camera.x, -70);
  engine.dragPointer(null, null, b);
  engine.dragT.tick(251);
  assert.equal(camera.x, -50);
  engine.dragPointer(null, null, c);
  assert.equal(engine.dragT.busy(), false);
});
