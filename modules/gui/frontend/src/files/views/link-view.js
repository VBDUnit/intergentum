// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ВИД «ССЫЛКА» — запись-ссылка дерева: не читаем, открывает (или отказывает) сам модуль файлов (Ф-8). */

import { bindText } from '../../core/lang/index.js';
import { filesTexts as FT } from '../../views/files/texts.js';

export const linkView = {
  id: 'link',
  title: FT.viewLink,
  match: { kind: 'l' },
  needs: 'none',
  create({ host }) {
    const p = document.createElement('div');
    p.className = 'panel-file__note';
    bindText(p, FT.link);
    host.append(p);
    return { onShow() {}, onHide() {}, destroy() { p.remove(); } };
  },
};
