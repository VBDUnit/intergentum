// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ВИД «ПРОСМОТР» — просмотрщик модуля для типа файла (владелец 03.11: щёлкнул файл — справа просмотр). Документы
   (pdf, docx, pptx, xlsx), картинки, архивы, звук и видео показывают модули своими просмотрщиками (.gui/viewers);
   окно поднимает их в изолированном кадре (viewers/module-viewers.js).

   Источник просмотрщику — открытый файл: view_file_open даёт знак (сервер держит файл, пока вид открыт; модуль файлов
   читает его по правам окна), view_file_close — отпустить при уходе с вида. Файл поменялся под открытым просмотром —
   открываем заново (состояние показа вернётся просмотрщику событием restore). */

import { bindText, T } from '../../core/lang/index.js';
import { INTENT } from '../../link/commands.js';
import { filesTexts as FT } from '../../views/files/texts.js';
import { reasonText } from '../../views/files/files-view.js';
import { moduleViewers } from '../../viewers/module-viewers.js';

export const moduleView = {
  id: 'module',
  title: FT.viewModule,
  match: { viewer: true },
  needs: 'bytes',
  create({ host, file, commands }) {
    const viewers = moduleViewers();
    const box = document.createElement('div');
    box.className = 'panel-file__viewer';
    host.append(box);
    let shown = false, handle = null, source = null, opening = 0;
    const fail = (reason) => {
      const p = document.createElement('div'); p.className = 'panel-file__note';
      bindText(p, T(FT.viewerFailed, { reason }));
      box.replaceChildren(p);
    };
    const release = () => {
      if (handle) { handle.destroy(); handle = null; }
      if (source) { commands.send(INTENT.VIEW_FILE_CLOSE, { source }); source = null; }
    };
    async function open() {
      const my = ++opening;
      release();
      const r = await commands.send(INTENT.VIEW_FILE_OPEN, { id: file.id });
      if (!shown || my !== opening) { if (r.status === 'done' && r.value) commands.send(INTENT.VIEW_FILE_CLOSE, { source: r.value.source }); return; }
      if (r.status !== 'done' || !r.value) { fail(reasonText(r.reason || 'other')); return; }
      source = r.value.source;
      const entry = r.value.viewer || (viewers && viewers.match(r.value.type));
      if (!viewers || !entry) { fail(reasonText('other')); return; }
      box.replaceChildren();
      handle = viewers.mount(box, { entry, source, key: `file:${file.id}`, name: file.name, size: r.value.size,
        onReady: () => box.querySelector(':scope > .panel-file__note')?.remove(),
        onError: (err) => fail(String(err && err.message || err)), onChanged: () => { if (shown) open(); } });
    }
    function hide() {
      shown = false;
      opening++;
      release();
      box.replaceChildren();
    }
    return {
      onShow() { if (!shown) { shown = true; open(); } },
      onHide: hide,
      destroy() { hide(); box.remove(); },
    };
  },
};
