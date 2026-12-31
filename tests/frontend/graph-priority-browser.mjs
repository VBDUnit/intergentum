// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Проверяем именно видимый порядок между разными CSS-контекстами комнат.
export function testGraphPriority(check) {
  const host = document.createElement('div');
  host.style.cssText = 'position:fixed;left:0;top:0;width:800px;height:600px;z-index:10000';
  document.body.append(host);
  const G = Intergentum.graph, e = G.createEngine({ autoRun: false, startScenario: false, hostLifecycle: true,
    config: { debugHud: false, enableAnimations: false, assetsBase: '/static/vendor/engine/assets/',
      cameraStartOnGui: false, directorAutoPins: false } });
  e.attach(host);
  const { director, camera, universe: u, demiurge: d, dom } = e;
  const step = () => e.step(1 / 60);
  const ids = [], roots = [];
  d.enqueue({ op: 'exec', run() {
    for (let k = 0; k < 2; k++) {
      const room = d.spawnRoom({ label: 'room' + k, instant: true });
      roots.push(room);
      for (let j = 0; j < 2; j++) {
        const i = d.spawn({ preset: 'agent', roomId: room, label: 'card' + j, instant: true });
        ids.push(i);
      }
    }
  } });
  try {
    step();
    e.flyToPoint(400, 300, 0, 1);
    for (const i of ids) {
      u.set_resize_attrs(i, true, 10, 10, 1500, 1000);
      u.instant_set_node_place(i, 400, 300, 240, 160);
    }
    step();
    const [a, b, c, other] = ids;
    const point = id => ({ id, sx: 400, sy: 235, buttons: 1, timeStamp: 10 });
    const down = i => director.down(point(i), { pick: { body: i, hit: { zone: 'move' } } });
    const verify = expected => {
      const cards = ids.map(i => dom.cards.get(i));
      for (const i of expected) {
        const el = dom.cards.get(i);
        const r = el.getBoundingClientRect();
        check(Math.abs(r.left - 280) < .6 && Math.abs(r.top - 220) < .6, 'lifting changed screen geometry ' + r.left + ',' + r.top);
        el.style.pointerEvents = 'auto';
      }
      const order = document.elementsFromPoint(400, 235).filter(el => cards.includes(el)).map(el => el._body);
      check(expected.every((i, k) => order[k] === i), 'actual stacking ' + order + ' expected ' + expected);
      check(G.ResizeHit.pick(u, camera, 400, 235)?.body === expected[0], 'hit differs from paint');
    };
    down(b); down(c); down(a);
    e.setPriority(other);
    step();
    verify([a, c, b, other]);
    director.up(point(a)); step(); step();
    verify([c, b, other]);
    check(dom.roomEls.get(roots[0]).style.zIndex, 'shared room lowered too soon');
    director.up(point(c)); director.up(point(b));
    e.setPriority(null);
    step(); step();
    check(ids.every(i => !dom.cards.get(i)?.style.zIndex) && roots.every(i => !dom.roomEls.get(i)?.style.zIndex),
      'stale priority after release');
    check(!host.querySelector('.eng-foreground-room'), 'stale transform after release');
  } finally { e.detach(); host.remove(); }
}
