// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// node tests/frontend/graph-input-probe.mjs
// Стенд ввода. Прямые опыты Boxes переставляют слоты, в движке порядок задаёт Director.
import { AGENT, G, GUI, ROOM, body, boxes, BP, world } from './graph-fixture.mjs';
import { scene } from './graph-input-fixture.mjs';

function run(trace) {
  const { input, send, camera, tick, u, a, b, actions } = scene();
  const snapshots = [];
  for (const event of trace) {
    send(...event);
    tick();
    snapshots.push({ event, roles: [...input.pointers.values()].map(q => q.role),
      scale: camera.scale, A: u.instant_get_node_place(a), B: u.instant_get_node_place(b) });
  }
  return { snapshots, actions };
}

function report({ director, fullTick }, ids = []) {
  fullTick();
  const trace = director.physicsProbe();
  for (const room of trace.rooms) for (const q of room.bodies) {
    if (ids.length) q.name = 'ABCDEF'[ids.indexOf(q.i)];
    q.target = director._targetWorldBox(q.i, []);
    q.fact = director._factWorldBox(q.i, []);
  }
  return trace;
}

function resizeTrace(both) {
  const s = scene();
  s.send('down', 1, 100, 200, 10);
  if (both) s.send('down', 2, 300, 200, 20);
  s.send('move', 1, 70, 200, 60);
  if (both) s.send('move', 2, 530, 200, 70);
  return report(s);
}

function roomTrace(nested) {
  const s = scene({ config: { enableAnimations: false, frameL: 0, frameT: 0, frameR: 0, frameB: 0 } });
  const { u, send } = s;
  for (const [k, x] of [180, 680].entries()) {
    const r = body(u, ROOM, nested ? s.r : -1, x, 430, { w: 240 });
    const i = body(u, AGENT, r, 0, 0);
    u.set_resize_attrs(i, true, 10, 10, 1500, 1000);
    body(u, AGENT, r, 120, 0, { pin: 1 });
    send('down', k, x, 399, 10);
    send('move', k, x + 40, 399, 60);
  }
  return report(s);
}

function reuseTrace() {
  const { u } = scene();
  const i = u.alloc(), gen = u.gen[i];
  u.instant_set_node_place(i, 100, 100, 100, 100);
  u.free(i);
  const next = u.alloc(), inherited = u.instant_get_node_place(next), visits = [];
  u.instant_set_node_place(next, 140, 100, 100, 100);
  u.instant_for_each((id, p) => visits.push({ id, gen: u.gen[id], x: p[0] }), []);
  return { i, gen, next, inherited, visits };
}

function still(zoom) {
  const { send, camera, tick, u, a, director } = scene();
  send('down', 21, 200, 137, 100);
  if (zoom) camera.zoomAt(1.13, 590, 88);
  else camera.pan(87, -33);
  director.cameraChanged();
  tick();
  const [x, y] = world(u, a, G.math.KIND.FACT);
  return { screen: camera.worldToScreen(x, y - 63, {}), expected: [200, 137] };
}

function trail() {
  const { input, send } = scene();
  for (const [id, x, t] of [[21, 200, 100], [33, 1900, 110], [21, 201, 120]]) {
    send('move', id, x, 137, t, { buttons: 0 });
  }
  return input._approachSpeed(120, 21);
}

function reassign() {
  const { u, a } = scene(), visits = [];
  u.instant_set_node_place(a, 100, 100, 100, 100);
  u.instant_reset_node_place(a);
  u.instant_set_node_place(a, 140, 100, 100, 100);
  u.instant_for_each((i, q) => visits.push([i, q[0]]), []);
  return visits;
}

function nested(childFirst) {
  const { u, r, tick } = scene();
  const parent = body(u, ROOM, r, 200, 400), child = body(u, GUI, parent, 200, 0);
  const goals = [[parent, 220], [child, 420]];
  for (const [i, x] of childFirst ? goals.reverse() : goals) u.instant_set_node_place(i, x, 400, 100, 100);
  tick();
  return [world(u, child)[0], world(u, child, G.math.KIND.FACT)[0]];
}

