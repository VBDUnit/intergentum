// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ТЕКСТЫ ИНТЕРФЕЙСА — хранилище и t().

   Тексты регистрирует фича в своём texts.js, оба языка рядом:

     export default defineTexts('graph', {
       overview: { en: 'Overview', ru: 'Общий план' },
       agents:   { en: { one: '{n} agent', other: '{n} agents' },
                   ru: { one: '{n} агент', few: '{n} агента', many: '{n} агентов', other: '{n} агента' } },
     });

   Пространство (`graph`) — приставка ключа: `graph.overview`. Повторный ключ — ошибка (две фичи не перетрут друг
   друга). Новый язык можно принести и отдельным слоем (`addLayer('de', { 'graph.overview': '…' })`) — для переводчика
   один файл; оба пути сводятся к одному хранилищу.

   Текст: t(ключ, параметры). Откат: текущий язык → английский → сам ключ (и одно предупреждение в консоль на ключ):
   дыра в переводе видна, но интерфейс не падает. Параметры — {имя} в тексте. Множественное число — значение-объект по
   категориям Intl.PluralRules ({one, few, many, other}), число — параметр n. */

import { Lang, FALLBACK } from './lang.js';

const store = new Map();       // ключ → { код языка → текст | {категория → текст} }
const spaces = new Set();      // объявленные пространства
const warned = new Set();
const plurals = new Map();     // код → Intl.PluralRules

const NS_RE = /^[a-z][a-zA-Z0-9]*$/;
const NAME_RE = /^[a-zA-Z0-9_]+(\.[a-zA-Z0-9_]+)*$/;

/* Тексты фичи. → объект { имя: ключ } (удобно ссылаться без строк: texts.overview === 'graph.overview'). */
export function defineTexts(ns, table) {
  if (!NS_RE.test(ns)) throw new Error(`[texts] плохое имя пространства: «${ns}»`);
  spaces.add(ns);
  const keys = {};
  for (const [name, byLang] of Object.entries(table)) {
    if (!NAME_RE.test(name)) throw new Error(`[texts] плохое имя текста: «${ns}.${name}»`);
    const key = ns + '.' + name;
    if (store.has(key)) throw new Error(`[texts] текст уже объявлен: «${key}»`);
    if (!byLang || typeof byLang !== 'object') throw new Error(`[texts] у «${key}» нужны тексты по языкам`);
    store.set(key, Object.assign({}, byLang));
    keys[name] = key;
  }
  return Object.freeze(keys);
}

/* Слой одного языка поверх текстов фич: { ключ: текст }. Ключ должен быть уже объявлен фичей. */
export function addLayer(code, table) {
  for (const [key, text] of Object.entries(table)) {
    const rec = store.get(key);
    if (!rec) throw new Error(`[texts] слой «${code}»: нет такого текста «${key}»`);
    rec[code] = text;
  }
}

function lookup(code, key) {
  const rec = store.get(key);
  return rec ? rec[code] : undefined;
}

// Метка ссылки на текст (T(…), text-ref.js). Живёт здесь, чтобы подстановка могла раскрыть вложенную ссылку:
// параметр-ссылка («причина: {reason}», где причина — тоже текст) переводится вместе с внешним текстом.
export const TEXT_REF = Symbol('text-ref');

function fill(text, params, lang) {
  if (!params) return text;
  return text.replace(/\{(\w+)\}/g, (m, k) => {
    const v = params[k];
    if (v == null) return m;
    if (v[TEXT_REF]) return t(v.key, v.params, lang);
    return String(v);
  });
}

function pluralRules(code) {
  let pr = plurals.get(code);
  if (!pr) { pr = new Intl.PluralRules(code); plurals.set(code, pr); }
  return pr;
}

/* Текст по ключу на текущем языке (или на языке code). */
export function t(key, params, code) {
  const lang = code || Lang.current();
  let used = lang;
  let v = lookup(lang, key);
  if (v === undefined && lang !== FALLBACK) { v = lookup(FALLBACK, key); used = FALLBACK; }
  if (v === undefined) {
    if (!warned.has(key)) { warned.add(key); console.warn(`[texts] нет текста «${key}»`); }
    return key;
  }
  if (typeof v === 'object') {
    const n = params && params.n != null ? +params.n : 0;
    v = v[pluralRules(used).select(n)] ?? v.other ?? '';
  }
  return fill(v, params, lang);
}

/* Для тестов и приборов. */
export const Texts = {
  keys() { return [...store.keys()]; },
  entry(key) { return store.get(key) || null; },
  spaces() { return [...spaces]; },
  has(key) { return store.has(key); },
};
