// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ЦВЕТ АКТИВНОСТИ — один на все места показа: нода графа, лента (в ноде и в панели), вкладка панели.

   Откуда цвет (владелец, 14.10.2026):
   - мета активности gui.color — её пишет модуль gui по правке оператора. Мета полулокальная (канон 011: ключ модуля по
     умолчанию полулокальный — пишет владелец, читают все), владелец gui. Значение — '#RRGGBB'; число — оттенок OKLCH
     (так писал прежний макет);
   - меты нет — цвет подбирается здесь: в лад с цветом предка и не сливается с соседями-детьми того же предка.
     Агентам — весь круг оттенков, насыщенно, но не вырвиглазно; тулам — холодные и бледнее (владелец, 10.11.2026).
     Подбор детерминированный (хеш id, порядок рождения соседей): у всех окон GUI один и тот же цвет. В мету не
     пишется — оператор не выбирал.

   Тема (тёмная / светлая) — параметр ОДИН: хранится выбор оператора, а на экран идут его оттенок и насыщенность со
   светлотой, заданной темой (OKLCH: L — по теме, C — как есть, без потолка; владелец, 10.11.2026). Так один выбор
   читается в обеих темах.

   createActivityColors(mirror) → {
     tone(id)   — '#rrggbb' для текущей темы (заливка ноды, акцент, пузырь её сообщений) или null; ушла из мира —
                  последний цвет (сообщения ушедших остаются в лентах);
     hue(id)    — оттенок HSL (--own-hue контролов либы) или null;
     stored(id) — что в мете ('#RRGGBB') или null — цвет подобран;
     auto(id)   — подобранный цвет '#rrggbb' (светлота средняя, без темы) — «по умолчанию» для формы;
     watch(fn(ids | null)) — цвета поменялись (null — все: тема, новый мир) → отписка;
   } */

import { Theme } from '../core/theme.js';
import { KIND, AF } from '../world/world.js';
import { pickColor, topAgentHues, readStored, screen, hslHue, oklchToHex, L_THEME, L_MID } from './color-pick.js';

export { META_COLOR } from './color-pick.js';

const KIND_TOOL = KIND.TOOL, KIND_ROOM = KIND.ROOM, KIND_AGENT = KIND.AGENT;
const GHOSTS = 4096;

