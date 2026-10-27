// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* РАЗМЕР И ДЛИТЕЛЬНОСТЬ: ввод на обоих языках, показ на языке интерфейса.

   Ввод: «128 мб», «128MB», «128 МиБ», «1,5 ГБ», «1.5gb»; «90 с», «90s», «1,5 ч», «2h», «500 мс». Регистр и пробел не
   важны, разделитель дроби — точка и запятая. Число без единицы — в единицах ключа (unit разметки).
   В файле — целое в единицах ключа (размер — кратность 1024).

   parseSize(text, unit) → число в unit | null;  formatSize(value, unit, lang, name) → строка
   parseDuration(text, unit) → число в unit | null;  formatDuration(value, unit, lang, name) → строка */

const SIZE = { B: 1, KB: 1024, MB: 1024 ** 2, GB: 1024 ** 3, TB: 1024 ** 4 };
const SIZE_IN = [
  [/^(b|б|байт[а-я]*|bytes?)$/, 'B'],
  [/^(k|kb|kib|к|кб|киб|килобайт[а-я]*)$/, 'KB'],
  [/^(m|mb|mib|м|мб|миб|мегабайт[а-я]*)$/, 'MB'],
  [/^(g|gb|gib|г|гб|гиб|гигабайт[а-я]*)$/, 'GB'],
  [/^(t|tb|tib|т|тб|тиб|терабайт[а-я]*)$/, 'TB'],
];

const DUR = { ms: 1, s: 1000, min: 60000, h: 3600000, d: 86400000 };
const DUR_IN = [
  [/^(ms|мс|миллисекунд[а-я]*)$/, 'ms'],
  [/^(s|sec|secs|seconds?|с|сек|секунд[а-я]*)$/, 's'],
  [/^(m|min|mins|minutes?|м|мин|минут[а-я]*)$/, 'min'],
  [/^(h|hr|hrs|hours?|ч|час[а-я]*)$/, 'h'],
  [/^(d|days?|д|дн|дн[а-я]*|сут[а-я]*)$/, 'd'],
];

function split(text) {
  const m = /^\s*([+-]?\d+(?:[.,]\d+)?)\s*([^\d\s.,+-][^\s]*)?\s*$/.exec(String(text || ''));
  if (!m) return null;
  return { n: Number(m[1].replace(',', '.')), u: (m[2] || '').toLowerCase() };
}
const unitOf = (table, u) => { for (const [re, k] of table) if (re.test(u)) return k; return null; };

export function parseSize(text, unit = 'B') {
  const p = split(text);
  if (!p) return null;
  const u = p.u ? unitOf(SIZE_IN, p.u) : unit;
  if (!u) return null;
  return Math.round(p.n * SIZE[u] / SIZE[unit]);
}
export function parseDuration(text, unit = 's') {
  const p = split(text);
  if (!p) return null;
  const u = p.u ? unitOf(DUR_IN, p.u) : unit;
  if (!u) return null;
  return Math.round(p.n * DUR[u] / DUR[unit]);
}

const num = (x, lang) => {
  const r = Math.round(x * 100) / 100;
  return lang === 'ru' ? String(r).replace('.', ',') : String(r);
};
// крупнейшая единица, в которой число не меньше 1 (и ровное — как есть)
function best(bytes, table) {
  const keys = Object.keys(table);
  let pick = keys[0];
  for (const k of keys) if (Math.abs(bytes) >= table[k]) pick = k;
  return pick;
}
// name(unit) → подпись единицы на языке интерфейса (у вида — тексты settingsForm.u.*)
export function formatSize(value, unit = 'B', lang = 'en', name = (u) => u) {
  if (typeof value !== 'number' || !Number.isFinite(value)) return '';
  const bytes = value * SIZE[unit];
  const u = best(bytes, SIZE);
  return `${num(bytes / SIZE[u], lang)} ${name(u)}`;
}
export function formatDuration(value, unit = 's', lang = 'en', name = (u) => u) {
  if (typeof value !== 'number' || !Number.isFinite(value)) return '';
  const ms = value * DUR[unit];
  const u = best(ms, DUR);
  return `${num(ms / DUR[u], lang)} ${name(u)}`;
}
