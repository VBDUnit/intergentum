// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Реконструкция повторных рождений. Публикация кадров через боевую привязку,
// геометрия снимается с мира, в том числе вне окна материализации DOM.
import { createGraphBinding } from '../../modules/gui/frontend/src/views/graph/graph-binding.js';
import { defineLanguages } from '../../modules/gui/frontend/src/lang/index.js';
import { createWorld, takeChanges, AF } from '../../modules/gui/frontend/src/world/world.js';
import { applyFrameBytes } from '../../modules/gui/frontend/src/world/apply.js';
import { encodeBlock } from '../../modules/gui/frontend/src/stream/codec078/writer.js';
import * as B from '../../modules/gui/frontend/src/stream/frame/build.js';

export async function graphWaves(check, { animated = true, orientation = 'v', pins = true, links = false,
    theme = 'dark', capture, count = 7, delay = 120, zoom = .55, settle = 240, gestures = false,
    centerX = orientation === 'v' ? 1000 : 1350, centerY = orientation === 'v' ? 960 : 1250 } = {}) {
  defineLanguages();
  const G = Intergentum.graph, host = document.createElement('div');
  host.style.cssText = 'position:fixed;inset:0;z-index:10000;overflow:hidden';
  document.body.append(host);
  const e = G.createEngine({ autoRun: false, startScenario: false, hostLifecycle: true, config: {
    debugMode: false, debugHud: false, accessValidator: true, assetsBase: '/modules/gui/frontend/vendor/engine/assets/', enableAnimations: animated,
    layoutOrientation: orientation, cameraStartOnGui: false, directorAutoPins: pins, linkLayoutEnabled: links,
  } });
  e.attach(host); e.setTheme(theme);
  const u = e.universe, w = createWorld(), watchers = new Set(), A = { cap: 0 };
  const binding = createGraphBinding(e, { A, byId: w.byId, look: { agent_size: [437, 587] },
    watch(fn) { watchers.add(fn); return () => watchers.delete(fn); }, listen() { return () => {}; }, freed() {} });
  const commands = [];
  let serial = 0, tick = 0, peak = 0, bad = 0, maxHeld = 0, last;
  async function send(created, removed = []) {
    const first = !serial;
    const records = created.map(([id, kind, emitter, toolName]) => B.activity({ id, kind, emitter, toolName,
      owner: id === 'gui' ? 'gui' : null, room: kind === 'room' ? null : 'room', rootId: kind === 'room' ? 'gui' : null,
      createdUs: tick + 1 }));
    const head = B.header({ kind: first ? 'I' : 'P', base: first ? null : serial, number: ++serial, timeUs: tick + 1 });
    const data = first ? records : [...records.map(B.activityCreated), ...removed.map(id => B.activityRemoved(id, 'tool', 'room'))];
    const result = await applyFrameBytes(w, encodeBlock([head, ...data]));
    check(result.ok, 'frame ' + serial + ' ' + result.reason);
    const changes = takeChanges(w);
    Object.assign(A, w.A, { present: w.A.used, meta: w.A.meta.map(() => []) });
    for (const fn of watchers) fn({ world: first, resets: first, created: created.map(([id]) => w.byId.get(id)),
      attr: [], died: changes.acts.filter(a => !(A.flags[a] & AF.ALIVE)), gone: changes.goneActs });
    commands.push({ tick, created, removed });
    binding.flush();
  }
  function geometry() {
    const m = G.WorldGuard.mark(), rects = [];
    let area = 0, actual = 0, deviation = 0, held = 0, beads = 0, agents = 0;
    for (let i = 0; i < u.count; i++) {
      if (!(u.flags[i] & 1) || u.cls[i] === G.Universe.CLS.ROOM || u.flags[i] & G.Universe.F_FLOAT) continue;
      if (u.is_bead(i)) { beads++; if (u.get_pin_weight(i)) held++; continue; }
      if (u.cls[i] === G.Universe.CLS.AGENT) agents++;
      const [x, y] = G.math.walkChainToWorld(u, i, G.math.KIND.TARGET, [0, 0]);
      const [fx, fy] = G.math.walkChainToWorld(u, i, G.math.KIND.FACT, [0, 0]);
      const [width, height] = G.math.localToWorldSize(u, i, u.get_target_box_w(i), u.get_target_box_h(i), [0, 0]);
      check([x, y, fx, fy, width, height].every(Number.isFinite), 'nonfinite body ' + i);
      deviation = Math.max(deviation, Math.hypot(fx - x, fy - y));
      for (const a of rects) {
        const ox = (width + a.width) / 2 - Math.abs(x - a.x), oy = (height + a.height) / 2 - Math.abs(y - a.y);
        if (Math.min(ox, oy) > G.Boxes.TOL) area += Math.min(width, a.width, ox) * Math.min(height, a.height, oy);
        const dx = (width + a.width) / 2 - Math.abs(fx - a.fx), dy = (height + a.height) / 2 - Math.abs(fy - a.fy);
        if (Math.min(dx, dy) > G.Boxes.TOL) actual += Math.min(width, a.width, dx) * Math.min(height, a.height, dy);
      }
      rects.push({ x, y, fx, fy, width, height });
    }
    check(rects.length && !G.WorldGuard.verify(m, rects.length * 2), 'measurement must use world axis');
    maxHeld = Math.max(maxHeld, held);
    if (area) bad++;
    peak = Math.max(peak, area);
    return { tick, agents, beads, held, area, actual, deviation };
  }
  function step(n) {
    for (let k = 0; k < n; k++) {
      e.step(1 / 60); tick++;
      check(!u._halted && !u.stats.nanTrap, 'stopped');
      last = geometry();
      if (last.area) check(false, 'targets ' + JSON.stringify([last, u.stats.stab2, u.stats.relax]));
    }
  }
  function exercise() {
    const id = binding.nodeOfActivity('agent_0');
    const fact = () => G.math.walkChainToWorld(u, id, G.math.KIND.FACT, [0, 0]);
    const [x, y] = fact();
    e.flyToPoint(x, y, 0, 1);
    step(30);
    const rect = () => G.ResizeHit.hitTest(u, id, e.camera, 0, 0).screen;
    for (const [pointerType, header] of [['mouse', true], ['touch', false]]) {
      const r = rect(), left = host.getBoundingClientRect();
      const sx = left.x + r.cx + (header ? 0 : r.w / 2 - 1);
      const sy = left.y + r.cy - (header ? r.h / 2 - 2 : 0);
      const old = u.get_target_size_w(id);
      const pointer = (type, dx) => host.dispatchEvent(new PointerEvent(type, {
        pointerType, pointerId: 7, button: 0, isPrimary: true, clientX: sx + dx, clientY: sy,
        bubbles: true, cancelable: true, buttons: type === 'pointerup' ? 0 : 1,
      }));
      pointer('pointerdown', 0);
      check(e.director?.bodyFor(id)?.kind === 'gesture',
        pointerType + ' capture ' + JSON.stringify(e.director?.probe()));
      pointer('pointermove', 28);
      pointer('pointerup', 28);
      // Первый такт после up ещё принадлежит жесту. Директор публикует
      // ручное место, со следующего такта вернётся автоматическая укладка.
      e.step(1 / 60); tick++;
      const placed = rect();
      check(e.director?.bodyFor(id)?.kind === 'ending' && u.instant_get_node_place(id), 'manual placement');
      check(Math.abs((header ? placed.cx - r.cx : placed.w - r.w) - 28) < 1, 'cursor position');
      step(119);
      check(!e.director.bodyFor(id) && !u.instant_get_node_place(id), 'gesture remains');
      check(header || u.get_target_size_w(id) > old, 'touch resize');
    }
    check(e.director.stats.физИтераций > 0, 'missing gesture physics');
    for (const on of [true, false, true, false]) {
      e.setDetached(id, on); step(5);
      check(!!u.detached[id] === on, 'detach');
    }
    e.arrange(true); step(10);
    e.arrange(false); step(60);
    e.setScrubbing(true); step(3);
    check(!u.stats.stab2.внешних && !u.stats.relax.записей, 'physics while scrubbing');
    e.setScrubbing(false); step(60);
    check(!last.actual, 'after release ' + JSON.stringify(last));
    const before = rect(), cx = before.cx, cy = before.cy, radius = e.cfg.rebaseRadius;
    e.cfg.rebaseRadius = 0;
    try { check(e.rebase_if_need(), 'rebase skipped'); }
    finally { e.cfg.rebaseRadius = radius; }
    const after = rect();
    check(Math.hypot(after.cx - cx, after.cy - cy) < .01, 'screen position after rebase');
    for (const name of ['rebase', 'fact', 'targets', 'layoutWrite', 'layoutRead'])
      check(e.scope[name] === 0, 'unclosed scope ' + name);
    step(30);
    check(!last.actual && !e.debug.check().length, 'contacts or invariant after rebase');

    // Два края и пан в одном настоящем такте со стабилизацией и отрисовкой.
    {
      const r = rect(), left = host.getBoundingClientRect();
      const pointer = (type, pointerId, dx, dy = 0) => host.dispatchEvent(new PointerEvent(type, {
        pointerType: pointerId === 12 ? 'pen' : 'mouse', pointerId, button: pointerId === 13 ? 1 : 0,
        clientX: left.x + r.cx + dx, clientY: left.y + r.cy + dy,
        bubbles: true, cancelable: true, buttons: type === 'pointerup' ? 0 : pointerId === 13 ? 4 : 1,
      }));
      const edge = r.w / 2 - 1;
      pointer('pointerdown', 11, -edge);
      pointer('pointerdown', 12, edge);
      pointer('pointerdown', 13, 0);
      pointer('pointermove', 11, -edge - 10);
      pointer('pointermove', 12, edge + 14);
      pointer('pointermove', 13, 15, 8);
      e.step(1 / 60); tick++;
      const p = rect();
      check(e.director.bodyFor(id)?.grabs.size === 2, 'two edges');
      check(Math.abs(p.w - r.w - 24) < 1 && Math.abs(p.cx - r.cx - 2) < 1 &&
        Math.abs(p.cy - r.cy) < 1, 'two edges with pan ' + JSON.stringify([r, p]));
      pointer('pointerup', 13, 15, 8);
      pointer('pointerup', 12, edge + 14);
      e.step(1 / 60); tick++;
      check(e.director.bodyFor(id)?.grabs.size === 1 && Math.abs(rect().w - p.w) < 1, 'one edge');
      pointer('pointerup', 11, -edge - 10);
      step(120);
      check(!e.director.bodyFor(id) && !u.instant_get_node_place(id), 'both edges released');
    }
  }
  try {
    await send([['room', 'room'], ['gui', 'tool', 'room', 'launch_gui']]);
    step(3);
    const gui = binding.nodeOfActivity('gui');
    check(gui >= 0 && u.cls[gui] === G.Universe.CLS.GUI, 'missing GUI');
    e.setPriority(gui);
    e.flyToPoint(centerX, centerY, 0, zoom);
    const camera = e.getCamera();
    async function add(id, parent) {
      const t = 'create_' + id;
      await send([[t, 'tool', parent, 'create_agent']]);
      step(2);
      await send([[id, 'agent', t]], [t]);
      step(delay);
    }
    for (let k = 0; k < count; k++) await add('agent_' + k, 'gui');
    if (links) check(e.setLinks([['agent_0', 'agent_1'], ['agent_2', 'agent_4']]) === 2, 'missing links');
    const children = Math.min(6, count);
    for (let k = 0; k < children; k++) await add('child_' + k, 'agent_' + k);
    if (links) {
      step(10);
      e.setLinkLengthMultiplier(1.4);
      check(e.setLinks([['agent_0', 'agent_1'], ['agent_0', 'child_0']]) === 2, 'missing ancestor link');
    }
    step(120);
    const before = last;
    check(last.agents === count + children && last.beads >= count + children, 'unexpected bodies ' + JSON.stringify(last));
    if (capture) await capture('layout', { last, camera, commands, maxHeld, bad, peak });
    const jobs = Array.from({ length: children }, (_, i) => ['job_' + i, 'tool', 'child_' + i, 'read_file']);
    await send(jobs);
    step(15);
    await send([], [jobs[0][0]]);
    step(5);
    await send([], jobs.slice(1).map(j => j[0]));
    step(settle);
    const settled = last;
    step(120);
    check(last.actual === 0 && settled.actual === 0 && last.deviation < 1, 'settling ' + JSON.stringify([settled, last]));
    check(JSON.stringify(e.getCamera()) === JSON.stringify(camera), 'unexpected camera movement');
    check(e.debug.check().length === 0 && !binding.stats.lost && !binding.stats.undissolved, 'engine invariants');
    if (capture) await capture('wave', { last, camera, commands, maxHeld, bad, peak });
    if (gestures) exercise();
    return { before, last, camera, maxHeld, bad, peak, commands };
  } finally { binding.destroy(); e.detach(); host.remove(); }
}
