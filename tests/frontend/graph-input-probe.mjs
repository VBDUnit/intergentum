// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// node tests/frontend/graph-input-probe.mjs
// Диагностика ограничений e9ba30ba. Старые ошибки не являются условиями успеха тестов.
import { G, GUI, ROOM, body, boxes, BP, world } from './graph-fixture.mjs';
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

function directors() {
  const { send, tick, d, u, camera, b } = scene();
  const other = new G.Director(u, d, camera);
  send('down', 21, 200, 137, 100);
  const p = { sx: 600, sy: 137, buttons: 1, type: 'mouse', id: 33, timeStamp: 110 };
  other.down(p);
  other.move({ ...p, sx: 646, timeStamp: 160 }, { force: true });
  const held = u.instant_get_node_place(b);
  send('up', 21, 200, 137, 180);
  tick(); tick();
  return { held, after: u.instant_get_node_place(b), expected: held };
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

function wheel() {
  const { input, a, b, camera } = scene();
  camera.setViewport(160, 120);
  camera.pan(-120, -140);
  const first = input._wheelCameraLatched(a, { timeStamp: 100, pointerId: 21 });
  camera.setViewport(1200, 650);
  camera.pan(120, 140);
  return [first, input._wheelCameraLatched(b, { timeStamp: 110, pointerId: 33 })];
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
  directors: directors(), pan: still(false), zoom: still(true), speed21: trail(), wheelIsCamera: wheel(),
  visits: reassign(), childFirst: nested(true), parentFirst: nested(false),
  free: solve('DE', 0), jam: cases(0), escape: cases(10), moveAndTickMsP95: latency(),
}, null, 2));
