// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* Стадия болезни задаёт цель прозрачности спрайта. Геометрия, кадры и твин — в оверлее. */
import { AF, KIND } from '../../world/world.js';
import { fromDict } from '../../stream/command/codec.js';

export const LOOP_FADE_MS = 1000;
const ASSET = 'intergentum-dizzy-stars';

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

function showsStars(meta) {
  for (const [area, key, owner, value] of meta || []) {
    if (area !== 'semilocal' || key !== 'loop_guard.stage' || owner !== 'loop_guard') continue;
    const stage = value?.t === undefined ? value : fromDict(value);
    return stage?.state === 'looping' || stage?.state === 'treating';
  }
  return false;
}

export function createLoopEffects(engine, binding, mirror, { wake = () => {}, loadStars: load = loadStars } = {}) {
  const A = mirror.A, overlay = engine.overlay;
  const effects = new Map();
  let loading = false, aspect = 0, destroyed = false;

  function prepare() {
    if (loading) return;
    loading = true;
    load().then(asset => {
      if (destroyed) return;
      overlay.defineAsset(ASSET, { ...asset, fadeStartK: Infinity, viewportFade: [0.6, 0.95] });
      const [w, h] = asset.lods[0].size;
      aspect = h / w;
      wake();
    }).catch(error => { if (!destroyed) console.error('[graph] dizzy stars:', error); });
  }

  function drop(id) {
    const effect = effects.get(id);
    if (effect && effect.sprite >= 0) overlay.remove(effect.sprite);
    effects.delete(id);
  }

  function look(a) {
    const id = A.id[a];
    if (!id) return;
    if (!(A.flags[a] & AF.ALIVE) || A.kind[a] !== KIND.AGENT) { drop(id); return; }
    const active = showsStars(A.meta[a]);
    const effect = effects.get(id);
    if (effect) effect.active = active;
    else if (active) effects.set(id, { active, body: -1, sprite: -1, exitAt: null });
    if (active) prepare();
  }

  function reset() {
    for (const id of effects.keys()) drop(id);
    for (const a of mirror.byId.values()) look(a);
  }

  reset();
  const offWatch = mirror.watch(ch => {
    if (ch.world || ch.resets) reset();
    else {
      for (const list of [ch.created, ch.attr, ch.died]) for (const a of list || []) look(a);
      for (const { id } of ch.gone || []) drop(id);
    }
    if (effects.size) wake();
  });
  return {
    sync(now) {
      for (const [id, effect] of effects) {
        const body = binding.nodeOfActivity(id);
        const attached = body === effect.body && overlay.isLive(effect.sprite);
        if (!effect.active) {
          if (!attached || (effect.exitAt !== null && now >= effect.exitAt)) { drop(id); continue; }
          if (effect.exitAt === null) {
            // fade (без remove): повторное зацикливание развернёт твин на том же спрайте.
            overlay.fade(effect.sprite, 0, LOOP_FADE_MS);
            effect.exitAt = now + LOOP_FADE_MS;
          }
          continue;
        }
        if (!aspect || body < 0) continue;
        if (!attached) {
          if (effect.sprite >= 0) overlay.remove(effect.sprite);
          effect.body = body;
          effect.sprite = overlay.addSprite({ node: body, asset: ASSET, anchor: [0.5, -0.025],
            size: [1, aspect], sizeUnit: 'nodeWidth', opacity: 0, clickable: false, priorityOpacity: 1 });
        }
        if (!attached || effect.exitAt !== null) overlay.fade(effect.sprite, 1, LOOP_FADE_MS);
        effect.exitAt = null;
      }
    },
    dueMs(now) {
      let due = Infinity;
      for (const effect of effects.values()) {
        if (effect.exitAt !== null) due = Math.min(due, Math.max(0, effect.exitAt - now));
        else if (aspect && effect.body < 0) due = Math.min(due, 250);
      }
      return due;
    },
    destroy() {
      destroyed = true;
      offWatch();
      for (const id of effects.keys()) drop(id);
    },
  };
}
