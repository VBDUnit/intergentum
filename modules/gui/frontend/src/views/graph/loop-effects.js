// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* Болезнь агента — потребитель штатной меты loop_guard, без связи с его Python-кодом.
   Покачивание тела и спрайт оверлея — независимые эффекты движка. Короткий инцидент
   виден не менее двух секунд; счётчик ловит инциденты, чьи стадии слились между P-кадрами.
   Часы и жизненный цикл — графа; собственного таймера или обхода мира на каждом кадре нет. */
import { AF, KIND } from '../../world/world.js';
import { fromDict } from '../../stream/command/codec.js';

export const MIN_LOOP_EFFECT_MS = 2000;
const ASSET = 'fmaos-dizzy-stars';

async function loadStars() {
  const url = new URL('../../assets/dizzy-stars/dizzy-stars.json', import.meta.url);
  const response = await fetch(url);
  if (!response.ok) throw new Error(`dizzy-stars: HTTP ${response.status}`);
  const atlas = await response.json();
  const images = await Promise.all(['dark', 'light'].map(async theme => {
    const image = new Image();
    image.src = new URL(atlas.src[theme], url).href;
    await image.decode();
    return image;
  }));
  const frame = atlas.frames[0], cols = images[0].naturalWidth / frame.w, rows = images[0].naturalHeight / frame.h;
  // Движок принимает равномерную сетку; описание владельца сохраняем исходным.
  if (!Number.isInteger(cols) || !Number.isInteger(rows) ||
      images.some(image => image.naturalWidth !== cols * frame.w || image.naturalHeight !== rows * frame.h) ||
      atlas.frames.some((f, i) => f.w !== frame.w || f.h !== frame.h || f.ms !== frame.ms ||
        f.x !== (i % cols) * frame.w || f.y !== Math.floor(i / cols) * frame.h)) {
    throw new Error('dizzy-stars: atlas must be a uniform frame grid');
  }
  return { lods: [{ size: [frame.w, frame.h], src: { w: images[0].src, b: images[1].src }, cols, rows }],
    frames: atlas.frames.length, fps: 1000 / frame.ms, loop: true, pivot: [0.5, 1] };
}

function illness(meta) {
  let stage = {}, count = 0;
  for (const [area, key, owner, value] of meta || []) {
    if (area !== 'semilocal' || owner !== 'loop_guard') continue;
    if (key === 'loop_guard.stage') stage = value?.t === undefined ? value || {} : fromDict(value);
    if (key === 'loop_incidents_count' && Number.isFinite(value)) count = value;
  }
  return { active: stage.state === 'looping' || stage.state === 'treating', incident: stage.incident, count };
}

export function createLoopEffects(engine, binding, mirror, { wake = () => {}, loadStars: load = loadStars } = {}) {
  const A = mirror.A, overlay = engine.overlay;
  const counts = new Map(), effects = new Map();
  let loading = false, ready = false, destroyed = false;

  function prepare() {
    if (loading) return;
    loading = true;
    load().then(asset => {
      if (destroyed) return;
      overlay.defineAsset(ASSET, asset);
      ready = true;
      wake();
    }).catch(error => { if (!destroyed) console.error('[graph] dizzy stars:', error); });
  }
  function release(effect) {
    if (engine.nodeFx.isLive(effect.sway)) engine.removeNodeEffect(effect.sway, true);
    if (overlay.isLive(effect.sprite)) overlay.remove(effect.sprite, { fadeMs: 0 });
    effect.sway = effect.sprite = -1;
    effect.body = -1;
  }
  function drop(id) {
    const effect = effects.get(id);
    if (effect) release(effect);
    effects.delete(id);
  }
  function look(a, initial = false) {
    const id = A.id[a];
    if (!id) return;
    if (!(A.flags[a] & AF.ALIVE) || A.kind[a] !== KIND.AGENT) {
      drop(id); counts.delete(id); return;
    }
    const state = illness(A.meta[a]);
    const increased = !initial && state.count > (counts.get(id) ?? 0);
    counts.set(id, state.count);
    let effect = effects.get(id);
    if (state.active || increased) {
      if (!effect) {
        effect = { body: -1, sway: -1, sprite: -1, started: false, until: 0 };
        effects.set(id, effect);
      }
      if (!effect.active || increased || effect.incident !== state.incident) effect.pending = true;
      prepare();
    }
    if (effect) { effect.active = state.active; effect.incident = state.incident; }
  }
  function reset() {
    for (const id of effects.keys()) drop(id);
    counts.clear();
    // Исторический счётчик при открытии/замене мира не воспроизводит старые болезни.
    for (const a of mirror.byId.values()) look(a, true);
  }
  reset();
  const offWatch = mirror.watch(ch => {
    if (ch.world || ch.resets) reset();
    else {
      for (const list of [ch.created, ch.attr, ch.died]) for (const a of list || []) look(a);
      for (const { id } of ch.gone || []) { drop(id); counts.delete(id); }
    }
    wake();
  });
  return {
    sync(now) {
      for (const [id, effect] of effects) {
        if (!ready) continue;
        if (effect.started && !effect.pending && !effect.active && now >= effect.until) { drop(id); continue; }
        const body = binding.nodeOfActivity(id);
        if (body !== effect.body || !engine.nodeFx.isLive(effect.sway) || !overlay.isLive(effect.sprite)) {
          release(effect);
          if (body < 0) continue;
          effect.body = body;
          effect.sway = engine.swayNode(body, { count: -1, pauseMs: 0 });
          effect.sprite = overlay.addSprite({ node: body, asset: ASSET, anchor: [0.5, 0], offsetPx: [0, -6],
            size: [160, 80], worldK: 1, clickable: false });
          if (effect.sway < 0 || effect.sprite < 0) { release(effect); continue; }
        }
        if (!effect.started || effect.pending) effect.until = now + MIN_LOOP_EFFECT_MS;
        effect.started = true; effect.pending = false;
      }
    },
    dueMs(now) {
      if (!ready) return Infinity;
      let due = Infinity;
      for (const effect of effects.values()) {
        if (effect.body < 0) due = Math.min(due, 250);
        else if (!effect.started || effect.pending) return 0;
        else if (!effect.active) due = Math.min(due, Math.max(0, effect.until - now));
      }
      return due;
    },
    destroy() {
      destroyed = true; offWatch();
      for (const id of effects.keys()) drop(id);
      counts.clear();
    },
  };
}
