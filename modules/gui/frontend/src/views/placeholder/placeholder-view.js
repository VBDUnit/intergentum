// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ПРЕДСТАВЛЕНИЕ-ЗАГЛУШКА — место для будущей панели (этап 1).

   Показывает имя и короткое описание того, что здесь будет (params.title, params.text — ключи текстов T(…), привязкой). Нужна, чтобы раскладка, вкладки и разделители
   проверялись на настоящих листьях, пока самих представлений ещё нет. Тратит ноль тактов. */

import { bindText } from '../../core/lang/index.js';
import { placeholderTexts } from './texts.js';

export function createPlaceholderView(params) {
  let el = null;
  return {
    mount(host) {
      el = document.createElement('div');
      el.className = 'placeholder';
      const head = document.createElement('div');
      head.className = 'placeholder__head';
      const h = document.createElement('div');
      h.className = 'placeholder__title';
      bindText(h, params.title || placeholderTexts.panel);
      head.appendChild(h);
      const p = document.createElement('div');
      p.className = 'placeholder__text';
      if (params.text) bindText(p, params.text);
      el.appendChild(head); el.appendChild(p);
      host.appendChild(el);
    },
    unmount() { if (el && el.parentNode) el.parentNode.removeChild(el); el = null; },
  };
}
