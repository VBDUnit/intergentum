// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ФОРМАТЫ — числа, размеры, даты, время по правилам языка интерфейса.

   Всё форматирование для человека — отсюда, а не самодельное по коду: «1 234,5» и «1,234.5», «12 окт.» и «Oct 12»
   решает Intl по текущему языку. Форматтеры кешируются по языку и настройкам; смена языка — новый ключ кеша.
   Множественное число — в текстах (t с параметром n), не здесь.

   Приборы консоли (Поток, Инспектор…) — свои, для разработки, им это не нужно (Р-6). */

import { Lang } from './lang.js';
import { valueKey } from '../../../vendor/controls/l1/value.js';

const cache = new Map();

function get(kind, opts, make) {
  const lang = Lang.current();
  const k = kind + '|' + lang + '|' + (opts ? valueKey(opts) : '');
  let f = cache.get(k);
  if (!f) { f = make(lang, opts); cache.set(k, f); }
  return f;
}

/* Число: format.number(1234.5), format.number(0.25, { style: 'percent' }). */
export function number(n, opts) {
  return get('n', opts, (l, o) => new Intl.NumberFormat(l, o)).format(n);
}

/* Размер в байтах: 999 Б, 1,2 КБ, 3,4 МБ — единицы по языку (Intl unit). */
const UNITS = ['byte', 'kilobyte', 'megabyte', 'gigabyte', 'terabyte'];
export function bytes(n) {
  let v = Math.max(0, +n || 0), i = 0;
  while (v >= 1024 && i < UNITS.length - 1) { v /= 1024; i++; }
  const digits = i === 0 || v >= 100 ? 0 : 1;
  return get('b' + i + digits, null, (l) => new Intl.NumberFormat(l, {
    style: 'unit', unit: UNITS[i], unitDisplay: 'short', maximumFractionDigits: digits,
  })).format(v);
}

/* Дата и/или время: format.date(ms, { dateStyle: 'medium' }), format.date(ms, { timeStyle: 'short' }). */
export function date(ms, opts) {
  return get('d', opts || { dateStyle: 'medium' }, (l, o) => new Intl.DateTimeFormat(l, o)).format(new Date(ms));
}

/* Момент: сегодня (по местному календарю) — только время, иначе дата и время. timeStyle — 'short' | 'medium'. */
export function moment(ms, timeStyle = 'short') {
  const d = new Date(ms), now = new Date();
  const today = d.getFullYear() === now.getFullYear() && d.getMonth() === now.getMonth() && d.getDate() === now.getDate();
  return date(ms, today ? { timeStyle } : { dateStyle: 'short', timeStyle });
}

/* Относительное время: format.ago(-90_000) → «1 минуту назад» / «1 minute ago». */
const STEPS = [[60, 'second'], [60, 'minute'], [24, 'hour'], [7, 'day'], [4.345, 'week'], [12, 'month'], [Infinity, 'year']];
export function ago(deltaMs) {
  let v = deltaMs / 1000;
  for (const [size, unit] of STEPS) {
    if (Math.abs(v) < size) return get('r', null, (l) => new Intl.RelativeTimeFormat(l, { numeric: 'auto' })).format(Math.round(v), unit);
    v /= size;
  }
  return '';
}

/* Список: format.list(['a', 'b', 'c']) → «a, b и c» / «a, b, and c». */
export function list(items, opts) {
  return get('l', opts || { type: 'conjunction' }, (l, o) => new Intl.ListFormat(l, o)).format(items);
}

/* Название языка на языке интерфейса: languageName('en') → «английский» / «English». */
export function languageName(code) {
  if (!code) return '';
  try { return get('ln', null, (l) => new Intl.DisplayNames(l, { type: 'language' })).of(code) || code; } catch (e) { return code; }
}
