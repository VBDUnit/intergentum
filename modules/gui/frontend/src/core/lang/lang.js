// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ЯЗЫК ИНТЕРФЕЙСА — список языков и выбор текущего.

   Язык = код (ISO 639-1) + своё название («Русский», «English») + короткое для переключателя («Рус», «Eng»).
   Объявляются в src/lang/index.js. Тексты к языкам здесь не живут — они у фич (texts.js, ./texts.js).

   Какой язык показан (Р-1):
     1. выбор пользователя, если он сделан и язык объявлен;
     2. иначе «как у бекенда» — язык ядра из глобальной переменной мира `kernel_language`, если объявлен;
     3. пока мир не пришёл — язык бекенда с прошлого раза (запомнен), иначе язык браузера, иначе английский.
   Выбор пользователя хранится в браузере (localStorage, как тема): личное дело человека, не свойство мира (К-5).

   Смена языка — событие для подписчиков (Lang.watch). Первым подписан центр привязок (./bind.js): он переписывает
   надписи раньше, чем представления перерисуют своё содержимое. */

const KEY = 'intergentum.lang';
const KEY_BACKEND = 'intergentum.lang.backend';
export const FALLBACK = 'en';
export const AUTO = 'auto';

const langs = new Map();           // код → { code, name, short }
const watchers = new Set();
let choice = read(KEY) || AUTO;    // AUTO — «как у бекенда»
let backend = read(KEY_BACKEND);   // язык ядра (последний известный)
let current = null;

function read(k) { try { return localStorage.getItem(k); } catch (e) { return null; } }
function write(k, v) { try { if (v == null) localStorage.removeItem(k); else localStorage.setItem(k, v); } catch (e) { /* без запоминания */ } }

function browserLang() {
  const nav = typeof navigator !== 'undefined' ? navigator : null;
  const list = (nav && (nav.languages || [nav.language])) || [];
  for (const l of list) { const c = String(l || '').slice(0, 2).toLowerCase(); if (langs.has(c)) return c; }
  return null;
}

function resolve() {
  if (choice !== AUTO && langs.has(choice)) return choice;
  if (backend && langs.has(backend)) return backend;
  return browserLang() || (langs.has(FALLBACK) ? FALLBACK : (langs.keys().next().value || FALLBACK));
}

function apply() {
  const next = resolve();
  if (next === current) return;
  current = next;
  if (typeof document !== 'undefined') document.documentElement.lang = current;
  for (const fn of [...watchers]) { try { fn(current); } catch (e) { console.error('[lang] подписчик упал:', e); } }
}

export const Lang = {
  /* Объявить язык: код, название на самом языке, короткое название для переключателя. */
  define(code, name, short) {
    langs.set(code, { code, name, short: short || code });
    apply();
  },
  available() { return [...langs.values()]; },
  has(code) { return langs.has(code); },
  info(code) { return langs.get(code) || null; },
  current() { return current || resolve(); },
  choice() { return choice; },
  /* Язык ядра (последний известный). */
  backend() { return backend; },
  /* Выбор пользователя: код языка или AUTO («как у бекенда»). */
  choose(code) {
    choice = code === AUTO || langs.has(code) ? code : AUTO;
    write(KEY, choice === AUTO ? null : choice);
    apply();
  },
  /* Язык ядра (из kernel_language). Запоминается до следующей сессии, чтобы интерфейс не мигал на старте. */
  setBackend(code) {
    const c = typeof code === 'string' ? code.toLowerCase() : null;
    if (c === backend) return;
    backend = c;
    write(KEY_BACKEND, c);
    apply();
  },
  /* Подписка на смену языка: fn(код). → отписка. */
  watch(fn) { watchers.add(fn); return () => watchers.delete(fn); },
};
