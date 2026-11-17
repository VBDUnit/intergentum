// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Настоящие кадры и lifecycle движка; адаптер зеркала не рисует DOM.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
import { encodeBlock } from '../../modules/gui/frontend/src/stream/codec078/writer.js';
import * as B from '../../modules/gui/frontend/src/stream/frame/build.js';
import { applyFrameBytes } from '../../modules/gui/frontend/src/world/apply.js';
import { createWorld, takeChanges, AD } from '../../modules/gui/frontend/src/world/world.js';
import { createGraphBinding } from '../../modules/gui/frontend/src/views/graph/graph-binding.js';

globalThis.window = globalThis;
for (const name of ['config', 'math', 'universe', 'aligner', 'demiurge']) {
  vm.runInThisContext(fs.readFileSync(new URL(`../../modules/gui/frontend/vendor/engine/engine/${name}.js`, import.meta.url), 'utf8'));
}
const u = new R26.Universe(128), d = new R26.Demiurge(u);
d.hostLifecycle = true;
const engine = { demiurge: d, cfg: u.cfg, bodyOfActivity: (id) => d.bodyOfActivity(id),
  setNodeSize() {}, setNodeLook() {}, setDetached() {}, setEmitterLink() {}, wakeUpDude() {} };
let w = createWorld();
const A = { present: null };
let changed;
const mirror = { A, get byId() { return w.byId; }, watch(fn) { changed = fn; return () => {}; }, listen: () => () => {}, freed() {} };
const binding = createGraphBinding(engine, mirror);
binding.holdAnimation();
function flush(replace = false) {
  const c = takeChanges(w);
  Object.assign(A, w.A, { present: w.A.used });
  changed({ created: c.acts.filter((_, i) => c.actFlags[i] & AD.NEW),
    died: c.acts.filter((_, i) => c.actFlags[i] & AD.DIED),
    attr: c.acts.filter((_, i) => c.actFlags[i] & AD.ATTR), gone: c.goneActs, world: replace, reconcile: replace });
  binding.flush();
  d.flush_commands();
}
const act = (id, kind, emitter) => B.activity({ id, kind, emitter, createdUs: 1 });
const frame = (kind, number, base, records) => encodeBlock([B.header({ kind, number, base, timeUs: 1 }), ...records]);
const frames = [frame('I', 1, null, [act('parent', 'agent', null)]),
  frame('P', 2, 1, [B.activityCreated(act('child', 'agent', 'parent'))]),
  frame('P', 3, 2, [B.activityCreated(act('tool', 'tool', 'child'))]),
  frame('P', 4, 3, [B.activityRemoved('tool', 'tool', null)])];
const apply = async (list) => { for (const f of list) assert.equal((await applyFrameBytes(w, f)).ok, true); flush(); };
await apply(frames);
for (let round = 0; round < 3; round++) {
  await apply(frames.slice(0, 2));
  await apply(frames.slice(2));
}
// Даже при замене индекса по одному activityId хозяин обязан продолжать владеть прежним телом.
assert.equal(binding.stats.lost, 0, 'старые тела не теряются из-за перезаписи activityId → индекс');
const parent = binding.nodeOfActivity('parent'), child = binding.nodeOfActivity('child');
for (let round = 0; round < 3; round++) {
  w = createWorld();
  for (const f of frames.slice(0, 2)) await applyFrameBytes(w, f);
  flush(true);
  const bodies = [];
  for (let i = 0; i < u.count; i++) if ((u.flags[i] & 1) && !d._isDissolving(i)) bodies.push(d.meta[i].activityId);
  assert.deepEqual(bodies.sort(), ['child', 'parent'], 'после reset нет тел узелков из будущего и двойников');
  assert.equal(binding.nodeOfActivity('parent'), parent, 'совместимый родитель сохраняет тело');
  assert.equal(binding.nodeOfActivity('child'), child, 'совместимый ребёнок сохраняет тело');
  await apply(frames.slice(2));
}
assert.equal(binding.stats.undissolved, 0);
const lifetime = d.bodyLifetime(child);
d.setBodyAlive(child, false);
d.setBodyAlive(child, true);
assert.equal(d.bodyLifetime(child), lifetime, 'смена состояния не меняет lifetime');
const old = { i: child, activityId: 'child', lifetime: lifetime - 1 };
engine.onNodeFreed('', old);
assert.equal(binding.activityOfNode(child), 'child', 'устаревший freed не отвязывает тело');
const oldParent = d.spawn({ preset: 'agent', activityId: 'old-parent', instant: true });
const keptChild = d.spawn({ preset: 'agent', activityId: 'kept-child', parentId: oldParent, instant: true });
assert.equal(d.reparentBodies([{ i: keptChild, parent }]), true);
assert.equal(u.firstChild[oldParent], -1);
assert.equal(u.parentIdx[keptChild], parent);
assert.deepEqual(d.dissolveBodies([oldParent], { fadeMs: 0 }), [], 'сохранившийся ребёнок не мешает убрать старого родителя');
assert.equal(d.reparentBodies([{ i: parent, parent: keptChild }]), false, 'циклическое дерево отклоняется до мутации');
assert.equal(u.parentIdx[parent], -1);
d.replaceEdges([[parent, child, 0], [child, keptChild, 0], [child, child, 1]]);
u.removeEdgesTouching(child);
assert.equal(u.edgeFree.length, 3);
assert.equal(u.edgesByBody.size, 0);
d.addEdge(parent, keptChild, 0);
u.removeEdgesTouching(child); // старый индекс не удаляет переиспользованное ребро
assert.equal(u.edgesByBody.get(parent).size, 1);
console.log('graph rewind: real bodies unique, compatible bodies retained, stale freed rejected');
