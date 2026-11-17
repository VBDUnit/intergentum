// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Настоящие I/P-кадры → зеркало → binding → штатный движок и декодированные PNG.
import { createGraphBinding } from '../../modules/gui/frontend/src/views/graph/graph-binding.js';
import { createLoopEffects, MIN_LOOP_EFFECT_MS } from '../../modules/gui/frontend/src/views/graph/loop-effects.js';
import { createWorld, takeChanges } from '../../modules/gui/frontend/src/world/world.js';
import { applyFrameBytes } from '../../modules/gui/frontend/src/world/apply.js';
import { encodeBlock } from '../../modules/gui/frontend/src/stream/codec078/writer.js';
import { toDict } from '../../modules/gui/frontend/src/stream/command/codec.js';
import * as B from '../../modules/gui/frontend/src/stream/frame/build.js';

const results = [];
const check = (ok, text) => { if (!ok) throw Error(text); results.push(text); };
const frame = () => new Promise(requestAnimationFrame);
async function run() {
  const base = '/modules/gui/frontend/vendor/engine/';
  for (const path of (await (await fetch(base + 'SCRIPTS.txt')).text()).trim().split('\n')) {
    await new Promise((resolve, reject) => {
      const script = document.createElement('script'); script.src = base + path.trim();
      script.onload = resolve; script.onerror = reject; document.head.append(script);
    });
  }
  const host = document.createElement('div');
  host.style.cssText = 'position:relative;width:1000px;height:700px'; document.body.append(host);
  const engine = R26.createEngine({ autoRun: false, startScenario: false, hostLifecycle: true,
    config: { debugHud: false, accessValidator: true, assetsBase: base + 'assets/' } });
  engine.attach(host);
  let world = createWorld(), serial = 0, now = 0;
  const watchers = new Set(), A = {};
  const mirror = { A, get byId() { return world.byId; },
    watch(fn) { watchers.add(fn); return () => watchers.delete(fn); }, listen() { return () => {}; }, freed() {} };
  const binding = createGraphBinding(engine, mirror);
  const effects = createLoopEffects(engine, binding, mirror, { wake: () => engine.wakeUpDude() });
  async function publish(records, kind = 'P') {
    if (kind === 'I') world = createWorld();
    const number = ++serial;
    check((await applyFrameBytes(world, encodeBlock([B.header({ kind, number, base: kind === 'I' ? null : number - 1, timeUs: number }), ...records]))).ok, kind + ' frame');
    const changes = takeChanges(world);
    Object.assign(A, world.A, { present: world.A.used,
      meta: world.A.meta.map(meta => meta ? [...meta.values()].map(v => [v.area, v.name, v.owner, v.value]) : []) });
    for (const fn of watchers) fn({ world: kind === 'I', resets: kind === 'I', created: changes.acts, attr: changes.acts, died: [], gone: [] });
  }
  const tick = () => { binding.flush(); engine.frame(performance.now()); effects.sync(now); };
  const stage = state => B.metaSetRec('activity', 'agent', 'semilocal', 'loop_guard.stage', 'loop_guard', toDict({ state, incident: 1 }));
  const sprite = () => {
    const ov = engine.overlay;
    for (let i = 0; i < ov.liveN; i++) { const s = ov.live[i]; if (ov.assets[ov.asset[s]]?.name === 'fmaos-dizzy-stars') return s; }
    return -1;
  };
  try {
    await publish([
      B.activity({ id: 'room', kind: 'room', rootId: 'agent', createdUs: 1 }),
      B.activity({ id: 'agent', kind: 'agent', room: 'room', emitter: 'room', createdUs: 1 }),
    ], 'I');
    for (let i = 0; i < 180; i++) { binding.flush(); engine.step(1 / 60); }
    // Оба изменения успели до следующего кадра графа, картинки ещё не загружены.
    await publish([stage('looping'), B.metaSetRec('activity', 'agent', 'semilocal', 'loop_incidents_count', 'loop_guard', 1)]);
    await publish([stage('healed')]);
    const deadline = performance.now() + 10000;
    while (sprite() < 0) { if (performance.now() > deadline) throw Error('stars load deadline'); await frame(); tick(); }
    for (let i = 0; i < 10; i++) { await frame(); tick(); }
    const ov = engine.overlay, slot = sprite(), body = binding.nodeOfActivity('agent');
    check(ov.bA[slot] === body, 'sprite bound to agent');
    check(ov.views[slot]?.parts[0]?.el, 'decoded atlas rendered in DOM');
    const image = ov.views[slot].parts[0].el;
    const initialFrame = image.style.backgroundPosition;
    const animationDeadline = performance.now() + 2000;
    while (image.style.backgroundPosition === initialFrame && performance.now() < animationDeadline) { await frame(); tick(); }
    check(image.style.backgroundPosition !== initialFrame, 'raster atlas advances frames');
    const node = engine.dom.cards.get(body);
    const swayDeadline = performance.now() + 3000;
    while (!(node && Math.abs(node._rot) > 0) && performance.now() < swayDeadline) { await frame(); tick(); }
    check(node && Math.abs(node._rot) > 0, 'real card sways: ' + JSON.stringify({ card: !!node, rot: node?._rot, fx: engine.nodeFx.stats }));
    for (const theme of ['dark', 'light']) {
      engine.setTheme(theme); for (let i = 0; i < 4; i++) tick();
      check(image.style.backgroundImage.includes(`dizzy-stars-${theme}.png`), theme + ' raster selected');
      const rect = [0, 0, 0, 0];
      check(ov._bodyScreenRect(engine.universe, engine.camera, engine.dom, body, engine.universe.gen[body], rect), 'agent screen rectangle');
      check(ov.aabb[slot * 4 + 3] <= rect[1] - 5.9, 'entire sprite above head: ' + theme);
    }
    const camera = engine.getCamera(), width = ov.aabb[slot * 4 + 2] - ov.aabb[slot * 4];
    engine.flyToPoint(camera.cx, camera.cy, 0, camera.k * 0.8); tick(); tick();
    check(Math.abs((ov.aabb[slot * 4 + 2] - ov.aabb[slot * 4]) / width - 0.8) < 0.01, 'sprite follows node zoom');
    host.style.width = '800px'; await frame(); tick();
    check(sprite() === slot && ov.isLive(ov._handle(slot)), 'resize retains one sprite');
    now = MIN_LOOP_EFFECT_MS - 1; tick(); check(sprite() >= 0, 'short incident lasts at least two seconds');
    now = MIN_LOOP_EFFECT_MS; tick(); check(sprite() < 0, 'short incident ends after two seconds');
    tick(); // removeNodeEffect(now=true) сбрасывает вид на ближайшем кадре движка.
    check(engine.nodeFx.live.length === 0, 'sway removed with stars');
    await publish([stage('treating')]); tick(); tick(); check(sprite() >= 0, 'treating catches coalesced looping');
    await publish([
      B.activity({ id: 'room', kind: 'room', rootId: 'parent', createdUs: 1 }),
      B.activity({ id: 'parent', kind: 'agent', room: 'room', emitter: 'room', createdUs: 1 }),
      B.activity({ id: 'nested', kind: 'room', room: 'room', emitter: 'parent', rootId: 'agent', createdUs: 1 }),
      B.activity({ id: 'agent', kind: 'agent', room: 'nested', emitter: 'nested', createdUs: 1,
        meta: B.meta([['semilocal', 'loop_guard.stage', 'loop_guard', toDict({ state: 'looping', incident: 2 })]]) }),
    ], 'I');
    for (let i = 0; i < 180; i++) { binding.flush(); engine.step(1 / 60); effects.sync(now); }
    const nested = binding.nodeOfActivity('agent'), nestedSlot = sprite(), rect = [0, 0, 0, 0];
    const scale = R26.math.getWorldScale(engine.universe, nested);
    check(nestedSlot >= 0 && ov.bA[nestedSlot] === nested, 'active same-id agent survives replacement into nested room');
    check(ov._bodyScreenRect(engine.universe, engine.camera, engine.dom, nested, engine.universe.gen[nested], rect) &&
      ov.aabb[nestedSlot * 4 + 3] <= rect[1] - 5.9, 'nested sprite stays above head');
    check(Math.abs((ov.aabb[nestedSlot * 4 + 2] - ov.aabb[nestedSlot * 4]) - 160 * engine.camera.scale * scale) < 0.01,
      'nested sprite follows world scale');
    await publish([], 'I'); tick(); tick(); check(sprite() < 0, 'world replacement removes stars');
    check(engine.debug.check().length === 0, 'engine invariants');
  } finally { effects.destroy(); binding.destroy(); engine.detach(); host.remove(); }
  check(watchers.size === 0, 'unmount removes subscriptions');
}
globalThis.contentTestDone = run().then(() => ({ ok: true, results }), error => ({ ok: false, error: error.stack, results }))
  .then(value => { document.querySelector('#results').textContent = JSON.stringify(value); return value; });
