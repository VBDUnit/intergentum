// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* КТО В КАДРЕ — единственный хозяин события движка onInViewChanged (Д-22: приходит, когда камера встала, или когда тела
   въехали / уехали сами; первое — все, кто в кадре). У движка обработчик один, а нужен он нескольким: линиям связей
   (путеводная нить, links-layer.js) и цели перетаскивания (кандидаты — только ноды в кадре, drop-target.js).

   Держит набор id тел движка («i.gen») и раздаёт изменения подписчикам: watch(fn(entered, left)) → отписка. */

export function createInView(engine) {
  const ids = new Set();
  const subs = new Set();
  engine.onInViewChanged = (entered, left) => {
    for (const id of left) ids.delete(id);
    for (const id of entered) ids.add(id);
    for (const fn of subs) { try { fn(entered, left); } catch (e) { console.error('[граф] подписчик «кто в кадре» упал:', e); } }
  };
  return {
    has: (id) => ids.has(id),
    ids: () => [...ids],
    watch(fn) { subs.add(fn); return () => subs.delete(fn); },
    destroy() { if (engine.onInViewChanged) engine.onInViewChanged = null; subs.clear(); ids.clear(); },
  };
}
