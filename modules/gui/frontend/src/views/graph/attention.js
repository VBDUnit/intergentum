// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ВНИМАНИЕ К НОДЕ — тул set_attention модуля gui (решение владельца 28.10).

   Тул кладёт вызвавшей активности полулокальную мету gui.attention = { blink, icon } (нет меты — внимания нет).
   Окно смотрит только на неё: у большинства активностей меты нет — и работы нет. Пока мета есть и активность жива:
   - blink — нода мигает: вспышки движка без конца (flashNode, count −1; канал эффектов тел — свой, с подсветкой извне
     (node-highlight.js: наведение в дереве, открытые настройки, группа) не спорит — сложение max); пока нода текущая
     (приоритетное тело движка: к ней прилетели, по ней щёлкнули) — не мигает: человек её уже читает (решение владельца);
   - icon — 'arrow' | 'question' — когда нода за краем экрана, у края мигает значок, указывающий на неё (маркер
     оверлея движка; щелчок — перелёт к ноде): стрелка — остриём, знак вопроса — точкой; 'none' — значка нет.

   Тело ноды может появиться позже или смениться — sync() в такте графа сверяет, как у node-highlight.js. */

import { t, Lang } from '../../core/lang/index.js';
import { attentionTexts as AT } from './texts.js';
import { AF } from '../../world/world.js';
import { T as TYPE } from '../../stream/codec078/format.js';
import { activityLook } from '../activity-look.js';

const KEY = 'gui.attention', OWNER = 'gui';
const EMPTY = 'data:image/svg+xml,' + encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" width="1" height="1"/>');
// Картинка маркера смотрит «на цель» вправо (+x) — стрелка такая и есть. У знака вопроса цель — точка внизу: поворот
// на −90° ставит её вправо, дальше движок поворачивает маркер по лучу к ноде (aim 1); якорь — точка, текст — со стороны крючка.
const STYLES = {
  arrow: { name: 'intergentum-attention-arrow', frames: { w: 'assets/overlay/marker/arrow_w.png', b: 'assets/overlay/marker/arrow_b.png' },
    size: [36, 28], pivot: [1, 0.5], textAt: [0, 0.5], angle: 0 },
  question: { name: 'intergentum-attention-question', frames: { w: 'assets/overlay/marker/ask_w.svg', b: 'assets/overlay/marker/ask_b.svg' },
    size: [15, 31], pivot: [0.5, 1], textAt: [0.5, 0], angle: -90 },
};
const BLINK_S = 0.5;


// значение меты (словарь 078 или обычный объект) → { blink, icon } | null; режиссёр (director.js) узнаёт по нему,
// что тул задался вопросом (icon 'question')
export function attentionOf(meta) {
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
        size: s.size, pivot: s.pivot, textAt: s.textAt });
    }
  }
  const want = new Map();     // id активности → { blink, icon }
  const have = new Map();     // id активности → { body, blink, icon, flash, marker }; flash ≥ 0 — мигает сейчас
  const U = engine.universe;
  const current = () => (U && U.get_priority_body ? U.get_priority_body() : -1);
  // мигание — есть мета blink и нода не текущая
  function blinkSync(h, prio) {
    const on = h.blink && h.body !== prio;
    if (on && h.flash < 0) h.flash = engine.flashNode(h.body, { count: -1, visibleOnly: false });
    else if (!on && h.flash >= 0) { engine.removeNodeEffect(h.flash, true); h.flash = -1; }
  }

  const title = (id) => { const a = mirror.byId.get(id); return t(AT.marker, { name: a !== undefined ? activityLook(A, a).title : id }); };

  function look(a) {
    const id = A.id[a];
    if (!id) return;
    const v = A.flags[a] & AF.ALIVE ? attentionOf(A.meta[a]) : null;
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
    const prio = current();
    for (const [id, w] of want) {
      if (have.has(id)) continue;
      const body = binding.nodeOfActivity(id);
      if (body < 0) continue;
      const h = { body, blink: w.blink, icon: w.icon, flash: -1, marker: -1 };
      blinkSync(h, prio);
      const s = STYLES[w.icon];
      if (ov && s) h.marker = ov.addMarker({ target: body, asset: s.name, angle: s.angle, aim: 1, clickable: true, tooltip: 'hover', text: title(id) });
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
    /* такт графа: тело родилось позже или сменилось; текущая нода сменилась — мигание по ней */
    sync() {
      for (const [id, h] of have) if (binding.nodeOfActivity(id) !== h.body) { apply(); return; }
      if (have.size) { const prio = current(); for (const h of have.values()) blinkSync(h, prio); }
      for (const id of want.keys()) if (!have.has(id) && binding.nodeOfActivity(id) >= 0) { apply(); return; }
    },
    get active() { return [...have.keys()]; },
    destroy() { offWatch(); offLang(); for (const id of [...have.keys()]) drop(id); want.clear(); },
  };
}
