// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ГРОМКОСТЬ ЗВУКОВ РАБОТЫ СИСТЕМЫ — одно место между ручкой в полосе (app/sound-control.js) и озвучкой графа
   (views/graph/sound.js). Удобство одного человека: живёт в браузере.

   Шкала ручки (решение владельца 03.11): −60 … 0 «дБ» на экране, −60 — выключено (по умолчанию). На деле это
   общая громкость движка от −80 до −15 дБ: «0» на ручке — ещё не по ушам. */

const STORE = 'gui.sound.level';
export const LEVEL_MIN = -60, LEVEL_MAX = 0;
const REAL_MIN = -80, REAL_MAX = -15;

function read() {
  try {
    const v = Number(localStorage.getItem(STORE));
    return localStorage.getItem(STORE) !== null && Number.isFinite(v) ? Math.max(LEVEL_MIN, Math.min(LEVEL_MAX, v)) : LEVEL_MIN;
  } catch (_) { return LEVEL_MIN; }   // хранилище закрыто — по умолчанию выключено
}

let level = read();
const subs = new Set();

export const SoundLevel = {
  get: () => level,
  off: () => level <= LEVEL_MIN,
  // громкость движка, дБ (выключено — −Infinity)
  realDb: () => (level <= LEVEL_MIN ? -Infinity : REAL_MIN + (level - LEVEL_MIN) * (REAL_MAX - REAL_MIN) / (LEVEL_MAX - LEVEL_MIN)),
  set(v) {
    const n = Math.max(LEVEL_MIN, Math.min(LEVEL_MAX, Math.round(+v)));
    if (!Number.isFinite(n) || n === level) return;
    level = n;
    try { localStorage.setItem(STORE, String(n)); } catch (_) { /* без памяти выбора */ }
    for (const fn of subs) fn(level);
  },
  watch(fn) { subs.add(fn); return () => subs.delete(fn); },
};

// НАБОР ЗВУКОВ (решение владельца 03.11; выбор — в плашке громкости, app/sound-control.js):
//   scifi_random — «Скайфай-рандом»: пик, разброс высоты по замеру Prey, сколько угодно голосов;
//   scifi_same   — «Скайфай-одинаково»: пик, один голос на всю систему, без разброса;
//   scifi_tick   — «Скайфай-тиканье»: короткий тик (4 тембра по кругу), один голос, без разброса;
//   birds        — «Птицы»: синтетический лес (4 варианта каждого звука по кругу; ночью, в тёмной теме, смерть агента — сова).
const SET_STORE = 'gui.sound.set';
export const SOUND_SETS = ['scifi_random', 'scifi_same', 'scifi_tick', 'birds'];
const OLD = { spread: 'scifi_random', one: 'scifi_same', tick: 'scifi_tick' };   // прежние ключи пробы
let set = (() => {
  try {
    const v = localStorage.getItem(SET_STORE) || OLD[localStorage.getItem('gui.sound.tokens')];
    return SOUND_SETS.includes(v) ? v : 'scifi_same';
  } catch (_) { return 'scifi_same'; }
})();
const setSubs = new Set();
export const SoundSet = {
  get: () => set,
  set(v) {
    if (!SOUND_SETS.includes(v) || v === set) return;
    set = v;
    try { localStorage.setItem(SET_STORE, v); } catch (_) { /* без памяти выбора */ }
    for (const fn of setSubs) fn(set);
  },
  watch(fn) { setSubs.add(fn); return () => setSubs.delete(fn); },
};
