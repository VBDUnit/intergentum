// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
import { createGraphBinding } from '../../modules/gui/frontend/src/views/graph/graph-binding.js';
import { installNodeContent } from '../../modules/gui/frontend/src/views/graph/node-content.js';
import { Ticker } from '../../modules/gui/frontend/vendor/controls/l1/ticker.js';
import { createInputRouter } from '../../modules/gui/frontend/src/core/input-router.js';
import { createFeedView } from '../../modules/gui/frontend/src/views/feed/feed-view.js';
import { setInputPort } from '../../modules/gui/frontend/vendor/controls/l1/input.js';
import { Capture } from '../../modules/gui/frontend/vendor/controls/l1/capture.js';
import { createWorld, takeChanges } from '../../modules/gui/frontend/src/world/world.js';
import { applyFrameBytes } from '../../modules/gui/frontend/src/world/apply.js';
import { encodeBlock } from '../../modules/gui/frontend/src/stream/codec078/writer.js';
import * as B from '../../modules/gui/frontend/src/stream/frame/build.js';

function check(condition, description) { if (!condition) throw Error(description); }

export async function testFeedFrustum(host, sharedRouter) {
  const base = '/modules/gui/frontend/vendor/engine/';
  for (const path of (await (await fetch(base + 'SCRIPTS.txt')).text()).trim().split('\n')) {
    const script = document.createElement('script');
    script.src = base + path.trim();
    await new Promise((resolve, reject) => { script.onload = resolve; script.onerror = reject; document.head.append(script); });
  }
  host.style.cssText = 'position:relative;width:760px;height:550px';
  const router = sharedRouter || createInputRouter(window);
  setInputPort(document, router.port);
  const engine = Intergentum.graph.createEngine({ inputPort: router.port, autoRun: false, startScenario: false, hostLifecycle: true,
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
  const sinks = new Set();
  const feeds = {
    who: () => ({ nature: 'agent', name: 'agent' }),
    phaseOf: () => null, failureOf: () => null, watchActivity: () => () => {},
    acquire() { acquired++; return { ready: true, attach(sink) { sinks.add(sink); sink.reset(messages); return () => sinks.delete(sink); } }; },
    release() { released++; },
  };
  const content = installNodeContent(engine, mirror, { feeds });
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
    Intergentum.graph.math.getWorldPos(engine.universe, body, pos);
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
    // A second finger over an agent's open feed belongs to its content.
    const rect = getFeed().node.getBoundingClientRect();
    const cx = rect.left + rect.width / 2, cy = rect.top + rect.height / 2;
    const touch = (type, id, dx) => getFeed().node.dispatchEvent(new PointerEvent(type, {
      bubbles: true, cancelable: true, pointerType: 'touch', pointerId: id, isPrimary: id === 1,
      clientX: cx + dx, clientY: cy, button: 0, buttons: 1,
    }));
    const stationary = engine.getCamera();
    touch('pointerdown', 1, 0);
    check(engine.input.pointers.get(1)?.role === 'content', 'open feed owns touch');
    touch('pointerdown', 2, 15);
    touch('pointermove', 2, 30);
    touch('pointermove', 2, 55);
    touch('pointercancel', 1, 0);
    touch('pointercancel', 2, 55);
    const afterTouch = engine.getCamera();
    check(['cx', 'cy', 'k'].every(key => stationary[key] === afterTouch[key]) &&
      engine.input.pointers.size === 0, 'content gesture leaves camera still and releases both contacts');
    await parallelFeeds(engine, router, content.contentOf('agent').view, feeds, sinks, frames);
    return { anchor: restored.ids[0], before: before.anchorY, after: restored.anchorY, tailRestored: true, acquired, released };
  } finally {
    content.destroy(); binding.destroy(); engine.detach();
    if (!sharedRouter) { router.dispose(); setInputPort(document, null); }
  }
}

async function parallelFeeds(engine, router, view, feeds, sinks, frames) {
  const panel = createFeedView(feeds);
  panel.el.style.cssText = 'position:fixed;inset:10px auto auto 4px;width:175px;height:340px;z-index:10000';
  document.body.append(panel.el);
  panel.bind('agent');
  panel.onShow('panel/agent', {lod: 2});
  const src = router.connect(), p = src.pointer(1), q = src.pointer(2);
  const node = view.feed, side = panel.feed;
  const center = r => ({clientX: r.left + r.width / 2, clientY: r.top + r.height / 2});
  const wheel = (device, feed, deltaY, deltaMode = 0) => device.send({
    type: 'wheel', buttons: 0, ...center(feed.node.getBoundingClientRect()), deltaX: 0, deltaY, deltaMode,
  });
  const mouse = (device, type, at, dy = 0) => device.send({type, button: 0,
    buttons: type === 'pointerup' ? 0 : 1, ...at, clientY: at.clientY + dy});
  const camera = () => { const {cx, cy, k} = engine.getCamera(); return [cx, cy, k].join(); };
  try {
    await frames(10);
    side.reel.scrollToPixel(800);
    await frames(8);
    const start = camera(), a = node.reel.winY, b = side.reel.winY;
    check(wheel(p, node, -3, 1) && wheel(q, side, 32), 'each wheel routed to a view');
    check(node.reel.winY === a - 3 * node._lineHeight && side.reel.winY === b + 32, 'opposite line and pixel steps');
    wheel(p, node, 500);
    await frames(5);
    check(!node.reel.canScroll(1) && wheel(p, node, 35) && camera() === start, 'same series stops at edge');
    const event = {target: node.node, deltaY: 1};
    check(!view.canScroll({...event, pointerId:q.key}) && view.canScroll({...event, pointerId:p.key}),
      'other pointer has no history at this edge');
    wheel(p, side, 1);
    check(!view.canScroll({...event, pointerId:p.key}), 'leaving the node clears only its wheel series');
    node.reel.scrollToRank(35);
    await frames(6);
    const pos = center(node.scrollbarRect().thumb);
    const slot = node.node.closest('[data-intergentum-slot]');
    const edge = slot.getBoundingClientRect();
    node.node.dispatchEvent(new PointerEvent('pointermove', {bubbles:true, pointerType:'mouse', pointerId:41,
      clientX:edge.right - 1, clientY:pos.clientY + 60}));
    check(slot.hasAttribute('data-eng-edge') && getComputedStyle(slot).pointerEvents === 'auto',
      'native resize hover keeps slot interactive for another pointer');
    check(mouse(p, 'pointerdown', pos) && node._sb.dragging && Capture.isHeld(node._sb.node),
      'thumb wins on node edge ' + JSON.stringify([pos, document.elementFromPoint(pos.clientX,pos.clientY)?.className]));
    check(!mouse(q, 'pointerdown', pos), 'second press cannot take a held thumb');
    mouse(q, 'pointerup', pos);
    const y = node.reel.winY, s = side.reel.winY;
    wheel(q, node, -100);
    node.node.dispatchEvent(new WheelEvent('wheel', {bubbles:true, cancelable:true, deltaY:-50, ...pos}));
    wheel(q, side, 24);
    check(node._sb.dragging && node.reel.winY === y && side.reel.winY === s + 24, 'only free view scrolls');
    const top = node.scrollbarRect().thumb.top;
    mouse(p, 'pointermove', pos, -18);
    for (const sink of sinks) sink.append([{id:'next', author:'agent', nature:'agent', meta:{}, chars:1,
      chunks:[{type:'probe-content', id:'next', height:36, placeholder:36}]}]);
    await frames(6);
    check(Math.abs(node.scrollbarRect().thumb.top - top + 18) < 1 && camera() === start,
      'append preserves captured geometry and camera');
    const other = center(side.scrollbarRect().thumb);
    check(mouse(q, 'pointerdown', other) && side._sb.dragging, 'two views drag independently');
    view.onLODChanged(1);
    check(!node._sb.dragging && !Capture.isHeld(node._sb.node) && router.captures === 1 && side._sb.dragging,
      'LOD releases only the hidden thumb');
    view.onLODChanged(2);
    check(!mouse(p, 'pointerup', pos) && side._sb.dragging, 'late up cannot finish another gesture');
    panel.onHide();
    check(!router.captures && !side._sb.dragging, 'hiding panel releases last capture');
    await frames(4);
    const before = node.reel.winY;
    node.node.dispatchEvent(new WheelEvent('wheel', {bubbles:true, cancelable:true, ctrlKey:true,
      deltaY:-30, ...center(node.node.getBoundingClientRect())}));
    check(node.reel.winY === before && camera() !== start, 'native pinch zooms without scrolling the feed');
  } finally { src.close(); panel.destroy(); panel.el.remove(); }
}
