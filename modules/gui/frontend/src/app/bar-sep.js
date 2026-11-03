// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* РАЗДЕЛИТЕЛЬ ГРУПП В ПОЛОСЕ КНОПОК — вертикальная полоска в 1 px между группами (владелец, 12.10.2026: инструменты |
   команды графа | вид).

   Порядок полосы над графом (слот 'bar:<bar>:end', номера order):
     10–19 инструменты (связь в одну сторону, в обе, стёрка) · 19 — разделитель
     20–29 команды графа (общий план, упорядочить всё)     · 29 — разделитель
     29.5 звук (ручка громкости) · 30–39 вид (язык, тема, панель внизу)
     100   показать / скрыть правую панель — всегда самая правая (без разделителя)

   Разделитель виден, только если и слева, и справа от него (до соседнего разделителя или края) есть видимая кнопка —
   группа может быть скрыта целиком (нет прав на инструменты). Следит за слотом сам: кнопки прячутся и появляются по
   атрибуту hidden. */

import { Registry } from '../core/registry.js';

const visible = (el) => !el.hidden && !el.classList.contains('bar-sep') && getComputedStyle(el).display !== 'none';

function syncSeps(slot) {
  const kids = [...slot.children];
  kids.forEach((el, k) => {
    if (!el.classList.contains('bar-sep')) return;
    let left = false, right = false;
    for (let j = k - 1; j >= 0 && !kids[j].classList.contains('bar-sep'); j--) if (visible(kids[j])) { left = true; break; }
    for (let j = k + 1; j < kids.length && !kids[j].classList.contains('bar-sep'); j++) if (visible(kids[j])) { right = true; break; }
    const hide = !(left && right);
    if (el.hidden !== hide) el.hidden = hide;   // только при смене: запись того же значения — тоже мутация (иначе цикл)
  });
}

export function contributeBarSeparator(slotName, id, order) {
  Registry.contribute(slotName, { id, order, render(host) {
    const sep = document.createElement('span');
    sep.className = 'bar-sep';
    sep.setAttribute('aria-hidden', 'true');
    host.appendChild(sep);
    if (!host.__sepObs) {
      host.__sepObs = new MutationObserver(() => syncSeps(host));
      host.__sepObs.observe(host, { childList: true, subtree: true, attributes: true, attributeFilter: ['hidden'] });
      queueMicrotask(() => syncSeps(host));
    }
    return { destroy() { if (host.__sepObs) { host.__sepObs.disconnect(); host.__sepObs = null; } } };
  } });
}
