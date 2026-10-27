// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ЦЕНТР ЯЗЫКА — одна точка импорта для всего интерфейса.

   Три правила для любого, кто пишет интерфейс:
     1. тексты — в своём texts.js рядом с кодом, оба языка сразу (defineTexts);
     2. наружу — ключ, а не строка (T(…); рисующий зовёт resolve);
     3. надпись на элементе — привязкой (bindText / bindAttr), а не ручной подпиской на смену языка.
   Данные системы (id, имена тулов, тексты сообщений, подписи от бекенда) через словарь не идут никогда.
   Нарушения ловят тесты (tests/frontend/lang.test.mjs). */

export { Lang, AUTO, FALLBACK } from './lang.js';
export { defineTexts, addLayer, t, Texts } from './texts.js';
export { T, isTextRef, resolve } from './text-ref.js';
export { bindText, bindAttr, unbindAttr, rebind, unbind, Bindings } from './bind.js';
export * as format from './format.js';
