// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ПРИВЯЗКИ НАДПИСЕЙ — «у этого элемента текст = ключ».

   Вместо того чтобы каждое представление подписывалось на смену языка и переписывало свои надписи, элемент
   привязывается к ключу один раз:

     bindText(title, 'activities.title');                 // textContent
     bindAttr(button, 'title', 'shell.theme.dark');       // атрибут (title, placeholder, aria-label, alt)
     bindAttr(button, ['title', 'aria-label'], ref);      // несколько атрибутов одной надписью
     rebind(counter, { n: 5 });                           // новые параметры той же надписи

   Ключ — строка-ключ словаря или ссылка T(…). При смене языка центр сам переписывает все живые привязки — синхронно,
   первым подписчиком смены языка (смена — редкое действие человека; кадр ждать незачем).

   Привязки не держат элементы: элемент выброшен — привязка уходит вместе с ним (WeakRef + FinalizationRegistry).
   Элемент, временно вынутый из документа (пул), остаётся привязанным и при возвращении уже на нужном языке.

   Что сюда не идёт: содержимое, которое представление рисует из данных (ленты, строки дерева), — оно и так
   перерисовывается; такое представление на смену языка помечает себя «грязным» (Lang.watch), как на смену данных. */

import { Lang } from './lang.js';
import { t } from './texts.js';
import { isTextRef } from './text-ref.js';

const recs = new WeakMap();      // элемент → { text: {key, params} | null, attrs: Map(атрибут → {key, params}) }
const live = new Set();          // WeakRef(элемент)
const gone = typeof FinalizationRegistry !== 'undefined' ? new FinalizationRegistry((ref) => live.delete(ref)) : null;

function norm(keyOrRef, params) {
  if (isTextRef(keyOrRef)) return { key: keyOrRef.key, params: params || keyOrRef.params };
  return { key: String(keyOrRef), params: params || null };
}

function recOf(el) {
  let r = recs.get(el);
  if (!r) {
    r = { text: null, attrs: new Map() };
    recs.set(el, r);
    const ref = new WeakRef(el);
    live.add(ref);
    if (gone) gone.register(el, ref);
  }
  return r;
}

function paint(el, r) {
  if (r.text) {
    const s = t(r.text.key, r.text.params);
    if (el.textContent !== s) el.textContent = s;
  }
  for (const [attr, b] of r.attrs) {
    const s = t(b.key, b.params);
    if (el.getAttribute(attr) !== s) el.setAttribute(attr, s);
  }
}

/* Текст элемента = надпись по ключу. */
export function bindText(el, keyOrRef, params) {
  const r = recOf(el);
  r.text = norm(keyOrRef, params);
  paint(el, r);
  return el;
}

/* Атрибут(ы) элемента = надпись по ключу. attr — имя или массив имён. */
export function bindAttr(el, attr, keyOrRef, params) {
  const r = recOf(el);
  const b = norm(keyOrRef, params);
  for (const a of Array.isArray(attr) ? attr : [attr]) r.attrs.set(a, b);
  paint(el, r);
  return el;
}

/* Новые параметры у уже привязанных надписей элемента (текст и атрибуты). */
export function rebind(el, params) {
  const r = recs.get(el);
  if (!r) return;
  if (r.text) r.text = { key: r.text.key, params };
  for (const [a, b] of r.attrs) r.attrs.set(a, { key: b.key, params });
  paint(el, r);
}

/* Снять привязки элемента (надписи остаются как есть). */
// Снять привязку одного атрибута (атрибут убирается); привязки текста и прочих атрибутов остаются.
export function unbindAttr(el, attr) {
  const r = recs.get(el);
  if (r) r.attrs.delete(attr);
  el.removeAttribute(attr);
}

export function unbind(el) {
  const r = recs.get(el);
  if (!r) return;
  r.text = null;
  r.attrs.clear();
}

function repaintAll() {
  for (const ref of live) {
    const el = ref.deref();
    if (!el) { live.delete(ref); continue; }
    const r = recs.get(el);
    if (r) paint(el, r);
  }
}

// Первым подписчиком: надписи — раньше, чем представления перерисуют своё.
Lang.watch(repaintAll);

/* Для приборов и тестов. */
export const Bindings = { count() { return live.size; } };