function* permutations(ids) {
  if (!ids.length) yield '';
  for (const id of ids) for (const rest of permutations(ids.replace(id, ''))) yield id + rest;
}

function solve(ids, y) {
  const w = boxes(ids.length);
  for (const [k, id] of [...ids].entries()) {
    w.cx[k] = [0, 80, 160, 500, 585]['ABCDE'.indexOf(id)];
    w.cy[k] = id === 'B' ? y : 0;
    w.role[k] = 'ACD'.includes(id) ? 3 : 0;
  }
  BP.step(w, { budget: BP.begin(w, G.makeConfig({})), drivenPairSplit: true, stuckPushesDriven: true });
  return [...ids].sort().map(id => {
    const k = ids.indexOf(id);
    return [id, +w.cx[k].toFixed(4), +w.cy[k].toFixed(4)];
  });
}

function cases(y) {
  const counts = {};
  for (const ids of permutations('ABCDE')) {
    const key = JSON.stringify(solve(ids, y));
    counts[key] = (counts[key] || 0) + 1;
  }
  return counts;
}

// Слева B зажата между A и C. Справа D толкает E, при chain возникает
// дополнительный контакт E–F. Обе половины проходят один stable_tick.
function gestureTrace(chain) {
  const s = scene(), { u, r, a, b, send } = s;
  u.set_pin_weight(a, 0); u.set_pin_weight(b, 0);
  const starts = [65, 180, 295, 565, 685];
  if (chain) starts.push(795);
  const ids = starts.map(x => {
    const i = body(u, AGENT, r, x, 400, { pin: 1 });
    u.set_resize_attrs(i, true, 10, 10, 1500, 1000);
    return i;
  });
  for (const [k, x] of [[3, 600], [2, 260], [0, 100]]) {
    send('down', k, starts[k], 366, 10);
    send('move', k, x, 366, 60);
  }
  return report(s, ids);
}

// Полный такт. Вклад в укладку виден только внутри расчёта целей.
function handoff(kind) {
  const { u, a, b, d, director, engine, send, fullTick } = scene();
  const events = [], frames = [];
  engine.onPriorityChanged = (_, { i, reason }) => events.push(['priority', i, reason]);
  engine.onNodeResized = (_, { i, w, h }) => events.push(['resize', i, w, h]);
  function record(phase) {
    const bodies = [a, b].map(i => ({
      i, gen: u.gen[i], grabs: director.bodyFor(i)?.grabs.size ?? 0,
      instant: u.instant_get_node_place(i), layout: u.is_layout_priority(i),
      pin: u.get_pin_weight(i), weight: u.get_pin_effective_weight(i),
      target: director._targetWorldBox(i, []), fact: director._factWorldBox(i, []),
      velocity: [u.get_fact_vel_x(i), u.get_fact_vel_y(i)]
    }));
    const roots = [...new Set(bodies.filter(p => p.layout).map(p => u.rootOfBody(p.i)))];
    frames.push({ phase, current: u.get_priority_body(), roots, bodies, events: events.slice() });
  }
  const stabilize = d.stabilize_nodes_targets_calculation;
  d.stabilize_nodes_targets_calculation = function (did) {
    record('layout');
    return stabilize.call(this, did);
  };
  const resize = kind === 'resize', y = resize ? 200 : 137;
  const left = resize ? 75 : kind === 'overlap' ? 360 : 240;
  const right = resize ? 730 : kind === 'overlap' ? 440 : 560;
  send('down', 1, resize ? 100 : 200, y, 10); send('down', 2, resize ? 700 : 600, y, 20);
  send('move', 1, left, y, 60); send('move', 2, right, y, 70);
  fullTick(); record('held');
  send('up', 2, right, y, 100); send('up', 1, left, y, 110);
  fullTick(); record('ending');
  fullTick(); record('released');
  return frames;
}

