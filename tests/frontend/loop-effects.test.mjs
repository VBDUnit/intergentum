// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Оформление болезни: короткий инцидент, пропущенная стадия, смена тела/мира и запоздалая загрузка.
import assert from 'node:assert/strict';
import { createLoopEffects, LOOP_FADE_MS } from '../../modules/gui/frontend/src/views/graph/loop-effects.js';
import { KIND, AF } from '../../modules/gui/frontend/src/world/world.js';
import { toDict } from '../../modules/gui/frontend/src/stream/command/codec.js';

function scene() {
  let watch, resolveAsset;
  const calls = [], sprites = new Set(), bodies = new Map([['agent', 7]]);
  const A = { id: ['agent'], kind: [KIND.AGENT], flags: [AF.ALIVE], meta: [[]] };
  const mirror = { A, byId: new Map([['agent', 0]]), watch(fn) { watch = fn; return () => { watch = null; }; } };
  let handle = 0;
  const engine = {
    overlay: {
      defineAsset(name, spec) { calls.push(['asset', name, spec]); },
      addSprite(spec) { const h = ++handle; sprites.add(h); calls.push(['sprite', h, spec]); return h; },
      fade(h, to, ms) { calls.push(['fade', h, to, ms]); },
      remove(h) { sprites.delete(h); calls.push(['remove-sprite', h]); },
      isLive(h) { return sprites.has(h); },
    },
  };
  const asset = { lods: [{ size: [800, 400], src: { w: 'dark.png', b: 'light.png' }, cols: 3, rows: 5 }],
    frames: 15, fps: 6.25, loop: true, pivot: [0.5, 1] };
  const effects = createLoopEffects(engine, { nodeOfActivity(id) { return bodies.get(id) ?? -1; } }, mirror,
    { wake() {}, loadStars: () => new Promise(resolve => { resolveAsset = resolve; }) });
  function change(state, count = 1, incident = count) {
    A.meta[0] = [['semilocal', 'loop_incidents_count', 'loop_guard', count]];
    if (state) A.meta[0].push(['semilocal', 'loop_guard.stage', 'loop_guard', toDict({ state, incident })]);
    watch({ attr: [0], created: [], died: [], gone: [] });
  }
  return { effects, calls, A, mirror, bodies, sprites, change,
    tick(t) { effects.sync(t); },
    reset() { watch({ world: true, resets: true }); },
    die() { A.flags[0] = 0; watch({ died: [0] }); },
    async ready() { resolveAsset(asset); await Promise.resolve(); await Promise.resolve(); },
  };
}

{
  const s = scene();
  s.change('looping'); await s.ready(); s.tick(0);
  const [, handle, sprite] = s.calls.find(c => c[0] === 'sprite');
  const fades = () => s.calls.filter(c => c[0] === 'fade');
  assert.deepEqual(sprite.anchor, [0.5, -0.025]);
  assert.deepEqual(sprite.size, [1, 0.5]);
  assert.equal(sprite.sizeUnit, 'nodeWidth');
  assert.equal(sprite.opacity, 0);
  assert.equal(sprite.clickable, false);
  s.change('treating'); s.tick(50);
  assert.deepEqual(fades(), [['fade', handle, 1, LOOP_FADE_MS]]);
  s.change('healed'); s.tick(100);
  assert.deepEqual(fades().at(-1), ['fade', handle, 0, LOOP_FADE_MS]);
  s.tick(150); assert.equal(fades().length, 2);
  s.change('looping', 2); s.tick(200);
  assert.deepEqual(fades().at(-1), ['fade', handle, 1, LOOP_FADE_MS]);
  assert.deepEqual([...s.sprites], [handle], 'новый вход разворачивает выход на том же спрайте');
  s.change(null, 2); s.tick(300);
  assert.equal(s.effects.dueMs(301), LOOP_FADE_MS - 1);
  s.tick(300 + LOOP_FADE_MS); assert.equal(s.sprites.size, 0);
  s.change(null, 3); s.tick(2000); assert.equal(s.sprites.size, 0, 'счётчик не изображает стадию');
  s.effects.destroy();
}
{
  const s = scene();
  s.change('looping'); s.change('healed'); s.tick(0); await s.ready(); s.tick(10000);
  assert.equal(s.sprites.size, 0, 'запоздалая загрузка не воспроизводит прошедшую стадию');
  s.change('treating'); s.tick(10001);
  s.bodies.set('agent', 9); s.tick(10002);
  assert.equal(s.sprites.size, 1);
  assert.equal(s.calls.filter(c => c[0] === 'sprite').at(-1)[2].node, 9);
  s.die(); assert.equal(s.sprites.size, 0);
  s.effects.destroy();
}
{
  const s = scene();
  s.change('looping'); s.effects.destroy(); await s.ready();
  assert.equal(s.calls.length, 0, 'поздняя загрузка не оживляет снятый граф');
}
console.log('loop stars: stage transitions, reversal, lifecycle and relative geometry');
