// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Таблица с плотными индексами: ленты (typed arrays) + колонки ссылок (обычные массивы для строк и редких
// значений). Конструктор и рост строят всё из ОДНОГО описания — ручной список имён в двух местах запрещён
// (урок движка: рассинхрон списков роста → NaN-катастрофа).
//
// ВАЖНО: рост заменяет массивы лент. Не держать ссылку на ленту (const k = T.kind) через вызов alloc() —
// перечитывать T.kind после него.
//
// Слот: индекс + поколение слота (sgen). Освобождённый слот переиспользуется, sgen растёт — устаревшая ссылка
// «индекс.поколение» распознаётся.

export function createTable(name, lanes, refs, cap = 256) {
  const t = { name, cap: 0, top: 0, live: 0, free: [], sgen: new Uint32Array(0), laneNames: Object.keys(lanes), refNames: refs };
  t.used = new Uint8Array(0);
  for (const n of t.laneNames) t[n] = new lanes[n](0);
  for (const n of refs) t[n] = [];
  t._ctor = lanes;
  grow(t, cap);
  return t;
}

function grow(t, cap) {
  const old = t.cap;
  t.cap = cap;
  t.sgen = resize(t.sgen, Uint32Array, cap, old);
  t.used = resize(t.used, Uint8Array, cap, old);
  for (const n of t.laneNames) t[n] = resize(t[n], t._ctor[n], cap, old);
  for (const n of t.refNames) t[n].length = cap;
}

function resize(arr, Ctor, cap, old) {
  const next = new Ctor(cap);
  next.set(arr.subarray(0, old));
  return next;
}

// Новый слот: ленты обнулены, ссылки — null.
export function alloc(t, reserved = undefined) {
  let i;
  if (reserved !== undefined) i = reserved;
  else if (t.free.length) i = t.free.pop();
  else {
    if (t.top === t.cap) grow(t, t.cap * 2);
    i = t.top++;
  }
  t.used[i] = 1;
  t.live++;
  for (const n of t.laneNames) t[n][i] = 0;
  for (const n of t.refNames) t[n][i] = null;
  return i;
}

// Подготовить пустую таблицу со слотами прошлого показа. Зарезервированные места выдаются по ID.
export function reserveSlots(t, generations, occupied) {
  const top = generations.length;
  if (top > t.cap) grow(t, Math.max(top, t.cap * 2));
  t.top = top;
  t.sgen.set(generations);
  for (let i = top - 1; i >= 0; i--) if (!occupied.has(i)) t.free.push(i);
}

export function release(t, i) {
  if (!t.used[i]) throw new Error(`${t.name}: слот ${i} уже свободен`);
  t.used[i] = 0;
  t.sgen[i]++;
  t.live--;
  for (const n of t.refNames) t[n][i] = null;
  t.free.push(i);
}

// Всё освободить (I-кадр); поколения слотов растут, чтобы старые ссылки протухли.
export function clear(t, keep) {
  t.free.length = 0;
  let live = 0;
  for (let i = t.top - 1; i >= 0; i--) {
    if (t.used[i] && keep && keep(i)) { live++; continue; }
    if (t.used[i]) { t.used[i] = 0; t.sgen[i]++; for (const n of t.refNames) t[n][i] = null; }
    t.free.push(i);
  }
  t.live = live;
}

