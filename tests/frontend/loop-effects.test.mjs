// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Оформление болезни: короткий инцидент, пропущенная стадия, смена тела/мира и запоздалая загрузка.
import assert from 'node:assert/strict';
import { createLoopEffects, MIN_LOOP_EFFECT_MS } from '../../modules/gui/frontend/src/views/graph/loop-effects.js';
import { KIND, AF } from '../../modules/gui/frontend/src/world/world.js';
import { toDict } from '../../modules/gui/frontend/src/stream/command/codec.js';

function scene() {
  let time = 0, watch, resolveAsset;
  const calls = [], sprites = new Set(), sways = new Set(), bodies = new Map([['agent', 7]]);
  const A = { id: ['agent'], kind: [KIND.AGENT], flags: [AF.ALIVE], meta: [[]] };
  const mirror = { A, byId: new Map([['agent', 0]]), watch(fn) { watch = fn; return () => { watch = null; }; } };
  let handle = 0;
  const engine = {
    overlay: {
      defineAsset(name, spec) { calls.push(['asset', name, spec]); },
      addSprite(spec) { const h = ++handle; sprites.add(h); calls.push(['sprite', h, spec]); return h; },
      remove(h) { sprites.delete(h); calls.push(['remove-sprite', h]); },
      isLive(h) { return sprites.has(h); },
    },
    swayNode(body, spec) { const h = ++handle; sways.add(h); calls.push(['sway', h, body, spec]); return h; },
    removeNodeEffect(h, now) { sways.delete(h); calls.push(['remove-sway', h, now]); },
    nodeFx: { isLive(h) { return sways.has(h); } },
  };
  const asset = { lods: [{ size: [800, 400], src: { w: 'dark.png', b: 'light.png' }, cols: 3, rows: 5 }],
    frames: 15, fps: 6.25, loop: true, pivot: [0.5, 1] };
  const effects = createLoopEffects(engine, { nodeOfActivity(id) { return bodies.get(id) ?? -1; } }, mirror,
    { now: () => time, wake() {}, loadStars: () => new Promise(resolve => { resolveAsset = resolve; }) });
  function change(state, count = 1, incident = count) {
    A.meta[0] = [['semilocal', 'loop_incidents_count', 'loop_guard', count]];
    if (state) A.meta[0].push(['semilocal', 'loop_guard.stage', 'loop_guard', toDict({ state, incident })]);
    watch({ attr: [0], created: [], died: [], gone: [] });
  }
  return { effects, calls, A, mirror, bodies, sprites, sways, change,
    tick(t) { time = t; effects.sync(t); },
    reset() { watch({ world: true, resets: true }); },
    die() { A.flags[0] = 0; watch({ died: [0] }); },
    async ready() { resolveAsset(asset); await Promise.resolve(); await Promise.resolve(); },
  };
}

{
  const s = scene();
  s.change('looping'); s.change('healed'); s.tick(10000);
  assert.equal(s.calls.length, 0, 'не тратить короткий эффект до загрузки спрайтов');
  await s.ready(); s.tick(10000);
  assert.equal(s.sways.size, 1); assert.equal(s.sprites.size, 1);
  const sprite = s.calls.find(c => c[0] === 'sprite')[2];
  assert.deepEqual(sprite.anchor, [0.5, 0], 'над верхним центром карточки');
  assert.equal(sprite.clickable, false);
  assert.equal(s.calls.find(c => c[0] === 'asset')[2].pivot[1], 1, 'нижний край спрайта над головой');
  s.tick(10000 + MIN_LOOP_EFFECT_MS - 1); assert.equal(s.sways.size, 1);
  s.tick(10000 + MIN_LOOP_EFFECT_MS); assert.equal(s.sways.size, 0); assert.equal(s.sprites.size, 0);
  assert.equal(s.effects.dueMs(12000), Infinity, 'пустой слой не требует тактов');
  s.effects.destroy();
}
{
  const s = scene();
  s.change('treating'); await s.ready(); s.tick(0); s.tick(10000);
  assert.equal(s.sways.size, 1, 'лечение видно и без промежуточного looping');
  assert.equal(s.calls.filter(c => c[0] === 'sway').length, 1, 'такт не перезапускает эффект');
  s.change('healed'); s.tick(10000);
  assert.equal(s.sways.size, 0, 'долгий эффект завершён после выздоровления');
  s.effects.destroy();
}
{
  const s = scene();
  s.change(null, 1); await s.ready(); s.tick(0); s.tick(MIN_LOOP_EFFECT_MS);
  assert.equal(s.sways.size, 0);
  s.change(null, 1); s.tick(MIN_LOOP_EFFECT_MS + 1);
  assert.equal(s.sways.size, 0, 'прошлый счётчик не воспроизводит болезнь');
  s.change(null, 2); s.tick(3000); assert.equal(s.sways.size, 1, 'новый инцидент без промежуточных стадий');
  s.die(); assert.equal(s.sways.size, 0); assert.equal(s.sprites.size, 0);
  s.effects.destroy();
}
{
  const s = scene();
  s.change('looping'); await s.ready(); s.tick(0);
  s.bodies.set('agent', 9); s.tick(100);
  assert.equal(s.sways.size, 1); assert.equal(s.sprites.size, 1);
  assert.equal(s.calls.filter(c => c[0] === 'sway').at(-1)[2], 9, 'новое тело вместо прошлого');
  s.A.meta[0] = []; s.reset(); s.tick(200);
  assert.equal(s.sways.size, 0); assert.equal(s.sprites.size, 0, 'смена мира снимает все старые эффекты');
  s.effects.destroy();
}
{
  const s = scene();
  s.change('looping'); s.effects.destroy(); await s.ready();
  assert.equal(s.calls.length, 0, 'поздняя загрузка не оживляет снятый граф');
}
{
  const s = scene();
  s.A.meta[0] = [['semilocal', 'loop_incidents_count', 'loop_guard', 17]];
  s.reset(); s.change(null, 17); s.tick(0);
  assert.equal(s.calls.length, 0, 'начальный исторический счётчик не запускает загрузку/эффекты');
  s.A.meta[0] = [['semilocal', 'loop_guard.stage', 'foreign', toDict({ state: 'looping' })]];
  s.reset(); s.tick(0);
  assert.equal(s.calls.length, 0, 'чужая мета не изображает зацикливание');
  s.change('looping'); await s.ready(); s.tick(0);
  s.sways.clear(); s.sprites.clear(); s.tick(1);
  assert.equal(s.sways.size, 1); assert.equal(s.sprites.size, 1, 'пересозданное тело с тем же индексом');
  s.effects.destroy();
}
{
  const s = scene();
  s.bodies.delete('agent'); s.change('looping'); s.change(null); await s.ready(); s.tick(10000);
  assert.equal(s.sprites.size, 0);
  s.bodies.set('agent', 7); s.tick(20000);
  assert.equal(s.effects.dueMs(20001), MIN_LOOP_EFFECT_MS - 1, 'срок считается от появления тела');
  s.tick(22000); assert.equal(s.sprites.size, 0);
  s.effects.destroy();
}
console.log('loop effects: short incidents, missed stages, lifetime, rebind and reset');
