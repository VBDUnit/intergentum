// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ВИД «СКАЧАТЬ» — запасной: просмотра нет, сведения и «Скачать» (весь файл кусками → файл у человека). */

import { bindAction } from '../../../vendor/controls/l1/input.js';
import { bindText, T } from '../../core/lang/index.js';
import { filesTexts as FT } from '../../views/files/texts.js';
import { reasonText } from '../../views/files/files-view.js';
import { downloadFile } from '../download.js';

export const downloadView = {
  id: 'download',
  title: FT.download,
  match: {},
  needs: 'none',
  fallback: true,
  priority: -1,
  create({ host, file, commands }) {
    const p = document.createElement('div');
    p.className = 'panel-file__note';
    bindText(p, FT.binary);
    const b = document.createElement('button');
    b.type = 'button'; b.className = 'ctrl-btn panel-file__download';
    bindText(b, FT.download);
    const action = bindAction(b, () => downloadFile(commands, file.id, file.name)
      .catch((err) => bindText(p, T(FT.readError, { reason: reasonText((err && err.reason) || 'other') }))), () => true);
    host.append(p, b);
    return { onShow() {}, onHide() { action.cancel('hidden'); }, destroy() { action.close(); p.remove(); b.remove(); } };
  },
};
