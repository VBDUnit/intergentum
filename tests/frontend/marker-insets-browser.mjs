// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Браузерный стенд — проверяет штатный вывод маркеров движка.
export async function testMarkerInsets(check) {
  const host = document.createElement('div');
  host.style.cssText = 'position:relative;width:800px;height:600px';
  document.body.append(host);
  const engine = Intergentum.graph.createEngine({ autoRun: false, startScenario: false, hostLifecycle: true,
    config: { debugHud: false, enableAnimations: false, assetsBase: '/static/vendor/engine/assets/' } });
  engine.attach(host);
  const ov = engine.overlay, d = engine.demiurge, u = engine.universe, cam = engine.camera;
  const step = () => engine.step(1 / 60);
  const pose = h => ov._mkA[ov._slot(h)];
  const at = (x, y) => ({ at: [cam.x + x / cam.scale, cam.y + y / cam.scale] });
  const marker = (target, opts = {}) => ov.addMarker({ target, asset: 'test-static-arrow', fade: false, ...opts });
  ov.defineMarkerStyle('test-static-arrow', { frames: ['assets/overlay/marker/arrow_w.png'], size: [36, 28], pivot: [1, 0.5] });
  let room, body;
  d.enqueue({ op: 'exec', run() {
    room = d.spawnRoom({ activityId: 'marker_room', label: 'room', instant: true });
    body = d.spawn({ preset: 'agent', roomId: room, activityId: 'marker_agent', label: 'agent', instant: true });
  } });
  try {
    step();
    const assets = ['intergentum-scene', 'test-static-arrow'].map(name => ov.assets[ov.assetByName.get(name)]);
    for (let i = 0; i < 120 && !assets.every(a => a.have === a.need); i++) await new Promise(requestAnimationFrame);
    check(assets.every(a => a.have === a.need), 'marker assets ready');
    const r = [0, 0, 0, 0], k = 0.25;
    check(engine.dom.bodyWorldRect(u, room, r), 'root room has a rendered frame');
    engine.flyToPoint((r[0] + r[2]) / 2 - (650 - 400) / k, (r[1] + r[3]) / 2, 0, k);
    step();
    check((r[0] - cam.x) * k > 500 && (r[2] - cam.x) * k < 800, 'room is in the future panel area');
    const camera = [cam.x, cam.y, cam.scale];
    const cameraIsFixed = () => cam.x === camera[0] && cam.y === camera[1] && cam.scale === camera[2];
    const card = engine.dom.cards.get(body);
    check(card && !pose(ov._mkAutoH).opT, 'room visible with the panel closed');

    engine.setViewInsets({ right: 300 });
    step();
    check(pose(ov._mkAutoH).opT === 1 && pose(ov._mkAutoH).x === 476, 'covered scene arrow at the open edge');
    check(cameraIsFixed() && engine.dom.cards.get(body) === card && engine.isOnScreen(body), 'camera and body renderer keep their geometry');

    const nodeArrow = marker(body, { separate: false });
    const pointArrow = marker(at(650, 300), { separate: false });
    const farArrow = marker(at(950, 300), { separate: false });
    step();
    for (const h of [nodeArrow, pointArrow, farArrow]) {
      check(pose(h).opT === 1 && pose(h).x === 476 && pose(h).edge, 'node or point points from the open edge');
    }
    check(pose(farArrow).k < pose(pointArrow).k && pose(pointArrow).k < 1, 'distance scale uses the open edge');
    ov.remove(nodeArrow);
    ov.remove(farArrow);
    ov.setMarker(pointArrow, { separate: true });
    const second = marker(at(650, 300));
    step();
    check(pose(pointArrow).x === 476 && pose(second).x === 476 && Math.abs(pose(pointArrow).y - pose(second).y) >= 40,
      'overlapping arrows separate along the open edge');
    ov.remove(second);

    engine.cfg.overlayAutoMarker = false;
    engine.wakeUpDude();
    const now = performance.now();
    engine.frame(now);
    check(engine.idleState(now).sleeping, 'graph is resting before panel resize');
    engine.setViewInsets({ right: 300 });
    check(!engine.frame(now + 1), 'same panel width leaves the tick throttled');
    engine.setViewInsets({ right: 250 });
    check(engine.frame(now + 2) && pose(pointArrow).x === 526 && cameraIsFixed(), 'resize wakes a resting frame at the new edge');

    const view = engine._view, frame = ov.frame, rect = Element.prototype.getBoundingClientRect;
    const measurements = ['offsetWidth', 'offsetHeight'].map(name => [name, Object.getOwnPropertyDescriptor(HTMLElement.prototype, name)]);
    let viewCount = 0;
    engine._view = function () { viewCount++; return view.call(this); };
    ov.frame = function (...args) {
      const rejectRead = () => { throw Error('unexpected layout read in a static marker frame'); };
      Element.prototype.getBoundingClientRect = rejectRead;
      for (const [name, descriptor] of measurements) Object.defineProperty(HTMLElement.prototype, name, { ...descriptor, get: rejectRead });
      try { return frame.apply(this, args); }
      finally {
        Element.prototype.getBoundingClientRect = rect;
        for (const [name, descriptor] of measurements) Object.defineProperty(HTMLElement.prototype, name, descriptor);
      }
    };
    try { step(); } finally { engine._view = view; ov.frame = frame; }
    check(viewCount === 1 && ov.stats.записей === 0, 'one bounds calculation and no overlay DOM writes for unchanged geometry');

    engine.setViewInsets({ left: 40, right: 250, top: 60, bottom: 30 });
    const left = marker(at(0, 300));
    step();
    check(pose(left).x === 64 && pose(left).ray < -3, 'left inset and open center determine the arrow pose');
    ov.remove(left);
    const mouse = { sx: pose(pointArrow).x - 10, sy: pose(pointArrow).y };
    const hit = ov.hitTest(mouse.sx, mouse.sy);
    check(hit?.h === pointArrow && hit.click, 'arrow at panel edge remains clickable');
    let clicked;
    engine.onOverlayClick = h => { clicked = h; };
    ov.click(hit, mouse);
    check(clicked === pointArrow && engine._fly, 'click starts the normal camera flight');
    engine.cancelFly();

    engine.setViewInsets({});
    step();
    check(!pose(pointArrow).opT && cameraIsFixed(), 'panel close hides the arrow for the now visible point');
    check(engine.debug.check().length === 0 && !u._halted && !u.stats.nanTrap, 'engine invariants after marker changes');
  } finally {
    engine.detach();
    host.remove();
  }
}
