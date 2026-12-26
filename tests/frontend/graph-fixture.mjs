// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Стенд для численных проверок. Тот же набор скриптов и те же координатные двери, что у GUI.
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { runInThisContext } from 'node:vm';
import assert from 'node:assert/strict';
import { FRONTEND } from './paths.mjs';

const dir = join(FRONTEND, 'vendor/engine');
globalThis.window = globalThis;
for (const name of readFileSync(join(dir, 'SCRIPTS.txt'), 'utf8').trim().split(/\s+/)) {
  runInThisContext(readFileSync(join(dir, name), 'utf8'), { filename: name });
}
export const G = Intergentum.graph;
export const { GUI, AGENT, TOOL, ROOM } = G.Universe.CLS;
export const BP = G.Boxes;
export function universe(config = {}, cap = 64) {
  return new G.Universe(cap, { cfg: G.makeConfig(config), scope: G.makeScope() });
}
export function scoped(u, key, fn) {
  u.scope[key]++;
  try { return fn(); } finally { u.scope[key]--; }
}
export function world(u, i, kind = G.math.KIND.TARGET) {
  const m = G.WorldGuard.mark();
  const p = G.math.walkChainToWorld(u, i, kind, [0, 0]);
  assert.equal(G.WorldGuard.verify(m, 1), null);
  return p;
}
export function body(u, cls, parent, x, y, opt = {}) {
  const i = u.alloc(), w = opt.w ?? 100, h = opt.h ?? 100, morph = opt.bead ? 0 : 1;
  u.cls[i] = cls;
  u.parentIdx[i] = parent;
  if (parent >= 0) {
    u.roomIdx[i] = u.cls[parent] === ROOM ? parent : u.roomIdx[parent];
    const c = u.lastChild[parent];
    if (c >= 0) u.nextSibling[c] = i;
    else u.firstChild[parent] = i;
    u.prevSibling[i] = c;
    u.lastChild[parent] = i;
  } else u.roomIdx[i] = -1;
  u.rscale[i] = opt.scale || 1;
  scoped(u, 'targets', () => {
    u.set_target_size(i, w, h);
    u.set_target_box(i, w, h);
    u.set_target_morph(i, morph);
    u.set_target_opacity(i, 1);
    if (parent < 0) u.set_target_anchor(i, x, y);
    else u.set_target_slot(i, x, y);
    scoped(u, 'layoutWrite', () => {
      if (parent < 0) u.set_layout_anchor(i, opt.lx ?? x, opt.ly ?? y);
      else u.set_layout_slot(i, opt.lx ?? x, opt.ly ?? y);
    });
  });
  const [wx, wy] = world(u, i);
  const [fx, fy] = G.math.worldFactToLocal(u, i, opt.fx ?? wx, opt.fy ?? wy, [0, 0]);
  scoped(u, 'fact', () => {
    u.set_fact_pos(i, fx, fy);
    u.set_fact_size(i, w, h);
    u.set_fact_opacity(i, 1);
    u.set_fact_morph(i, morph);
  });
  u.set_pin_weight(i, opt.pin || 0);
  return i;
}
export function stabilize(u) {
  return scoped(u, 'targets', () => G.PhysStab2.tick(u));
}
export function relax(u, dt = 1 / 60) {
  return scoped(u, 'targets', () => scoped(u, 'layoutRead', () => G.Relax.tick(u, null, dt)));
}
export function boxes(n, radius = 50) {
  const b = { n, role: new Int8Array(n), prio: new Int8Array(n) };
  for (const k of ['cx', 'cy', 'ex', 'ey', 'tx', 'ty']) b[k] = new Float64Array(n);
  b.ex.fill(radius); b.ey.fill(radius);
  return b;
}
export function held(offset = 25) {
  const u = universe();
  const r = body(u, ROOM, -1, 0, 0, { w: 800, h: 600 });
  const gui = body(u, GUI, r, 400, 100, { w: 200, h: 80 });
  const pins = [], kids = [];
  for (const sign of [-1, 1]) {
    const p = body(u, TOOL, gui, sign * 100, 100, { w: 12, h: 12, bead: true, pin: 1, fx: 400 + sign * offset });
    pins.push(p);
    kids.push(body(u, AGENT, p, 0, 100));
  }
  assert.equal(u.count, 6);
  assert.ok(pins.every(i => u.is_bead(i) && u.get_pin_weight(i) === 1));
  return { u, r, gui, pins, kids };
}
export function pull(count, config, same = false) {
  const u = universe(config, count + 10);
  const r = body(u, ROOM, -1, 0, 0, { w: 1000, h: 1000 });
  const gui = body(u, GUI, r, 400, 140);
  const a = body(u, AGENT, gui, 0, 250, { lx: 70 });
  const b = body(u, AGENT, gui, 101, 250, { lx: 190, pin: 1 });
  const root = same ? r : body(u, ROOM, -1, 0, 2000, { w: Math.max(4500, count * 200 + 500), h: 1000 });
  const p = same ? gui : body(u, GUI, root, 400, 140);
  const free = [];
  for (let j = 0; j < Math.max(16, count - 1); j++) {
    free.push(body(u, AGENT, p, 200 * j, same ? 550 : 250, { lx: 200 * j + 70 }));
  }
  u.set_relax_request(a, .1);
  for (let j = 0; j < count - 1; j++) u.set_relax_request(free[j], .1);
  return { u, a, b, free };
}
