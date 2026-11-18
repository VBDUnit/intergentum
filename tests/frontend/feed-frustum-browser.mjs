// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
import { createGraphBinding } from '../../modules/gui/frontend/src/views/graph/graph-binding.js';
import { installNodeContent } from '../../modules/gui/frontend/src/views/graph/node-content.js';
import { Ticker } from '../../modules/gui/frontend/vendor/controls/l1/ticker.js';
import { createWorld, takeChanges } from '../../modules/gui/frontend/src/world/world.js';
import { applyFrameBytes } from '../../modules/gui/frontend/src/world/apply.js';
import { encodeBlock } from '../../modules/gui/frontend/src/stream/codec078/writer.js';
import * as B from '../../modules/gui/frontend/src/stream/frame/build.js';

function check(condition, description) { if (!condition) throw Error(description); }

export async function testFeedFrustum(host) {
  const base = '/modules/gui/frontend/vendor/engine/';
  for (const path of (await (await fetch(base + 'SCRIPTS.txt')).text()).trim().split('\n')) {
    const script = document.createElement('script');
    script.src = base + path.trim();
    await new Promise((resolve, reject) => { script.onload = resolve; script.onerror = reject; document.head.append(script); });
  }
  host.style.cssText = 'position:relative;width:760px;height:550px';
  const engine = R26.createEngine({ autoRun: false, startScenario: false, hostLifecycle: true,
    config: { debugHud: false, assetsBase: base + 'assets/' } });
  engine.attach(host);
  const world = createWorld(), A = {}, watchers = new Set();
  const mirror = { A, byId: world.byId, watch(fn) { watchers.add(fn); return () => watchers.delete(fn); },
    listen() { return () => {}; }, freed() {} };
  const binding = createGraphBinding(engine, mirror);
  const messages = Array.from({ length: 100 }, (_, i) => ({
    id: 'row-' + i, author: 'agent', nature: 'agent', name: 'agent', chars: 7, meta: {},
    chunks: [{ type: 'probe-content', id: 'frustum-' + i, height: 36, placeholder: i === 40 ? 670 : 36 }],
  }));
  let acquired = 0, released = 0;
  const content = installNodeContent(engine, mirror, { feeds: {
    who: () => ({ nature: 'agent', name: 'agent' }),
    phaseOf: () => null, failureOf: () => null, watchActivity: () => () => {},
    acquire() { acquired++; return { ready: true, attach(sink) { sink.reset(messages); return () => {}; } }; },
    release() { released++; },
  } });
  const getFeed = () => content.contentOf('agent')?.view.feed;
  async function frames(count, before = () => {}) {
    for (let i = 0; i < count; i++) {
      before(); binding.flush(); engine.step(1 / 60);
      Ticker.request(); await new Promise(requestAnimationFrame);
    }
  }
  try {
    const records = [B.header({ kind: 'I', number: 1, base: null, timeUs: 1 }),
      B.activity({ id: 'room', kind: 'room', rootId: 'agent', createdUs: 1 }),
      B.activity({ id: 'agent', kind: 'agent', room: 'room', emitter: 'room', createdUs: 1 })];
    check((await applyFrameBytes(world, encodeBlock(records))).ok, 'apply frame');
    const changes = takeChanges(world);
    Object.assign(A, world.A, { present: world.A.used, meta: world.A.meta.map(() => []) });
    for (const fn of watchers) fn({ world: true, resets: true, created: changes.acts, attr: [], died: [], gone: [] });
    for (let i = 0; i < 180; i++) { binding.flush(); engine.step(1 / 60); }
    const body = binding.nodeOfActivity('agent'), pos = [0, 0];
    R26.math.getWorldPos(engine.universe, body, pos);
    engine.flyToPoint(pos[0], pos[1], 0, 1);
    await frames(15);
    const f = getFeed();
    check(f && f.lod === 2 && f.reel.count === 100, 'graph acquired feed through GUI provider');
    f.reel.scrollToPixel(40 * 40); await frames(16);
    const entered = f.debugScroll();
    f.reel.scrollBy(180); await frames(8);
    const before = f.captureView();
    check(before.ids[0] === 'row-40' && before.anchorY < -150 && !before.stick, 'reading within tall row: ' + JSON.stringify({before, entered, acquired, released, geometry:f.debugScroll()}));
    const camera = engine.getCamera();
    const releasedBefore = released;
    engine.flyToPoint(camera.cx + 50000, camera.cy, 0, camera.k);
    await frames(18);
    check(!getFeed() && released > releasedBefore, 'frustum releases the real node control');
    engine.flyToPoint(camera.cx, camera.cy, 0, camera.k);
    await frames(25);
    const restored = getFeed()?.captureView();
    check(restored?.ids[0] === before.ids[0] && Math.abs(restored.anchorY - before.anchorY) < 1, 'return preserves reading position');
    check(acquired >= 2, 'GUI reacquired the feed');
    getFeed().reel.scrollToEnd();
    await frames(20);
    check(getFeed().captureView().stick, 'feed reaches tail before frustum exit');
    engine.flyToPoint(camera.cx + 50000, camera.cy, 0, camera.k);
    await frames(18);
    check(!getFeed(), 'tail node released offscreen');
    engine.flyToPoint(camera.cx, camera.cy, 0, camera.k);
    await frames(25);
    check(getFeed()?.captureView().stick, 'tail stays pinned when node returns');
    return { anchor: restored.ids[0], before: before.anchorY, after: restored.anchorY, tailRestored: true, acquired, released };
  } finally { content.destroy(); binding.destroy(); engine.detach(); }
}