export function createActivityColors(mirror) {
  const A = mirror.A;
  const cols = new Map();                 // id → { h, c, own, raw, auto, nature, tone, hue }
  const ghosts = new Map();               // id ушедшей активности → её последний цвет (порядок — давность)
  const autos = new Map();                // id → подобранный { h, c }
  const kids = new Map();                 // id предка → Set id детей (раскрашенных)
  const parentOf = new Map();             // id → id предка
  const subs = new Set();
  let theme = Theme.get();
  let mainRoom = mirror.mainRoom;
  let topHues = topAgentHues(mainRoom);

  const natureOf = (a) => (A.kind[a] === KIND_TOOL ? 'tool' : 'agent');
  // предок для цвета: эмиттер; у корневой комнаты — эмиттер комнаты; GUI и комнаты не в счёт (у них свои цвета)
  function parentSlot(a) {
    let e = A.emitter[a];
    if (!(e >= 0 && A.present[e]) || A.kind[e] === KIND_ROOM) {   // у корневой эмиттер — сама комната (ядро)
      const r = A.room[a];
      if (r >= 0 && A.present[r] && A.root[r] === a) e = A.emitter[r];
    }
    if (!(e >= 0 && A.present[e]) || A.kind[e] === KIND_ROOM) return -1;
    if (A.kind[e] === KIND_TOOL && A.toolName[e] === 'launch_gui' && A.owner[e] === 'gui') return -1;
    return e;
  }
  const isGui = (a) => A.kind[a] === KIND_TOOL && A.toolName[a] === 'launch_gui' && A.owner[a] === 'gui';
  // предок для цвета агента — ближайший живой агент вверх по цепочке эмиттеров; тулы (create_agent, обёртки, в том
  // числе уже ушедшие — узелки), комнаты и GUI между ними пропускаются: агент, созданный кнопкой окна, — верхний
  // (братья ему — другие верхние), созданный агентом — в его тонах (владелец, 10.11.2026). У зеркала родословной
  // нет — только эмиттеры (узелки ушедших держат свой слот, пока их не отпустит граф).
  function agentParent(a) {
    let e = A.emitter[a];
    for (let k = 0; k < 64 && e >= 0 && A.present[e]; k++) {
      if (A.kind[e] === KIND_AGENT && (A.flags[e] & AF.ALIVE) !== 0) return e;
      e = A.emitter[e];
    }
    return -1;
  }

  function compute(a, depth) {
    const id = A.id[a];
    const have = cols.get(id);
    if (have) return have;
    const nature = natureOf(a);
    const p = depth < 64 ? (nature === 'agent' ? agentParent(a) : parentSlot(a)) : -1;
    const pc = p >= 0 ? compute(p, depth + 1) : null;
    const pid = p >= 0 ? A.id[p] : '';
    // подобранный — всегда (и при мете: «вернуть общее» вернёт тот же цвет); держится, пока предок не сменил цвет
    let auto = autos.get(id);
    if (!auto) {
      const taken = [];
      const sib = kids.get(pid);
      if (sib) for (const s of sib) { const x = cols.get(s); if (x && x.nature === nature) taken.push(x.auto.h); }
      auto = pickColor(id, nature, pc ? { h: pc.h, nature: pc.nature } : null, taken, topHues);
      autos.set(id, auto);
    }
    const stored = readStored(A.meta[a]);
    const col = stored ? { h: stored.h, c: stored.c, own: true, raw: stored.raw, auto } : { h: auto.h, c: auto.c, own: false, raw: null, auto };
    col.nature = nature;
    col.tone = screen(col, L_THEME[theme] || L_MID);
    col.hue = hslHue(col.tone);
    cols.set(id, col);
    parentOf.set(id, pid);
    if (!kids.has(pid)) kids.set(pid, new Set());
    kids.get(pid).add(id);
    return col;
  }
  function forget(id, keepAuto) {
    cols.delete(id);
    if (!keepAuto) autos.delete(id);
    const pid = parentOf.get(id);
    parentOf.delete(id);
    const s = kids.get(pid);
    if (s) { s.delete(id); if (!s.size) kids.delete(pid); }
  }
  // цвет активности и подобранные цвета её потомков — заново (предок сменил цвет: дети подбираются к новому)
  function recolor(id, out, root = true) {
    const sub = kids.get(id);
    forget(id, root);
    out.push(id);
    if (sub) for (const k of [...sub]) { const x = cols.get(k); if (x && !x.own) recolor(k, out, false); }
  }
  // по порядку рождения — соседи раскрашиваются в одном и том же порядке во всех окнах
  const byBirth = (list) => list.filter((a) => A.present[a] && A.kind[a] !== KIND_ROOM && !isGui(a))
    .sort((x, y) => A.created[x] - A.created[y] || (A.id[x] < A.id[y] ? -1 : 1));
  const emit = (ids) => { for (const fn of subs) { try { fn(ids); } catch (e) { console.error('[colors] подписчик упал:', e); } } };

  const offMirror = mirror.watch((ch) => {
    const roomChanged = mainRoom !== mirror.mainRoom;
    if (roomChanged) {
      mainRoom = mirror.mainRoom;
      topHues = topAgentHues(mainRoom);
    }
    const reset = ch.world || roomChanged;
    if (reset) { cols.clear(); autos.clear(); kids.clear(); parentOf.clear(); ghosts.clear(); }
    for (const g of ch.gone) { const c = cols.get(g.id); if (c) keepGhost(g.id, c); forget(g.id); }
    for (const a of byBirth(reset ? [...mirror.byId.values()] : ch.created)) compute(a, 0);
    const changed = [];
    for (const a of ch.attr) {
      if (!A.present[a]) continue;
      const id = A.id[a], have = cols.get(id);
      if (!have) continue;
      const st = readStored(A.meta[a]);
      if ((st ? st.raw : null) === have.raw) continue;
      recolor(id, changed);
    }
    if (changed.length) {
      for (const id of changed) { const a = mirror.byId.get(id); if (a !== undefined) compute(a, 0); }
      emit(changed);
    }
    if (reset) emit(null);
  });
  const offTheme = Theme.watch((name) => {
    theme = name;
    for (const col of cols.values()) { col.tone = screen(col, L_THEME[theme] || L_MID); col.hue = hslHue(col.tone); }
    for (const col of ghosts.values()) { col.tone = screen(col, L_THEME[theme] || L_MID); col.hue = hslHue(col.tone); }
    emit(null);
  });

  // Ушедшие из мира — последний цвет, пока он может понадобиться (их сообщения остаются в лентах других). Самые
  // давние забываются первыми, держим не больше GHOSTS.
  function keepGhost(id, c) {
    ghosts.delete(id);
    ghosts.set(id, c);
    if (ghosts.size > GHOSTS) ghosts.delete(ghosts.keys().next().value);
  }
  function get(id) {
    const c = cols.get(id);
    if (c) return c;
    const a = mirror.byId.get(id);
    if (a === undefined || !A.present[a]) return ghosts.get(id) || null;
    if (A.kind[a] === KIND_ROOM || isGui(a)) return null;
    return compute(a, 0);
  }
  return {
    tone(id) { const c = get(id); return c ? c.tone : null; },
    hue(id) { const c = get(id); return c ? c.hue : null; },
    stored(id) { const c = get(id); return c && c.own ? c.raw : null; },
    auto(id) { const c = get(id); return c ? oklchToHex(L_MID, c.auto.c, c.auto.h) : null; },
    watch(fn) { subs.add(fn); return () => subs.delete(fn); },
    destroy() { offMirror(); offTheme(); subs.clear(); },
  };
}