// Раздельно считаем такт, комнату и внутренние шаги решателя. Эти
// наблюдатели работают только на численном стенде, вне замеров времени.
function counters() {
  const {send, input, director, d, u, fullTick, actions} = scene();
  const picks = G.ResizeHit.pick, up = input._up, solve = director._physStep;
  const stabilize = d.stabilize_nodes_targets_calculation;
  const counts = {picks: 0, cancels: {}, frames: [], layouts: [], actions};
  G.ResizeHit.pick = function (...args) { counts.picks++; return picks(...args); };
  input._up = function (e, reason) {
    if (reason !== 'up' && this.pointers.has(e.pointerId)) {
      counts.cancels[reason] = (counts.cancels[reason] || 0) + 1;
    }
    return up.call(this, e, reason);
  };
  director._physStep = function (group) {
    solve.call(this, group);
    const {room, result, P} = group;
    const groups = new Set(), reverted = new Set();
    if (result.independent) for (let k = 0; k < P.n; k++) if (!P.role[k]) {
      const id = BP.movementGroup(P, k);
      groups.add(id);
      if (P._touch[k] === 2) reverted.add(id);
    }
    counts.frames.at(-1).steps.push({room, groups: groups.size, revertedGroups: reverted.size,
      iterations: result.iters || 0, revertedBodies: result.reverted || 0, stop: result.stop});
  };
  d.stabilize_nodes_targets_calculation = function (did) {
    counts.layouts.push({frame: counts.frames.length, priority: u.get_priority_body(), handedOff: [...u._layoutPriority]});
    return stabilize.call(this, did);
  };
  function frame() {
    counts.frames.push({held: director.grabs.size, steps: []});
    fullTick();
  }
  try {
    send('down', 1, 100, 200, 1);
    send('down', 2, 300, 200, 2);
    send('down', 3, 700, 200, 3);
    for (let f = 0; f < 3; f++) {
      for (let k = 1; k <= 20; k++) {
        const t = 20 + f * 20 + k;
        send('move', 1, 110 - t / 2, 200, t);
        send('move', 2, 290 + t / 2, 200, t);
        send('move', 3, 690 + t / 2, 200, t);
      }
      frame();
    }
    send('cancel', 1, 70, 200, 82);
    send('up', 2, 331, 200, 83);
    send('up', 3, 735, 200, 84);
    frame(); frame();
    send('down', 4, 930, 390, 90);
    send('lostpointercapture', 4, 930, 390, 92);
    frame();
    const st = director.stats;
    return {...counts, movesIncludingUp: st.move, merged: st.moveОбъединено, throttled: st.moveДроссель,
      writes: st.moveПрименено, roomIterations: st.физИтераций, live: input.pointers.size};
  } finally { G.ResizeHit.pick = picks; input.dispose(); }
}

function latency() {
  const { send, tick } = scene(), ms = [];
  send('down', 21, 200, 137, 100);
  for (let k = 0; k < 1100; k++) {
    const start = performance.now();
    send('move', 21, 200 + k % 20, 137, 116 + 16 * k);
    tick();
    if (k >= 100) ms.push(performance.now() - start);
  }
  return ms.sort((a, b) => a - b)[949];
}

console.log(JSON.stringify({
  two: run([['down', 21, 200, 137, 100], ['down', 33, 600, 137, 110], ['move', 33, 610, 137, 133],
    ['move', 33, 630, 137, 166], ['up', 21, 200, 137, 180]]),
  three: run([['down', 11, 100, 200, 101], ['down', 22, 300, 200, 111], ['down', 33, 930, 310, 121],
    ['move', 11, 80, 200, 150], ['move', 22, 340, 200, 162], ['move', 33, 960, 325, 190]]),
  pan: still(false), zoom: still(true), speed21: trail(),
  visits: reassign(), childFirst: nested(true), parentFirst: nested(false),
  rawSlots: { free: solve('DE', 0), jam: cases(0), escape: cases(10) },
  gestures: { single: resizeTrace(false), edges: resizeTrace(true), jam: gestureTrace(false),
    chain: gestureTrace(true), roots: roomTrace(false), nested: roomTrace(true), reuse: reuseTrace() },
  handoff: Object.fromEntries(['free', 'overlap', 'resize'].map(kind => [kind, handoff(kind)])),
  counters: counters(), moveAndTickMsP95: latency(),
}, null, 2));
