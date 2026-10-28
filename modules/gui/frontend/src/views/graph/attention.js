// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ВНИМАНИЕ К НОДЕ — тул set_attention модуля gui (решение владельца 28.10).

   Тул кладёт вызвавшей активности полулокальную мету gui.attention = { blink, icon } (нет меты — внимания нет).
   Окно смотрит только на неё: у большинства активностей меты нет — и работы нет. Пока мета есть и активность жива:
   - blink — нода мигает: вспышки движка без конца (flashNode, count −1; канал эффектов тел — свой, с подсветкой извне
     (node-highlight.js: наведение в дереве, открытые настройки, группа) не спорит — сложение max);
   - icon — 'arrow' | 'question' — когда нода за краем экрана, у края мигает значок, указывающий на неё (маркер
     оверлея движка; щелчок — перелёт к ноде); 'none' — значка нет.

   Тело ноды может появиться позже или смениться — sync() в такте графа сверяет, как у node-highlight.js. */

import { t, Lang } from '../../core/lang/index.js';
import { attentionTexts as AT } from './texts.js';
import { AF } from '../../world/world.js';
import { T as TYPE } from '../../stream/codec078/format.js';
import { activityLook } from '../activity-look.js';

const KEY = 'gui.attention', OWNER = 'gui';
const EMPTY = 'data:image/svg+xml,' + encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" width="1" height="1"/>');
const STYLES = {
  arrow: { name: 'fmaos-attention-arrow', frames: { w: 'assets/overlay/marker/arrow_w.png', b: 'assets/overlay/marker/arrow_b.png' }, size: [36, 28], aim: 1 },
  question: { name: 'fmaos-attention-question', frames: { w: 'assets/overlay/marker/ask_w.svg', b: 'assets/overlay/marker/ask_b.svg' }, size: [30, 30], aim: 0 },
};
const BLINK_S = 0.5;


// значение меты (словарь 078 или обычный объект) → { blink, icon } | null
function read(meta) {
  if (!meta) return null;
  for (const e of meta) {
    if (e[1] !== KEY || e[2] !== OWNER) continue;
    const v = e[3];
    const get = (k) => (v && v.t === TYPE.DICT ? v.values[v.keys.indexOf(k)] : v && typeof v === 'object' ? v[k] : undefined);
    const blink = get('blink') === true;
    const icon = get('icon') === 'arrow' || get('icon') === 'question' ? get('icon') : 'none';
    return blink || icon !== 'none' ? { blink, icon } : null;
  }
  return null;
}

export function createAttention(engine, binding, mirror) {
  const A = mirror.A;
  const ov = engine.overlay;
  if (ov) {
    for (const s of Object.values(STYLES)) {
      ov.defineMarkerStyle(s.name, { frames: [{ src: s.frames }, { src: { w: EMPTY, b: EMPTY } }], interval: BLINK_S,
        size: s.size, pivot: [1, 0.5], textAt: [0, 0.5] });
    }
  }
  const want = new Map();     // id активности → { blink, icon }
  const have = new Map();     // id активности → { body, blink, icon, flash, marker }

  const title = (id) => { const a = mirror.byId.get(id); return t(AT.marker, { name: a !== undefined ? activityLook(A, a).title : id }); };

  function look(a) {
    const id = A.id[a];
    if (!id) return;
    const v = A.flags[a] & AF.ALIVE ? read(A.meta[a]) : null;
    if (v) want.set(id, v); else want.delete(id);
  }

  function drop(id) {
    const h = have.get(id);
    if (!h) return;
    if (h.flash >= 0) engine.removeNodeEffect(h.flash, true);
    if (ov && h.marker >= 0 && ov.isLive(h.marker)) ov.remove(h.marker, { fadeMs: 200 });
    have.delete(id);
  }
  function apply() {
    for (const id of [...have.keys()]) {
      const w = want.get(id), h = have.get(id);
      if (!w || w.blink !== h.blink || w.icon !== h.icon || binding.nodeOfActivity(id) !== h.body) drop(id);
    }
    for (const [id, w] of want) {
      if (have.has(id)) continue;
      const body = binding.nodeOfActivity(id);
      if (body < 0) continue;
      const h = { body, blink: w.blink, icon: w.icon, flash: -1, marker: -1 };
      if (w.blink) h.flash = engine.flashNode(body, { count: -1, visibleOnly: false });
      const s = STYLES[w.icon];
      if (ov && s) h.marker = ov.addMarker({ target: body, asset: s.name, aim: s.aim, clickable: true, tooltip: 'hover', text: title(id) });
      have.set(id, h);
    }
    engine.wakeUpDude();
  }

  // начальный обход и изменения: только родившиеся, изменённые и умершие (мета — в «изменённых»)
  for (const a of mirror.byId.values()) look(a);
  apply();
  const offWatch = mirror.watch((ch) => {
    if (ch.resets || ch.world) { want.clear(); for (const a of mirror.byId.values()) look(a); apply(); return; }
    let touched = false;
    for (const list of [ch.created, ch.attr, ch.died]) for (const a of list || []) { look(a); touched = true; }
    if (touched) apply();
  });
  const offLang = Lang.watch(() => { for (const [id, h] of have) if (ov && h.marker >= 0 && ov.isLive(h.marker)) ov.setMarker(h.marker, { text: title(id) }); });

  return {
    /* такт графа: тело родилось позже или сменилось */
    sync() {
      for (const [id, h] of have) if (binding.nodeOfActivity(id) !== h.body) { apply(); return; }
      for (const id of want.keys()) if (!have.has(id) && binding.nodeOfActivity(id) >= 0) { apply(); return; }
    },
    get active() { return [...have.keys()]; },
    destroy() { offWatch(); offLang(); for (const id of [...have.keys()]) drop(id); want.clear(); },
  };
}
