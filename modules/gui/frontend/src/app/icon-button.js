// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* Кнопка-иконка оболочки (полоса над графом, шапки панелей). Иконка — маска из SVG (цвет — currentColor),
   см. .shell-btn в app.css.

   Путь к иконке — абсолютный: url() внутри CSS-переменной браузер считает от файла стилей, где переменная
   применена (app.css), а не от страницы.

   Подсказка (title и aria-label) — ключ текста или ссылка T(…): кнопка привязана к нему, смену языка подхватывает
   центр языка. Пустая подсказка — без привязки.

   Цвет (владелец, 20.10.2026: иконки цветные, с бликом): tone — группа кнопки ('layout', 'graph', 'links', 'theme',
   'settings'), цвет группы — в app.css, в одном месте («Иконки оболочки»); color — свой цвет кнопки (кнопка модуля: цвет
   палитры), берётся его оттенок, светлота и насыщенность — общие у всех иконок темы. Без tone и color — тихая серая.
   Значок модуля — его файл (svg или png): setIcon(url, { raw: true }) — картинка как есть, без перекраски (png); svg
   модуля — маской, цветом кнопки, как свои. Блик бежит по любому цветному значку (по альфе картинки — и по png). */

import { bindAttr } from '../core/lang/index.js';
import { addSheen } from './icon-sheen.js';
import { bindAction } from '../../vendor/controls/l1/input.js';
import { tip, untip } from './tips.js';

const abs = (path) => (path ? new URL(path, document.baseURI).href : '');

export function iconButton(icon, title, onClick, tone, options) {
  const b = document.createElement('button');
  b.type = 'button';
  b.className = 'shell-btn';
  const i = document.createElement('span');
  i.className = 'shell-btn__icon';
  b.appendChild(i);
  addSheen(i);   // блик — одной волной через полосу (icon-sheen.js)
  const action = bindAction(b, onClick, () => !b.hidden && !b.disabled, null, options);
  b.cancelInput = action.cancel;
  b.destroy = () => { action.close(); untip(b); };
  b.setIcon = (url, opts) => {
    i.style.setProperty('--icon', 'url("' + (/^(data|blob):/.test(url) ? url : abs(url)) + '")');
    i.toggleAttribute('data-raw', !!(opts && opts.raw));
  };
  b.setTone = (t) => { if (t) b.dataset.tone = t; else delete b.dataset.tone; };
  b.setColor = (c) => { if (c) { b.dataset.tone = 'own'; b.style.setProperty('--tone-src', c); } else { b.style.removeProperty('--tone-src'); b.setTone(tone); } };
  // подсказка — крупная всплывающая (tips.js), не стандартный title; aria-label — для чтения с экрана
  b.setTitle = (key) => { if (key) { bindAttr(b, ['aria-label'], key); tip(b, key); } };
  b.setTip = (text) => { b.setAttribute('aria-label', text || ''); tip(b, text, null, { raw: true }); };
  b.setIcon(icon);
  b.setTitle(title);
  b.setTone(tone);
  return b;
}
