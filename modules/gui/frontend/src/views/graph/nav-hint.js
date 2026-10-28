// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ПОДСКАЗКА НАВИГАЦИИ — мелкий полупрозрачный текст одной строкой вдоль низа графа: масштаб, панорама, перелёт,
   клавиши «+» и «−», пробел при переносе ноды.

   Один элемент на страницу (как знак автора); строки — на языке интерфейса (привязкой: смена языка переписывает их
   сама). Показывать ли — настройка модуля gui [canvas].nav_hint: приходит полем nav_hint уведомления look (при
   подключении и при правке настроек — окно применяет сразу); поля нет — как было (по умолчанию видна). Мышь не ловит —
   щелчки и колесо проходят к графу. Ресурсов не тратит: статичный текст, без анимации. */

import { bindText } from '../../core/lang/index.js';
import { NOTICE } from '../../stream/command/schema.js';
import { navHintTexts as NT } from './texts.js';

let hint = null;
let watching = null;   // зеркало, чьи уведомления look слушаем (одно на страницу)

function make() {
  const el = document.createElement('div');
  el.className = 'nav-hint';
  el.setAttribute('aria-hidden', 'true');
  bindText(el, NT.line);   // одной строкой во всю ширину (владелец, 27.10): не влезла — обрезается многоточием
  return el;
}

/* Перенести подсказку в угол хоста (графа); mirror — откуда узнать, показывать ли (уведомление look). */
export function placeNavHint(host, mirror) {
  if (!hint) hint = make();
  if (hint.parentNode !== host) host.appendChild(hint);
  if (mirror && watching !== mirror) {
    watching = mirror;
    mirror.listen('notice', ({ kind, value }) => {
      if (kind === NOTICE.LOOK && value && typeof value.nav_hint === 'boolean') hint.hidden = !value.nav_hint;
    });
  }
}
