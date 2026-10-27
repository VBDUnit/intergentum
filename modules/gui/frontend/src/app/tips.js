// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ПОДСКАЗКИ КНОПОК — крупная читаемая всплывающая подсказка вместо стандартного title (владелец, 21.10.2026).

   Механика — подсказка библиотеки контролов (vendor/controls/l4/tooltip.js): один элемент на всё приложение, переезжает
   между целями сдвигом (без перекладки страницы), задержка показа 400 мс; держит её либа. Вид — app.css («Подсказки»):
   крупнее шрифт, шире, мягкая тень.

   Здесь — только привязка «кнопка → текст» и смена языка: один подписчик Lang на все подсказки (а не по одному на
   кнопку). Текст — ключ словаря или ссылка T(…) (с параметрами) либо готовая строка (данные модуля: подсказка палитры).
   Кнопка удалена из документа — её привязка снимается при следующей смене языка (и сразу — untip).

   ВРЕМЕННО, до Л-38: либа показывает подсказку и по фокусу, а щелчок
   оставляет фокус на кнопке — вернулся в окно, и подсказка висит у кнопки, над которой нет мыши. Свой слушатель focus
   после либы: фокус не с клавиатуры (не :focus-visible) — спрятать (Tooltip.hide сбрасывает и таймер показа).

   tip(el, keyOrText, params?, { raw }?) · untip(el) */

import { Tooltip } from '../../vendor/controls/l4/tooltip.js';
import { Lang, t } from '../core/lang/index.js';

const live = new Map();   // элемент → { key, params, raw }

// ВРЕМЕННО, до Л-38: подсказка по фокусу — только с клавиатуры
const notKeyboard = (e) => { const el = e.currentTarget; if (!el.matches || !el.matches(':focus-visible')) Tooltip.hide(); };

const text = (x) => (x.raw ? String(x.key || '') : t(x.key, x.params));

export function tip(el, key, params, opts) {
  if (!key) { untip(el); return; }
  const x = { key, params: params || null, raw: !!(opts && opts.raw) };
  const had = live.has(el);
  live.set(el, x);
  el.removeAttribute('title');            // стандартной подсказки рядом быть не должно — двоились бы
  if (had) Tooltip.update(el, text(x)); else { Tooltip.attach(el, text(x)); el.addEventListener('focus', notKeyboard); }
}

export function untip(el) {
  if (!live.delete(el)) return;
  Tooltip.detach(el);
  el.removeEventListener('focus', notKeyboard);
}

Lang.watch(() => {
  for (const [el, x] of live) {
    if (!el.isConnected) { live.delete(el); Tooltip.detach(el); el.removeEventListener('focus', notKeyboard); continue; }
    Tooltip.update(el, text(x));
  }
});
