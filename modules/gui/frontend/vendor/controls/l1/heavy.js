// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Heavy — единый распорядитель тяжёлых живых вещей на всё приложение.
//
// Тяжёлое — то, что жрёт процесс и кадр: песочницы (iframe), позже — облики
// нод графа с живым кодом. Лимит ОДИН на весь фронтенд: лента в ноде, лента
// во вкладке и нода графа берут слоты из одного пула, а не каждый свои.
//
// Температуры:
//   live — работает и видно;
//   warm — в DOM, скрыт, код жив (стоит памяти, не стоит кадра);
//   cold — убит, остался постер.
//
// Кто живёт (решение автора): при перегрузке — сортировка по ПОСЛЕДНЕМУ
// ИСПОЛЬЗОВАНИЮ (наведение, клик, фокус), первые N живые, остальные —
// постер последнего состояния. Пролистывание мимо постеров не будит никого:
// без использования свободный слот получает самый видимый.
//
// Гистерезис: живой не вытесняется раньше MIN_LIVE_MS после оживления, если
// он ещё виден — иначе на границе лимита одна песочница рождалась бы и
// умирала каждый кадр (рождение — это процесс и загрузка модели).
//
// Участник — любой объект с полями, которые ведёт его владелец:
//   heavyVis    0..1 доля видимой площади (пишет владелец в measure)
//   heavyLod    0..2 (ниже 2 — только постер)
//   heavyPinned прикнопили кликом — живёт при любом лимите
//   heavyGesture идёт жест хозяина (граф тащат) — температуры заморожены
//   heavyClickOnly жирное содержимое: оживает только по клику (прикнопкой)
//   heavyFrozen    слепок (контрол не живой): не оживает НИКОГДА, только постер
// и методом setTemp(t). Распорядитель пишет setTemp ТОЛЬКО на смену.

import {Ticker} from './ticker.js';
import {Brakes} from './brakes.js';

export const HeavyCaps = {
  // По уровням тормозов: 0 — норма, 1 — туго, 2 — только критичное.
  // Живых — сколько обычно влезает в поле зрения: видимое должно оживать
  // само, без наведения. Сортировка по использованию — только при перегрузке.
  byLevel: [{live: 8, warm: 4}, {live: 3, warm: 2}, {live: 0, warm: 0}],
  // Содержимое тяжелее порога само не грузится: постер «клик — загрузить».
  clickToLoadBytes: 4 * 1024 * 1024,
  minLiveMs: 1500,
  passMs: 80,          // как часто пересчитывать (дросселирование)
};

const members = new Set();
let lastPass = 0;
let peakLive = 0;

function now() { return performance.now(); }

export const Heavy = {
  register(h) {
    h.heavyLastUse = h.heavyLastUse || 0;
    h.heavyTemp = h.heavyTemp || 'cold';
    h.heavyLiveSince = 0;
    members.add(h);
    Ticker.request();
  },
  unregister(h) { members.delete(h); },

  // Пользователь использовал: навёл, кликнул, сфокусировал.
  touch(h) { h.heavyLastUse = now(); Ticker.request(); },

  // Для стенда и панели тормозов.
  counts() {
    const c = {live: 0, warm: 0, cold: 0, total: members.size, peakLive};
    for (const h of members) c[h.heavyTemp] = (c[h.heavyTemp] | 0) + 1;
    return c;
  },
  resetPeak() { peakLive = 0; },
  get caps() { return HeavyCaps.byLevel[Brakes.level] || HeavyCaps.byLevel[0]; },
};

const byUse = (a, b) =>
  (b.heavyPinned - a.heavyPinned) ||
  (b.heavyLastUse - a.heavyLastUse) ||
  ((b.heavyTemp === 'live') - (a.heavyTemp === 'live')) ||   // липкость
  (b.heavyVis - a.heavyVis);

function setTemp(h, t, t0) {
  if (h.heavyTemp === t) return;
  if (t === 'live') h.heavyLiveSince = t0;
  h.heavyTemp = t;
  h.setTemp(t);
}

// write: участники отчитались о видимости в measure прошлого кадра.
Ticker.register('write', () => {
  if (members.size === 0) return;
  const t0 = now();
  if (t0 - lastPass < HeavyCaps.passMs) { Ticker.request(); return; }
  lastPass = t0;
  for (const h of members) if (h.heavyGesture) return;   // жест — ничего не трогаем

  const cap = Heavy.caps;
  const cand = [], rest = [];
  for (const h of members) {
    const ok = !h.heavyFrozen && (h.heavyLod | 0) >= 2 && (h.heavyPinned || (h.heavyVis > 0 && !h.heavyClickOnly));
    (ok ? cand : rest).push(h);
  }
  cand.sort(byUse);

  // Желаемые живые: прикнопленные всегда, остальные — до лимита.
  const live = new Set();
  let free = cap.live;
  for (const h of cand) {
    if (h.heavyPinned) { live.add(h); free--; continue; }
    if (free > 0) { live.add(h); free--; }
  }
  // Гистерезис: свежий живой и ещё видный не уступает место новичку.
  for (const h of cand) {
    if (live.has(h) || h.heavyTemp !== 'live') continue;
    if (t0 - h.heavyLiveSince >= HeavyCaps.minLiveMs) continue;
    let victim = null;
    for (const x of live) if (!x.heavyPinned && x.heavyTemp !== 'live') victim = x;
    if (!victim) continue;
    live.delete(victim);
    live.add(h);
  }

  // Тёплые: из оставшихся — по последнему использованию, видимость не нужна.
  const others = cand.filter(h => !live.has(h)).concat(rest.filter(h => (h.heavyLod | 0) >= 2 && !h.heavyClickOnly && !h.heavyFrozen));
  others.sort(byUse);
  const warm = new Set(others.slice(0, cap.warm));

  let n = 0;
  for (const h of members) {
    const t = live.has(h) ? 'live' : warm.has(h) ? 'warm' : 'cold';
    if (t === 'live') n++;
    setTemp(h, t, t0);
  }
  if (n > peakLive) peakLive = n;
});
