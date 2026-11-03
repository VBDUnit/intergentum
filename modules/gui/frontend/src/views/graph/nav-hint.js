// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ПОДСКАЗКА НАВИГАЦИИ — мелкий полупрозрачный текст одной строкой вдоль низа графа: масштаб, панорама, перелёт,
   клавиши «+» и «−», пробел при переносе ноды.

   Один элемент на страницу (как знак автора); строки — на языке интерфейса (привязкой: смена языка переписывает их
   сама). Показывать ли — настройка модуля gui [canvas].nav_hint: приходит полем nav_hint уведомления look (при
   подключении и при правке настроек — окно применяет сразу); поля нет — как было (по умолчанию видна). Мышь не ловит —
   щелчки и колесо проходят к графу. Ресурсов не тратит: статичный текст, без анимации.

   Справа — знак авторства тем же видом (владелец, 03.11): подсказке справа оставлено место, она до него не доходит. */

import { bindText } from '../../core/lang/index.js';
import { NOTICE } from '../../stream/command/schema.js';
import { navHintTexts as NT } from './texts.js';

let hint = null, mark = null;
let watching = null;   // зеркало, чьи уведомления look слушаем (одно на страницу)
//: Знак авторства в правом нижнем углу графа — тем же мелким полупрозрачным (владелец, 03.11). Имя — не перевод.
const AUTHOR = '\u00a9 Dmitry Moskvin 2026';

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
  if (!mark) { mark = document.createElement('div'); mark.className = 'nav-hint nav-hint--author'; mark.textContent = AUTHOR; }
  if (mark.parentNode !== host) host.appendChild(mark);
  if (mirror && watching !== mirror) {
    watching = mirror;
    mirror.listen('notice', ({ kind, value }) => {
      if (kind === NOTICE.LOOK && value && typeof value.nav_hint === 'boolean') hint.hidden = !value.nav_hint;
    });
  }
}
